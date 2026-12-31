"""Paint is a surface decision. No vehicle identifiers or palette assumptions."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import base64
import os
import tempfile
import unittest

from PIL import Image

from automotive import plan, graphite_profile
from gta5_surface import resolve_surfaces
from material_edits import PAINT_FINISHES, apply, preview_only
from material_sources import image_bytes, store_materials
from native_materials import MaterialCompiler, solid_png
from paint_finish import ink_layer, packed, scaled_normal


def body():
    vectors = {key: {"x": value} for key, value in (
        ("specularIntensityMult", .5), ("reflectivePower", .45),
        ("specularFresnel", .75), ("specularFalloffMult", 180.))}
    mat = dict(name="coat", extras=dict(sourceShader="vehicle_paint1",
               resolvedPaint=dict(channel=0, variation=0), vectors=vectors,
               samplers=dict(specsampler="unresolved")),
               pbrMetallicRoughness=dict(baseColorFactor=[.02,.08,.23,1.],
                                        metallicFactor=.55, roughnessFactor=.32))
    return dict(asset={"generator":"Vehicle Forge"}, extras={"sourceModel":"fixture"},
                meshes=[], materials=[mat])


def print_source():
    doc = body()
    art = Image.new("RGBA", (16, 8), (255,255,255,0))
    art.paste((255,255,255,255), (0,0,8,8))
    art.putpixel((8,0), (255,255,255,127))
    raw = BytesIO()
    art.save(raw, "PNG")
    payload = base64.b64encode(raw.getvalue()).decode("ascii")
    doc.update(images=[{"uri":"data:image/png;base64,"+payload}], textures=[{"source":0}])
    doc["materials"][0]["extras"]["liveries"] = [dict(index=0,texCoord=1,name="test",
        extensions={"KHR_texture_transform":{"offset":[.1,.2]}})]
    return doc


def row(doc, edit=None, *, preview=False):
    warnings = []
    cfg = {"material_edits":{"0":edit}} if edit else {}
    result = apply(doc, cfg, preview=preview, warnings=warnings)
    if warnings:
        raise AssertionError(warnings)
    return plan(result)[0]


class BodyFinish(unittest.TestCase):
    def test_primary_secondary_and_saved_variant_keep_user_rgb(self):
        doc = body()
        extra = deepcopy(doc["materials"][0])
        extra["extras"]["resolvedPaint"]["channel"] = 1
        doc["materials"].append(extra)
        original = deepcopy(doc)
        cfg = {"paint_channels":{"0":[0.,.03,.8], "1":[.3,.01,.15]},
               "material_edits":{"1":{"baseColorFactor":[1.,0.,.06,1.]}}}
        expected = [[0.,.03,.8,1.],[1.,0.,.06,1.]]
        for preview in (True,False):
            rows = plan(apply(doc,cfg,preview=preview))
            self.assertEqual([r["linear"] for r in rows],expected)
            self.assertTrue(all(r["shader"]=="412da645" and
                               "surfaceProfile" not in r and r["paintFinish"]["mapped"] for r in rows))
            self.assertNotIn("vehicleChannel",rows[0])
            self.assertEqual(rows[0]["paintFinish"],rows[1]["paintFinish"])
            self.assertIn("Missing source specular texture unresolved",rows[0]["notes"])
        self.assertEqual(doc,original)

    def test_each_control_affects_the_quantized_linear_map_without_tinting(self):
        doc = body()
        baseline = row(doc)
        for key,value in dict(roughnessFactor=.6, metallicFactor=.85, specularFactor=.2,
                              clearcoatFactor=.3, clearcoatRoughnessFactor=.7,
                              reflectionFactor=.1, fresnelFactor=.1).items():
            with self.subTest(key=key):
                edit = {key:value}
                compiled = row(doc,edit)
                self.assertEqual(row(doc,edit,preview=True)["paintFinish"],compiled["paintFinish"])
                self.assertEqual(compiled["linear"],baseline["linear"])
                self.assertNotEqual(packed(compiled["paintFinish"]),packed(baseline["paintFinish"]))
        # An authored unit sun gain does not saturate the separate environment input.
        doc["materials"][0]["extras"]["vectors"]["specularIntensityMult"]["x"] = 1.
        self.assertNotEqual(packed(row(doc)["paintFinish"]),
                            packed(row(doc,dict(reflectionFactor=0.))["paintFinish"]))

    def test_highlight_width_follows_perceptual_input_without_a_fixed_gloss_scale(self):
        doc = body()
        for roughness in (.08, .3, .76):
            compiled = row(doc, dict(roughnessFactor=roughness,clearcoatFactor=0.))
            self.assertEqual(compiled["roughness"],roughness)
            finish = compiled["paintFinish"]
            self.assertAlmostEqual(finish["channels"][1],roughness**2)
            with Image.open(BytesIO(packed(finish))) as image:
                self.assertEqual(image.getpixel((0,0))[1],round(255*roughness**2))
        coated = row(doc,dict(roughnessFactor=.4,clearcoatFactor=.8,
                             clearcoatRoughnessFactor=.12))["paintFinish"]
        self.assertTrue(.12**2 < coated["channels"][1] < .4**2)
        for key in ("clearcoatTexture","clearcoatRoughnessTexture","clearcoatNormalTexture"):
            m = dict(name="body paint",extensions={"KHR_materials_clearcoat":{key:{"index":0}}})
            self.assertNotIn("paintFinish",plan(dict(materials=[m]))[0])

    def test_modes_reversible_numeric_controls_win(self):
        doc = body()
        unique = set()
        for mode in PAINT_FINISHES:
            r = row(doc,dict(paintFinish=mode))
            self.assertEqual(r["paintFinish"]["mode"],mode)
            if mode=="source":
                self.assertFalse(r["paintFinish"]["mapped"])
                self.assertEqual(r["shader"],"412da645")
            else:
                unique.add(packed(r["paintFinish"]))
        self.assertEqual(len(unique),len(PAINT_FINISHES)-1)
        self.assertEqual(row(doc),row(doc,dict(paintFinish="auto")))
        custom = row(doc,dict(paintFinish="matte",metallicFactor=.88,
                            clearcoatFactor=.22,clearcoatRoughnessFactor=.5))
        self.assertEqual((custom["metallic"],custom["coat"]),(.88,.22))
        self.assertEqual(custom["paintFinish"]["clearcoatRoughnessFactor"],.5)
        for bad in [{"paintFinish":None},{"paintFinish":"unknown"},{"reflectionFactor":2},
                    {"fresnelFactor":-1},{"fresnelFactor":float("nan")}]:
            with self.assertRaises(ValueError):
                row(doc,bad)

    def test_material_identity_and_explicit_subdued_response_win(self):
        doc = body()
        original = doc["materials"][0]
        for shader in ("vehicle_interior","vehicle_tire","vehicle_mesh","vehicle_shuts"):
            m = deepcopy(original)
            m["extras"]["sourceShader"]=shader
            self.assertNotIn("paintFinish",plan(dict(materials=[m]))[0])
        for role in ("glass","rubber","interior","matte","carbon","chrome"):
            self.assertNotIn("paintFinish",plan(doc,{"coat":role})[0])
        for m in (dict(name="rubber paint"),dict(name="paint",alphaMode="MASK"),
                  dict(name="paint",emissiveFactor=[.3,0.,0.]),dict(name="body"),
                  dict(name="paint",pbrMetallicRoughness={"baseColorTexture":{"index":0}}),
                  dict(name="paint",pbrMetallicRoughness={"metallicRoughnessTexture":{"index":0}})):
            self.assertNotIn("paintFinish",plan(dict(materials=[m]))[0])
        original["extras"]["resolvedPaint"]["channel"]=3
        self.assertNotIn("paintFinish",row(doc))
        original["extras"]["resolvedPaint"]["channel"]=0
        for value in (0.,2.):
            original["extras"]["vectors"]["specularIntensityMult"]["x"]=value
            self.assertEqual(row(doc)["shader"],"412da645")
            self.assertEqual(row(doc)["specular"],value)
        for name in ("matte paint","satin paint"):
            self.assertFalse(plan(dict(materials=[dict(name=name)]))[0]["paintFinish"]["mapped"])

    def test_implicit_glb_defaults_and_private_overlay_do_not_become_chrome(self):
        doc = dict(materials=[dict(name="body paint", _paintEdit={"paintFinish":"chrome"})])
        resolve_surfaces(doc)
        r = row(doc)
        self.assertEqual((r["role"],r["metallic"]),("paint",0.))
        self.assertEqual(r["paintFinish"]["mode"],"auto")
        self.assertLess(r["roughness"],.5)
        self.assertFalse(preview_only(doc["materials"][0],dict(clearcoatFactor=.4)))
        r = row(doc,dict(baseColorFactor=[.019,.019,.019,1.], paintFinish="glossy"))
        self.assertIsNone(graphite_profile([r]))

    def test_print_separates_ink_and_does_not_change_base_or_uv(self):
        doc = print_source()
        initial = deepcopy(doc)
        result = apply(doc,{"livery":1})
        mat = result["materials"][0]
        mask = ink_layer(mat)
        image = result["images"][result["textures"][mask["index"]]["source"]]
        self.assertEqual(mask["texCoord"],1)
        self.assertEqual(mask["extensions"],mat["extras"]["liveries"][0]["extensions"])
        data,_ = image_bytes(None,result,b"",image)
        original,_ = image_bytes(None,result,b"",result["images"][-1])
        profile = plan(result)[0]["paintFinish"]
        with Image.open(BytesIO(original)) as colour, Image.open(BytesIO(packed(profile,data))) as rg:
            self.assertEqual(colour.getpixel((1,1)),(255,255,255))
            self.assertLess(rg.getpixel((1,1))[0],rg.getpixel((8,0))[0])
            self.assertLess(rg.getpixel((8,0))[0],rg.getpixel((14,1))[0])
            self.assertEqual(rg.getpixel((14,1))[:2],tuple(round(255*x) for x in profile["channels"]))
        self.assertEqual(doc,initial)

    def test_paired_normal_keeps_authored_scale(self):
        data = solid_png([194,128,0,255])
        self.assertEqual(scaled_normal(data,1.),data)
        with Image.open(BytesIO(scaled_normal(data,0.))) as zero:
            self.assertEqual(zero.getpixel((0,0)),(128,128,0,255))
        with Image.open(BytesIO(scaled_normal(data,.5))) as half:
            self.assertTrue(128<half.getpixel((0,0))[0]<194)

    def test_native_paint_and_print_readback_across_tiers(self):
        from native_finishes import COLOUR, SPECULAR, NORMAL, sampler_objects
        from reference_fragment import ReferenceFragment
        from reference_data import extract
        from tools import setup_sources
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        binary = os.getenv("FORGE_TEST_ENCODER")
        if not directory or not binary:
            self.skipTest("requires prepared stock references and texture encoder")
        encoder = Path(binary).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for doc in (body(),print_source()):
                applied = apply(doc,{})
                a = store_materials(None,root,geometry=(applied,b""))
                a["automotive"] = plan(applied)
                row0 = a["automotive"][0]
                ink = (root/a["images"][0]["path"]).read_bytes() if a["images"] else None
                expected = packed(row0["paintFinish"],ink)
                for suffix in ("_hi","_mid",""):
                    path = Path(directory)/("phoenix"+suffix+".zft")
                    draw = extract(path)["drawable"]
                    fragment = ReferenceFragment(path)
                    writer = MaterialCompiler(fragment,draw,root,encoder)
                    first = writer.compile(a,root,tier=suffix)
                    self.assertFalse(writer.surface_slots)
                    self.assertFalse(writer.vehicle_channels)
                    template = writer.templates[0]
                    self.assertEqual(template["name_hash"],"412da645" if suffix else "476ac73a")
                    shader = fragment.ptr(fragment.ptr(fragment.group+16)+8*first)
                    samplers = sampler_objects(fragment,dict(template,record_off=shader))
                    if suffix:
                        from conversion_report import _constants
                        params = _constants(fragment,shader,template["constants"])
                        self.assertAlmostEqual(params["fresnel"][0],row0["paintFinish"]["fresnelFactor"])
                        self.assertEqual(samplers["c6f46e79"],writer.texture(expected,True,two_channels=True))
                    else:
                        for pair in (COLOUR,SPECULAR,NORMAL):
                            self.assertEqual(len({samplers[k] for k in pair}),1)
                        self.assertEqual({samplers[k] for k in SPECULAR},
                                         {writer.texture(expected,True,two_channels=True)})
