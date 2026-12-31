"""Fixture invariants across importer, editor, shader selection and encoded descriptors."""
import copy
import os
from pathlib import Path
import tempfile
import unittest

from automotive import plan
from gta5_surface import native_surface
from native_finishes import COLOUR, NORMAL, SPECULAR, classify_finishes, sampler_objects
from native_materials import MaterialCompiler, solid_png


def swatch():
    return dict(pbrMetallicRoughness=dict(baseColorFactor=[0.,0.,0.,1.], metallicFactor=0., roughnessFactor=.65),
                extras=dict(sourceShader="vehicle_mesh",samplers=dict(diffusesampler="black"),
                            samplerBindings=dict(diffusesampler=dict(status="missing"))),
                _gtaSurface=dict(reflection=.45, missingSpecular="data"))


def classified(directory, *materials):
    doc = dict(materials=list(materials), textures=[dict(source=0),dict(source=1)],
               images=[dict(path="base.png"),dict(path="spec.png")])
    doc["automotive"] = plan(doc)
    classify_finishes(doc,directory)
    return doc


class LocalNeutralInputs(unittest.TestCase):
    @staticmethod
    def source(values=((17, 17, 17, 255),)):
        from glb_geometry import GeometryDocument
        from gta5_surface import local_surface_swatches
        missing = dict(extras=dict(sourceShader="vehicle_mesh",
                                   vectors=dict(matDiffuseColor=dict(x=2, y=5, z=5)),
                                   samplers=dict(diffusesampler="interior_gray"),
                                   samplerBindings=dict(diffusesampler=dict(status="missing"))))
        d = GeometryDocument(asset=dict(generator="Vehicle Forge"), extras=dict(sourceModel="fixture"),
                             materials=[missing], images=[], bufferViews=[], textures=[],
                             meshes=[dict(primitives=[dict(material=0)])])
        data = bytearray()
        for i, rgba in enumerate(values):
            image = solid_png(rgba)
            d["images"].append(dict(bufferView=i, mimeType="image/png"))
            d["textures"].append(dict(source=i))
            d["bufferViews"].append(dict(buffer=0, byteLength=len(image), byteOffset=len(data)))
            data.extend(image)
            peer = copy.deepcopy(missing)
            peer["extras"].update(samplers=dict(diffusesampler=f"grey{i}"),
                                  samplerBindings=dict(diffusesampler=dict(status="bound")))
            peer["pbrMetallicRoughness"] = dict(baseColorTexture=dict(index=i))
            d["materials"].append(peer)
            d["meshes"][0]["primitives"].append(dict(material=i+1))
        d._surface_swatches = local_surface_swatches(d, data)
        return d, data

    def test_estimate_uses_source_code_value_without_resolving_missing_map(self):
        from gta5_paint import linear
        from gta5_surface import apply_missing_swatches
        d, _ = self.source()
        result = apply_missing_swatches(d)["materials"][0]
        self.assertNotIn("pbrMetallicRoughness", d["materials"][0])
        self.assertEqual(result["pbrMetallicRoughness"]["baseColorFactor"], [linear(17)]*3+[1.])
        self.assertTrue(result["_surfaceApproximation"])
        self.assertEqual(result["extras"]["samplerBindings"]["diffusesampler"], {"status":"missing"})
        for edit in (dict(baseColorFactor=[1.,0.,0.,1.]), dict(textures=dict(baseColorTexture=1))):
            self.assertIs(apply_missing_swatches(d, dict(material_edits={"0": edit})), d)

    def test_reject_ambiguous_mixed_parts_or_incompatible_inputs(self):
        from gta5_surface import local_surface_swatches
        for colours in (((8,8,8,255),(7,7,7,255)), ((11,12,11,255),), ((12,12,12,248),)):
            self.assertFalse(self.source(colours)[0]._surface_swatches)
        for key in ("mixed", "shader", "paint", "authored", "foreign", "unknown"):
            d, data = self.source()
            m = d["materials"][0]
            if key == "mixed":
                d["meshes"].append(dict(primitives=[dict(material=0)]))
            elif key == "shader":
                m["extras"]["sourceShader"] = "vehicle_mesh_alt"
            elif key == "paint":
                m["extras"]["vectors"]["matDiffuseColor"]["z"] = 1
            elif key == "authored":
                m["pbrMetallicRoughness"] = dict(baseColorFactor=[1.,1.,1.,1.])
            elif key == "foreign":
                d["asset"]["generator"] = "other"
            else:
                m["extras"]["samplers"]["diffusesampler"] = "pattern"
            self.assertFalse(local_surface_swatches(d, data), key)


