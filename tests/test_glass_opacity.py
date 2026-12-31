"""Automatic glass coverage is an input to both Studio and the native bake."""
import base64
from copy import deepcopy
import os
from pathlib import Path
import struct
import tempfile
import unittest

from automotive import classify, plan
from material_edits import apply
from material_sources import store_materials
from native_materials import MaterialCompiler, solid_png


def sheet(transmission=None, alpha=1., **fields):
    pbr = dict(baseColorFactor=[.2, .3, .4, alpha])
    if transmission is not None:
        fields["extensions"] = {"KHR_materials_transmission": {"transmissionFactor": transmission}}
    return dict(name="Sheet", pbrMetallicRoughness=pbr, **fields)


class GlassOpacity(unittest.TestCase):
    def test_only_opaque_glass_without_authored_opacity_uses_the_studio_estimate(self):
        for material, override, expected in (
                (sheet(1.), None, .16), (sheet(.5), None, .58),
                (sheet(), "glass", .328), (sheet(), None, 1.),
                (sheet(1.), "metal", 1.), (sheet(.8, .25), None, .25),
                (sheet(.8, alphaMode="MASK"), None, 1.),
                (sheet(.8, alphaMode="BLEND"), None, 1.),
                (sheet(alphaMode="BLEND"), "glass", 1.),
                (sheet(.8, opacityTexture=dict(index=0)), None, 1.),
                (sheet(.8, _glassCoverage=dict(index=0)), None, 1.)):
            with self.subTest(material=material, override=override):
                before = deepcopy(material)
                row = classify(material, override=override)
                self.assertAlmostEqual(row["linear"][3], expected)
                self.assertEqual(row["linear"][:3], [.2, .3, .4])
                self.assertEqual(material, before)

    def test_saved_edits_and_copies_do_not_inherit_the_wrong_opacity(self):
        source = dict(materials=[sheet(.5)], meshes=[dict(primitives=[dict(material=0)])])
        before = deepcopy(source)
        for edit, expected in ((dict(baseColorFactor=[.2, .3, .4, 1.]), 1.),
                               (dict(baseColorFactor=[.2, .3, .4, .45]), .45),
                               (dict(alphaMode="OPAQUE"), 1.), (dict(alphaMode="MASK"), 1.),
                               (dict(alphaMode="BLEND"), 1.), (dict(roughnessFactor=.3), .58)):
            cfg = dict(material_copies=[dict(source=0, name="New", primitives=[[0, 0]])],
                       material_edits={"1": edit})
            saved = deepcopy(cfg)
            for preview in (True, False):
                with self.subTest(edit=edit, preview=preview):
                    doc = apply(source, cfg, preview=preview)
                    original, copy = plan(doc)
                    self.assertAlmostEqual(original["linear"][3], .58)
                    self.assertAlmostEqual(copy["linear"][3], expected)
                    self.assertEqual(cfg, saved)
                    self.assertEqual(source, before)

    def test_native_coverage_in_each_referenced_texture_block(self):
        from PIL import Image
        from native_finishes import sampler_objects
        from reference_data import extract
        from reference_fragment import PHYSICAL, ReferenceFragment
        from tools import setup_sources
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        tool = os.getenv("FORGE_TEST_ENCODER")
        if not directory or not tool:
            self.skipTest("requires prepared local references and texture encoder")
        encoder = Path(tool).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))

        def image(rgba):
            data = base64.b64encode(solid_png(rgba)).decode("ascii")
            return dict(uri="data:image/png;base64," + data)

        materials = [sheet(1.), sheet(), sheet(1.), sheet(alphaMode="BLEND"),
                     sheet(1.), sheet(.5), sheet(.5), sheet(alphaMode="BLEND", alpha=.32)]
        for idx, material in enumerate(materials):
            material["name"] = f"Sheet {idx}"
        for i in (2, 3, 4):
            materials[i]["pbrMetallicRoughness"]["baseColorTexture"] = dict(index=0)
        doc = dict(materials=materials, meshes=[], textures=[dict(source=0), dict(source=1)],
                   images=[image([220, 100, 128, 128]), image([128, 255, 0, 0])])
        cfg = dict(material_overrides={"Sheet 1": "glass"},
                   material_edits={"4": dict(textures=dict(opacityTexture=1)),
                                   "5": dict(baseColorFactor=[.2, .3, .4, 1.])})
        edited = apply(doc, cfg)
        expected = [41, 84, 20, 128, 64, 255, 148, 82]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            appearance = store_materials(root/"car.glb", root, geometry=(edited, b""))
            appearance["automotive"] = plan(edited, cfg["material_overrides"])
            for suffix in ("_hi", "_mid", ""):
                source = Path(directory)/("phoenix" + suffix + ".zft")
                f = ReferenceFragment(source)
                compiler = MaterialCompiler(f, extract(source)["drawable"], root/"textures", encoder)
                first = compiler.compile(appearance, root, tier=suffix)
                for i, template in enumerate(compiler.templates):
                    with self.subTest(tier=suffix, sheet=i):
                        self.assertEqual(template["name_hash"], "fa9cc069")
                        shader = f.ptr(f.ptr(f.group+16) + 8*(first+i))
                        obj = sampler_objects(f, dict(template, record_off=shader))["c8e8c282"]
                        start = struct.unpack_from("<Q", f.v, obj+24)[0] - PHYSICAL
                        # Each constant 4x4 image occupies one tiled page. Read
                        # every populated block, including the two lower mips.
                        page = bytes(f.p[start:start+65536])
                        width = f.v[obj+12]
                        self.assertEqual(width, 8 if expected[i] == 255 else 16)
                        blocks = [page[j:j+width] for j in range(0, len(page), width)]
                        active = [b for b in blocks if any(b)]
                        self.assertEqual(len(active), 3)
                        codec = (3, "DXT5") if width == 16 else (1, "DXT1")
                        for data in active:
                            rgba = Image.frombytes("RGBA", (4, 4), data, "bcn", codec)
                            self.assertEqual(rgba.getchannel("A").getextrema(), (expected[i],)*2)
