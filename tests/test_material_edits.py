"""Source-preserving project appearance overlays and optional native shader readback."""
import base64
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from automotive import plan
from complex_drawable import material_uv
from material_edits import apply, preview_only
from material_sources import image_bytes, store_materials
from native_materials import MaterialCompiler, solid_png, srgb, front_variants, white_led_slots


def uri(rgba):
    return "data:image/png;base64," + base64.b64encode(solid_png(rgba)).decode("ascii")


def model():
    return dict(materials=[dict(name="Finish", extras=dict(resolvedPaint=dict(channel=0)),
                                pbrMetallicRoughness=dict(baseColorFactor=[.2, .4, .6, .7],
                                                          baseColorTexture=dict(index=0))),
                           dict(name="Lamp"), dict(name="Cover")],
                meshes=[dict(primitives=[dict(material=i) for i in [0, 0, 1, 2]])],
                textures=[dict(source=i) for i in range(2)],
                images=[dict(uri=uri(color)) for color in ([255]*4, [128, 128, 255, 255])])


class EditedMaterial(unittest.TestCase):
    def setUp(self):
        self.doc = model()
        self.original = deepcopy(self.doc)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def tearDown(self):
        self.assertEqual(self.doc, self.original)

    def test_existing_documents_are_unchanged(self):
        self.assertIs(apply(self.doc, {}), self.doc)
        self.assertEqual(plan(apply(self.doc, {"material_overrides": {"Cover": "glass"}}),
                              {"Cover": "glass"})[2]["shader"], "fa9cc069")

    def test_shared_branch_and_independent_copy(self):
        cfg = dict(material_copies=[dict(source=0, name="Custom", primitives=[[0, 1]])],
                   paint_channels={"0": [.6, .4, .2]},
                   material_edits={"3": dict(baseColorFactor=[1, 0, 0, .3], roughnessFactor=.1,
                                             metallicFactor=.7, textures={"baseColorTexture": 1})},
                   material_overrides={"Custom": "glass"})
        original = deepcopy(cfg)
        doc = apply(self.doc, cfg)
        rows = plan(doc, cfg["material_overrides"])
        self.assertEqual([p["material"] for p in doc["meshes"][0]["primitives"]], [0, 3, 1, 2])
        self.assertEqual(rows[0]["linear"], [.6, .4, .2, .7])
        self.assertEqual(rows[3]["linear"], [1, 0, 0, .3])
        self.assertEqual((rows[3]["metallic"], rows[3]["roughness"]), (.7, .1))
        self.assertEqual(rows[3]["shader"], "fa9cc069")
        self.assertEqual(doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"], 0)
        self.assertEqual(cfg, original)

    def test_normal_scale_common_transform_and_original_surface(self):
        doc = model()
        doc["materials"][0]["_gtaSurface"] = dict(intensity=1.5, bumpiness=.5, missingSpecular="missing")
        edit = dict(normalScale=.2, specularFactor=1.8, uvScale=[2, 4], uvOffset=[.1, -.2],
                    textures=dict(normalTexture=1, specularTexture=0))
        mat = apply(doc, {"material_edits": {"0": edit}})["materials"][0]
        self.assertEqual(mat["normalTexture"]["scale"], .2)
        self.assertEqual(mat["_gtaSurface"]["bumpiness"], .2)
        self.assertEqual(mat["_gtaSurface"]["intensity"], 1.8)
        self.assertNotIn("missingSpecular", mat["_gtaSurface"])
        self.assertEqual(material_uv(mat, {"TEXCOORD_0": [(.5, .25)]})["TEXCOORD_0"], [(1.1, .8)])

    def test_new_normal_inherits_non_default_primary_coordinates(self):
        from complex_drawable import compatible_samplers
        doc = model()
        ref = doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]
        ref["extensions"] = dict(KHR_texture_transform=dict(texCoord=1, scale=[4, 2]))
        edited = apply(doc, dict(material_edits={"0": dict(textures=dict(normalTexture=1))}))
        mat, warnings = compatible_samplers(edited["materials"][0], plan(edited)[0])
        self.assertFalse(warnings)
        self.assertEqual(mat["normalTexture"]["index"], 1)
        self.assertEqual(material_uv(mat, {"TEXCOORD_1": [(.25, .75)]})["TEXCOORD_0"], [(1., 1.5)])

    def test_gta_surface_conflicts_and_moving_to_glass(self):
        doc = model()
        m = doc["materials"][0]
        m["_gtaSurface"] = dict(map=dict(index=1), intensity=1.5)
        edit = dict(roughnessFactor=.5, metallicFactor=.25, specularFactor=1.8,
                    textures=dict(metallicRoughnessTexture=1))
        cfg = dict(material_edits={"0": edit})
        self.assertEqual(preview_only(m, edit), ["metallicFactor", "metallicRoughnessTexture", "roughnessFactor"])
        original = m["pbrMetallicRoughness"]
        self.assertEqual(apply(doc, cfg)["materials"][0]["pbrMetallicRoughness"], original)
        self.assertEqual(apply(doc, cfg, preview=True)["materials"][0]["pbrMetallicRoughness"]["metallicFactor"], .25)
        cfg["material_overrides"] = {"Finish": "glass"}
        glass = apply(doc, cfg)["materials"][0]
        self.assertEqual(glass["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"], 1)
        self.assertEqual(glass["_gtaSurface"]["intensity"], 1.5)
        self.assertEqual(preview_only(m, edit, "glass"), ["specularFactor"])

    def test_lighting_verifies_original_and_binds_edited_copy(self):
        from glb_geometry import read_geometry_source
        from light_assignments import resolve, fingerprint
        path = Path(__file__).parent/"fixtures/panel_vehicle/panel_vehicle.glb"
        doc, blob = read_geometry_source(path)
        mesh = doc["nodes"][8]["mesh"]
        index = doc["meshes"][mesh]["primitives"][0]["material"]
        target = len(doc["materials"])
        change = dict(role="daytime", mask="Solid", color=[1., .5, .1], strength=3.)
        cfg = dict(material_copies=[dict(source=index, name="Independent", primitives=[[mesh, 0]])],
                   material_edits={str(target): dict(emissiveFactor=[.5, .5, .1])},
                   lighting=dict(version=1, source=fingerprint(doc, blob), changes={"8:0": change}))
        edited = apply(doc, cfg)
        assignments = resolve(edited, blob, cfg, source_doc=doc)
        self.assertEqual({idx for _, idx, _, _ in assignments.values()}, {target})
        with self.assertRaisesRegex(ValueError, "Lighting source changed"):
            resolve(edited, bytes(blob) + b"x", cfg, source_doc=doc)

    def test_reassign_remove_and_restore(self):
        paint = uri([50, 150, 200, 80])
        edits = {"0": dict(textures=dict(baseColorTexture=paint, metallicRoughnessTexture=paint)),
                 "1": dict(textures=dict(emissiveTexture=paint))}
        changed = apply(self.doc, dict(material_edits=edits))
        self.assertEqual(len(changed["textures"]), 3)
        self.assertEqual(changed["materials"][1]["emissiveTexture"], dict(index=2))
        self.assertEqual(image_bytes(None, changed, b"", changed["images"][2])[0], solid_png([50, 150, 200, 80]))
        edits["0"]["textures"]["baseColorTexture"] = None
        self.assertNotIn("baseColorTexture", apply(self.doc, dict(material_edits=edits))["materials"][0]["pbrMetallicRoughness"])
        del edits["0"]["textures"]["baseColorTexture"]
        self.assertEqual(apply(self.doc, dict(material_edits=edits))["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"], dict(index=0))

    def test_preview_controls_never_enter_export(self):
        edits = dict(clearcoatFactor=.3, clearcoatRoughnessFactor=.1, doubleSided=True,
                     alphaMode="MASK", alphaCutoff=.7, specularFactor=.7, occlusionStrength=.5,
                     specularColorFactor=[.1, .2, .3],
                     textures=dict(occlusionTexture=0, clearcoatTexture=1, opacityTexture=1, specularTexture=0))
        cfg = {"material_edits": {"0": edits}}
        warnings = []
        self.assertEqual(apply(self.doc, cfg, warnings=warnings), self.doc)
        self.assertEqual(len(preview_only(self.doc["materials"][0], edits)), 12)
        self.assertIn("specularColorFactor", warnings[0])
        m = apply(self.doc, cfg, preview=True)["materials"][0]
        self.assertEqual(m["occlusionTexture"]["strength"], .5)
        self.assertEqual(m["extensions"]["KHR_materials_clearcoat"]["clearcoatFactor"], .3)
        self.assertEqual(m["alphaMode"], "MASK")

    def test_reject_stale_components_and_bad_values(self):
        for edit in (dict(unknown=.5), dict(roughnessFactor=True), dict(normalScale=float("nan")),
                     dict(metallicFactor=.1, alphaMode="ADD"), dict(uvOffset=[1]),
                     dict(textures=dict(normalTexture=-1)), dict(textures=dict(normalTexture=2)),
                     dict(textures=dict(normalTexture=True)), dict(textures=dict(normalTexture="../oops.png")),
                     dict(textures=dict(occlusionTexture=2)), dict(textures=dict(opacityTexture="../oops.png")),
                     dict(textures=dict(clearcoatTexture=uri([128]*4).replace("image/png", "image/jpeg"))),
                     dict(textures=dict(normalTexture="data:image/png;base64,abc!"))):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                apply(self.doc, dict(material_edits={"0": edit}))
        for invalid in (dict(paint_channels={"5": [1]*3}), dict(material_edits={"3": {}}),
                        dict(material_copies=[dict(source=0, name="Other", primitives=[[0, 2]])]),
                        dict(material_copies=[dict(source=-1, name="Other", primitives=[[0, 1]])]),
                        dict(material_copies=[dict(source=1, name="Cover", primitives=[[0, 2]])])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                apply(self.doc, invalid)

    def test_explicit_light_controls_survive_automatic_emitter_detection(self):
        for strength in [0, 2]:
            doc = apply(self.doc, dict(material_edits={"1": dict(emissiveFactor=[1]*3, emissiveStrength=strength)}))
            rows = plan(doc, {"Lamp": "light"})
            self.assertEqual(rows[1]["emission"], [strength]*3)
            self.assertEqual(white_led_slots(doc, rows, {}, {}, {1: True}), set())
            regions = {"0:2:0": (1, "left", [1, 2, 3])}
            self.assertEqual(front_variants(dict(doc, automotive=rows), regions, {}, set()), {})

    def test_project_and_exchange_preserve_custom_textures_and_source(self):
        import project
        home = patch.object(project, "HOME", self.root)
        home.start()
        self.addCleanup(home.stop)
        source = Path(__file__).resolve().parents[1]/"examples/kiri86/kiri86.glb"
        project_file = self.root/"edited.vehicle"
        p = project.load(source.with_suffix(".vehicle"))
        p["source"] = str(source)
        texture = uri([230, 200, 120, 255])
        p["config"]["material_edits"] = {"0": dict(baseColorFactor=[.25, .75, .2, 1],
                                                   textures=dict(baseColorTexture=texture, occlusionTexture=texture))}
        project.save(project_file, p)
        self.assertEqual(project.validate(project.load(project_file), source_only=True)[0]["linear"],
                         [.25, .75, .2, 1])
        dest = self.root/"project.zip"
        project.export(p, dest)
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(len([s for s in z.namelist() if s.startswith("assets/forge-materials/")]), 1)
            self.assertNotIn(b"base64,", z.read("vehicle.json"))
        with patch.object(project, "project_directory", return_value=self.root):
            restored = project.load(project.unpack(dest))
        self.assertEqual(restored["config"], p["config"])
        self.assertEqual(Path(restored["source"]).read_bytes(), source.read_bytes())

    def test_exchange_rejects_replaced_images_and_traversal(self):
        from material_exchange import restore
        for path in ["../other.png", "assets/forge-materials/" + "a"*64 + ".png"]:
            if path.startswith("assets"):
                (self.root/path).parent.mkdir(parents=True)
                (self.root/path).write_bytes(b"replacement")
            with self.assertRaises(ValueError):
                restore(dict(material_edits={"0": dict(textures=dict(normalTexture=path))}), self.root)

    def test_role_defaults_use_the_same_free_channels_in_studio_and_native(self):
        for role, expected in (("chrome", (1, .1)), ("rubber", (0, .85))):
            cfg = dict(material_overrides={"Finish": role})
            self.assertIs(apply(self.doc, cfg), self.doc)
            cfg["material_edits"] = {"0": {"useRoleDefaults": True}}
            for preview in (True, False):
                m = apply(self.doc, cfg, preview=preview)["materials"][0]
                self.assertEqual(tuple(m["pbrMetallicRoughness"][k] for k in
                                       ("metallicFactor", "roughnessFactor")), expected)
            cfg["material_edits"]["0"]["roughnessFactor"] = .13
            m = apply(self.doc, cfg)["materials"][0]
            self.assertEqual(m["pbrMetallicRoughness"]["roughnessFactor"], .13)
        doc = model()
        doc["materials"][0]["_gtaSurface"] = dict(map=dict(index=1), intensity=1.5)
        cfg["material_edits"]["0"].pop("roughnessFactor")
        self.assertEqual(apply(doc, cfg), doc)

    def test_glass_coverage_is_linear_uv_compatible_and_keeps_source_colour(self):
        from io import BytesIO
        from PIL import Image
        from material_pixels import glass_coverage
        from complex_drawable import compatible_samplers
        mask = uri([128, 213, 1, 0])
        cfg = {"material_edits": {"0": {"alphaMode": "BLEND", "uvOffset": [.2, .4],
                                          "textures": {"opacityTexture": mask}}}}
        doc = apply(self.doc, cfg)
        surface = doc["materials"][0]
        self.assertEqual(surface["_glassCoverage"]["index"], 2)
        self.assertEqual(apply(self.doc, cfg, preview=True)["materials"][0]["opacityTexture"]["index"], 2)
        self.assertEqual(material_uv(surface, {"TEXCOORD_0": [(0., 0.)]})["TEXCOORD_0"], [(.2, .4)])
        pixels = glass_coverage(solid_png([21, 100, 243, 128]), solid_png([128, 213, 1, 0]))
        with Image.open(BytesIO(pixels)) as image:
            self.assertEqual(image.getpixel((0, 0)), (21, 100, 243, 64))
        surface["_glassCoverage"]["texCoord"] = 1
        effective, notes = compatible_samplers(surface, plan(doc)[0])
        self.assertNotIn("_glassCoverage", effective)
        self.assertIn("Independent opacity UVs", notes[0])

    def test_scalar_specular_gain_is_applied_once_on_an_authored_gta_surface(self):
        from gta5_surface import native_surface
        doc = model()
        doc["materials"][0]["_gtaSurface"] = dict(intensity=1.5)
        for value in (0., .4, 1., 2.5, 64.):
            cfg = {"material_edits": {"0": {"specularFactor": value}}}
            surface = apply(doc, cfg)["materials"][0]["_gtaSurface"]
            if value > 1:
                self.assertEqual(native_surface(surface, .35), ({"specMapIntMask": (value, 0., 0.)}, (1., .35)))
            else:
                self.assertEqual(native_surface(surface, .35), ({}, (value, .35)))
            self.assertEqual(native_surface(dict(surface, map={"index": 0}), .35),
                             ({"specMapIntMask": (value, 0., 0.)}, None))
        self.assertEqual(native_surface({"intensity": .4}, .35), ({}, (.4, .35)))

    def test_native_single_variable_material_pairs(self):
        """Read the referenced pixel blocks and parameter buffers, not sidecar labels."""
        import struct
        from reference_fragment import PHYSICAL, ReferenceFragment
        from reference_data import extract
        from native_finishes import sampler_objects
        from conversion_report import _constants
        from tools import setup_sources
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        tool = os.getenv("FORGE_TEST_ENCODER")
        if not directory or not tool:
            self.skipTest("requires locally prepared stock references and verified texture encoder")
        encoder = Path(tool).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        base = dict(baseColorFactor=[.2, .3, .4, .8], metallicFactor=.25, roughnessFactor=.5)
        materials = [dict(name=f"Surface {i}", pbrMetallicRoughness=base.copy()) for i in range(10)]
        for i in (4, 5):
            materials[i]["alphaMode"] = "BLEND"
        for i in (6, 7):
            materials[i]["_gtaSurface"] = {"intensity": 1.}
        materials[8]["extras"] = dict(resolvedPaint=dict(channel=1))
        cfg = dict(material_edits={
            "1": {"metallicFactor": .85}, "2": {"roughnessFactor": .05},
            "3": {"baseColorFactor": [.85, .3, .4, .8]},
            "5": {"textures": {"opacityTexture": uri([64, 255, 255, 255])}},
            "6": {"specularFactor": 2.5}, "7": {"specularFactor": 5.},
            "9": {"useRoleDefaults": True}},
            material_overrides={"Surface 9": "rubber"}, paint_channels={"1": [.2, .9, .4]})
        doc = apply(dict(materials=materials, meshes=[]), cfg)
        appearance = store_materials(self.root/"car.glb", self.root, geometry=(doc, b""))
        appearance["automotive"] = plan(doc, cfg["material_overrides"])
        for suffix in ("_hi", "_mid", ""):
            with self.subTest(suffix=suffix):
                source = Path(directory)/("phoenix" + suffix + ".zft")
                draw = extract(source)["drawable"]
                f = ReferenceFragment(source)
                compiler = MaterialCompiler(f, draw, self.root/"textures", encoder)
                first = compiler.compile(appearance, self.root)
                data, params = [], []
                for i, template in enumerate(compiler.templates):
                    shader = f.ptr(f.ptr(f.group+16)+8*(first+i))
                    slots = sampler_objects(f, dict(template, record_off=shader))
                    def pixels(key):
                        start = struct.unpack_from("<Q", f.v, slots[key] + 24)[0] - PHYSICAL
                        self.assertTrue(0 <= start < len(f.p))
                        return bytes(f.p[start:start+65536])
                    data.append({key: pixels(key) for key in ("c8e8c282", "c6f46e79") if key in slots})
                    params.append(_constants(f, shader, template["constants"]))
                diffuse, surface = "c8e8c282", "c6f46e79"
                for index in (3, 8):
                    self.assertNotEqual(data[0][diffuse], data[index][diffuse])
                self.assertNotEqual(data[4][diffuse], data[5][diffuse])
                self.assertEqual(data[4][surface], data[5][surface])
                for index in (1, 2, 9):
                    self.assertEqual(data[0][diffuse], data[index][diffuse])
                    if suffix:
                        self.assertNotEqual(data[0][surface], data[index][surface])
                if suffix:
                    self.assertEqual(data[0][surface], data[3][surface])
                    self.assertEqual(data[6], data[7])
                    self.assertEqual(params[6]["specMapIntMask"], (2.5, 0., 0.))
                    self.assertEqual(params[7]["specMapIntMask"], (5., 0., 0.))
                else:
                    self.assertNotIn(surface, data[0])

    def test_native_shader_readback_per_tier(self):
        from reference_fragment import ReferenceFragment
        from reference_data import extract
        from native_finishes import sampler_objects
        from conversion_report import _constants
        from tools import setup_sources
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        tool = os.getenv("FORGE_TEST_ENCODER")
        if not directory or not tool:
            self.skipTest("requires locally prepared stock references and verified texture encoder")
        encoder = Path(tool).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        edits = {"0": dict(baseColorFactor=[.1, .6, .25, 1], metallicFactor=.7, roughnessFactor=.25,
                           normalScale=.4, textures=dict(baseColorTexture=None, normalTexture=1)),
                 "1": dict(emissiveFactor=[1, .2, .1], emissiveStrength=7),
                 "2": dict(alphaMode="BLEND", baseColorFactor=[.2, .3, .4, .25])}
        doc = apply(self.doc, dict(material_edits=edits))
        result = store_materials(self.root/"car.glb", self.root, geometry=(doc, b""))
        result["automotive"] = plan(doc)
        for suffix in ("_hi", "_mid", ""):
            with self.subTest(suffix=suffix):
                source = Path(directory)/("phoenix" + suffix + ".zft")
                draw = extract(source)["drawable"]
                f = ReferenceFragment(source)
                compiler = MaterialCompiler(f, draw, self.root/"textures", encoder)
                first = compiler.compile(result, self.root)
                for i, template in enumerate(compiler.templates):
                    shader = f.ptr(f.ptr(f.group+16)+8*(first+i))
                    bindings = sampler_objects(f, dict(template, record_off=shader))
                    if i in (0, 2):
                        rgb = edits[str(i)]["baseColorFactor"]
                        raw = solid_png([*(srgb(x) for x in rgb[:3]), round(rgb[3]*255)])
                        self.assertEqual(bindings["c8e8c282"], compiler.texture(raw, False))
                    params = _constants(f, shader, template["constants"])
                    if i == 0 and suffix:
                        self.assertEqual(bindings["c6f46e79"], compiler.texture(solid_png([178, 64, 0, 255]), True, True))
                        self.assertAlmostEqual(params["bumpiness"][0], .4, places=5)
                    if i == 1 and suffix:
                        self.assertEqual(params["emissiveMultiplier"], (7.,))
                        self.assertEqual(tuple(params["emissiveGammaExponent"]), (1., 1., 1.))
                        self.assertEqual(bindings["8e0d63ee"], compiler.texture(solid_png([255, srgb(.2), srgb(.1), 255]), False))