class ResponseTests(unittest.TestCase):
    def setUp(self):
        clean = tempfile.TemporaryDirectory()
        self.addCleanup(clean.cleanup)
        self.root = Path(clean.name)
        (self.root/"base.png").write_bytes(solid_png((0,0,0,255)))
        (self.root/"spec.png").write_bytes(solid_png((12,200,56,255)))

    def test_reflective_neutral_returns_require_evidence_and_keep_original_colour(self):
        from gta5_paint import linear
        for peer in (False, True):
            m = swatch()
            extra = m["extras"]
            extra["samplers"]["diffusesampler"] = "unavailable"
            if peer:
                m["_surfaceApproximation"] = True
            else:
                extra["sourceShader"] = "vehicle_shuts"
                extra["resolvedPaint"] = dict(variation=0, channel=0, index=2, srgb="080808")
            rgb = [linear(8)]*3 + [1.]
            m["pbrMetallicRoughness"]["baseColorFactor"] = list(rgb)
            row = classified(self.root, m)["automotive"][0]
            self.assertEqual(row.get("surfaceProfile"), "nativeTwoLayer")
            self.assertEqual(row["linear"], rgb)
            for reason in ("manual", "saturated", "bright", "explicit", "no evidence"):
                q = copy.deepcopy(m)
                if reason == "manual":
                    q["_editedSurface"] = True
                elif reason == "saturated":
                    q["pbrMetallicRoughness"]["baseColorFactor"][1] = 0.
                elif reason == "bright":
                    q["pbrMetallicRoughness"]["baseColorFactor"] = [.12]*3+[1.]
                elif reason == "explicit":
                    q["_gtaSurface"]["fresnel"] = 0.
                else:
                    q["extras"].pop("resolvedPaint", None)
                    q.pop("_surfaceApproximation", None)
                self.assertNotIn("surfaceProfile", classified(self.root, q)["automotive"][0], reason)

    def test_explicit_swatch_matches_equivalent_image_with_or_without_spec_map(self):
        material = swatch()
        old = copy.deepcopy(material)
        resolved = copy.deepcopy(material)
        resolved["pbrMetallicRoughness"]["baseColorTexture"] = dict(index=0)
        detailed = copy.deepcopy(material)
        detailed["_gtaSurface"] = dict(map=dict(index=1),reflection=.45)
        a,b,c = classified(self.root,material,resolved,detailed)["automotive"]
        self.assertEqual(material,old)
        self.assertEqual({r["shader"] for r in (a,b,c)},{"4aa38282"})
        self.assertEqual(a["linear"],[0.,0.,0.,1.])
        self.assertEqual(a["surfaceResponse"],b["surfaceResponse"])
        self.assertEqual(a["specular"],.45)
        self.assertEqual(c["surfaceResponse"]["basis"],"source map")
        self.assertEqual(native_surface(material["_gtaSurface"],.65),({},(.45,.65)))
        (self.root/"spec.png").write_bytes(solid_png((0,210,56,255)))
        self.assertNotIn("surfaceProfile",classified(self.root,detailed)["automotive"][0])

    def test_black_without_evidence_and_manual_edits_are_not_coated(self):
        m = swatch()
        for change in (dict(_editedSurface=True),dict(_trimApproximation=True),dict(alphaMode="BLEND"),
                       dict(extras={}),dict(_gtaSurface=dict(reflection=0,missingSpecular="data")),
                       dict(_gtaSurface=dict(reflection=.45,intensity=0,missingSpecular="data"))):
            self.assertNotIn("surfaceProfile",classified(self.root,dict(m,**change))["automotive"][0])
        for key,value in (("sourceShader","vehicle_tire"),("sourceShader","vehicle_interior"),
                          ("samplers",dict(diffusesampler="unresolved")),
                          ("samplerBindings",dict(diffusesampler=dict(status="ambiguous")))):
            changed = copy.deepcopy(m)
            changed["extras"][key] = value
            self.assertNotIn("surfaceProfile",classified(self.root,changed)["automotive"][0])

    def test_dielectric_and_authored_responses_are_separate(self):
        m = dict(pbrMetallicRoughness=dict(metallicFactor=0.,roughnessFactor=.62))
        for ior,expected in [(1.,0.), (1.5,.04), (2.,1/9)]:
            ext = dict(KHR_materials_ior=dict(ior=ior))
            row = plan(dict(materials=[dict(m,extensions=ext)]))[0]
            self.assertAlmostEqual(row["surfaceResponse"]["intensity"],expected)
            self.assertAlmostEqual(row["specular"]*.04,expected)
        ext = dict(KHR_materials_specular=dict(specularFactor=0.))
        row = plan(dict(materials=[dict(m,extensions=ext)]))[0]
        self.assertEqual(row["surfaceResponse"]["intensity"],0)
        m["pbrMetallicRoughness"]["metallicFactor"] = .7
        self.assertEqual(plan(dict(materials=[m]))[0]["surfaceResponse"]["intensity"],.7)
        m["pbrMetallicRoughness"]["metallicRoughnessTexture"] = dict(index=0)
        self.assertNotIn("basis",plan(dict(materials=[m]))[0]["surfaceResponse"])

    def test_tinted_trim_is_not_exterior_paint_and_active_rgb_is_separate(self):
        m = dict(name="stitch leather", extras=dict(sourceShader="vehicle_detail2",
                 resolvedPaint=dict(channel=1, variation=0, srgb="080808")),
                 pbrMetallicRoughness=dict(baseColorFactor=[0., 1., 0., 1.], metallicFactor=0.))
        row = plan(dict(materials=[m]))[0]
        self.assertEqual(row["surfaceResponse"]["category"], "leather")
        self.assertEqual(row["sourcePaint"]["srgb"], "080808")
        self.assertEqual(row["activeFactorSRGB"], [0,255,0])

    def test_packed_paint_fresnel_does_not_create_a_gain(self):
        m = dict(extras=dict(sourceShader="vehicle_paint1", resolvedPaint=dict(channel=0),
                 specularTexture=dict(index=0), vectors={"specularFresnel": {"x": .71}}),
                 pbrMetallicRoughness=dict(metallicFactor=.3))
        data = plan(dict(materials=[m]))[0]["surfaceResponse"]
        self.assertEqual((data["fresnel"], data["basis"], data["intensity"]), (.71, "metallic", .3))
        self.assertTrue(data["packedResponse"])

    def test_edge_block_preserves_map_and_rejects_artwork_transparency_and_fresnel(self):
        from PIL import Image
        m = swatch()
        m["pbrMetallicRoughness"]["baseColorTexture"] = dict(index=0)
        m["extras"]["samplerBindings"]["diffusesampler"].update(texture="source", status="bound")
        path = self.root / "base.png"
        for xy, rgba, paired in [((0,127), (0,4,132,255), True), ((20,20),(0,4,132,255),False),
                                 ((0,127),(0,4,132,0),False)]:
            img = Image.new("RGBA", (128,128), (0,0,0,255))
            img.putpixel(xy,rgba)
            img.save(path)
            before = path.read_bytes()
            row = classified(self.root,m)["automotive"][0]
            self.assertEqual("surfaceProfile" in row, paired)
            self.assertEqual(path.read_bytes(), before)
        path.write_bytes(solid_png((0,0,0,255)))
        for authored in [dict(m,_editedSurface=True),dict(m,_gtaSurface=dict(m["_gtaSurface"],fresnel=.6))]:
            self.assertNotIn("surfaceProfile",classified(self.root,authored)["automotive"][0])

    def test_real_native_layer_ownership(self):
        from reference_fragment import ReferenceFragment
        from reference_data import extract
        from tools import setup_sources
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        binary = os.getenv("FORGE_TEST_ENCODER")
        if not directory or not binary:
            self.skipTest("requires prepared stock references and texture encoder")
        encoder = Path(binary).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        for suffix in ("_hi","_mid",""):
            path = Path(directory)/("phoenix"+suffix+".zft")
            draw = extract(path)["drawable"]
            f = ReferenceFragment(path)
            compiler = MaterialCompiler(f,draw,self.root,encoder)
            plain = dict(pbrMetallicRoughness=dict(metallicFactor=0.,roughnessFactor=.6))
            first = compiler.compile(classified(self.root,swatch(),plain),self.root)
            self.assertEqual(compiler.surface_slots,{0})
            owned = {obj for _,obj in compiler.textures.values()}
            for i,template in enumerate(compiler.templates):
                shader = f.ptr(f.ptr(f.group+16)+8*(first+i))
                maps = sampler_objects(f,dict(template,record_off=shader))
                if i == 0 or template["name_hash"] == "476ac73a":
                    for pair in (COLOUR,SPECULAR,NORMAL):
                        self.assertEqual(len({maps[k] for k in pair}),1)
                        self.assertTrue(all(maps[k] in owned for k in pair))
                else:
                    self.assertTrue(all(maps[k] in owned for k in ("c8e8c282","c6f46e79","1e77bf4c")))
