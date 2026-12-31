"""Synthetic native tables exercise report readback without game data or an encoder."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from complex_drawable import DrawableWriter
from conversion_report import ConversionReport, DIFFUSE, SPECULAR, NORMAL
from native_materials import parameter_hash
from reference_fragment import ReferenceFragment
from vehicle_glass import _subset


class ConversionReportTests(unittest.TestCase):
    def setUp(self):
        material = dict(name="coat", normalTexture={"index": 0}, extras=dict(
            sourceShader="vehicle_mesh", vectors={"unknown": {"x": "3"}},
            samplers={"detailsampler": "fine", "bumpsampler": "blue"}))
        self.doc = dict(nodes=[dict(mesh=0, name="surface")], materials=[material],
                        meshes=[dict(_source_primitives=[3], primitives=[
                            dict(material=0, attributes={"POSITION": 0, "TEXCOORD_0": 0})])],
                        accessors=[dict(count=3)])
        self.appearance = dict(materials=[material], automotive=[dict(shader="412da645")],
                               textures=[dict(source=0)], images=[dict(sha256="image")])
        f = self.f = object.__new__(ReferenceFragment)
        f.v = bytearray(4096)
        f.draw, f.group = 0, 128
        # One drawable level with a single imported section on skeleton joint 1.
        for at, address in [(80, 192), (192, 208), (208, 224), (232, 320), (256, 336),
                            (264, 352), (320, 512), (144, 640), (640, 672), (648, 736)]:
            f.link(at, address)
        struct.pack_into("<H", f.v, 240, 1)
        struct.pack_into("<H", f.v, 336, 1)
        struct.pack_into("<H", f.v, 152, 2)
        f.v[352] = 2
        # Donor and generated shader metadata, texture slots and constant buffers.
        for shader, slots, block, value in [(672, 880, 960, 1.), (736, 912, 1024, 0.)]:
            struct.pack_into("<I", f.v, shader, 0x412da645)
            f.link(shader+32, 800)
            f.link(shader+16, slots)
            f.link(shader+8, block)
            f.link(block, block+16)
            struct.pack_into("<f", f.v, block+16, value)
        f.link(136, 1104)
        f.link(1136, 1168)
        f.link(1152, 1184)
        struct.pack_into("<H", f.v, 1160, 3)
        textures = {}
        for i in range(3):
            old, new = 1232+128*i, 1696+128*i
            f.link(880+8*i, old)
            struct.pack_into("<Q", f.v, old+80, 6)
            f.link(old+48, old+96)
            f.link(old+96, old+85)
            struct.pack_into("<I", f.v, old+88, 30+i)
            f.link(912+8*i, new)
            f.link(1184+8*i, new)
            struct.pack_into("<I", f.v, 1168+4*i, 40+i)
            textures[f"generated_{i}"] = (40+i, new)
        self.template = dict(record_off=672, name_hash="412da645",
                             textures=[dict(param=i, param_hash=k)
                                       for i, k in enumerate((DIFFUSE, SPECULAR, NORMAL))],
                             constants=[dict(hash=f"{parameter_hash(k):08x}", buffer=3, offset=i*4,
                                             count=3 if i == 2 else 1)
                                        for i, k in enumerate(("bumpiness", "fresnel", "specMapIntMask"))])
        self.compiler = SimpleNamespace(templates=[self.template], textures=textures)
        self.writer = SimpleNamespace(f=f, slot_base=1, retained_sections={}, section_sources={512: (0, 3, 0, 0, 1, 3, 1)})
        self.ref = dict(drawable=dict(shaders=[self.template], skeleton=[dict(name="window", index=1)]))

    def record(self, **kwargs):
        report = ConversionReport(self.doc, self.appearance, **kwargs)
        report.record("High", self.writer, self.ref, self.compiler)
        return report

    def test_generated_back_requires_an_exact_reverse_and_is_reported_separately(self):
        points = [(0.,0.,0.), (0.,1.,0.), (1.,0.,0.)]
        normals = [(0.,0.,-1.)]*3 + [(0.,0.,1.)]*3
        self.writer.section_backs = {}
        def encode(ix):
            def geometry(pts, ns, streams, indices, joint, family):
                self.assertNotIn("_undertrayBack", streams)
                return 512, None
            self.writer.geometry = geometry
            uv = {"_origin": [(0,3,0)]*6, "_undertrayBack": [False]*3 + [True]*3}
            DrawableWriter.encode_section(self.writer, (points*2, normals, uv, ix, 1, 0))
        encode([0,1,2,3,5,4])
        section = self.record().data["tiers"]["High"]["levels"][0][0]
        self.assertEqual((section["triangles"],section["generatedBackfaces"]), (2,1))
        for bad in ([0,1,2,3,4,5], [0,1,2,3,5,4,3,5,4], [0,1,2,0,5,4]):
            with self.assertRaisesRegex(ValueError, "undertray"):
                encode(bad)
        normals[5] = (0.,0.,-1.)
        with self.assertRaisesRegex(ValueError, "undertray"):
            encode([0,1,2,3,5,4])

    def test_glass_subset_keeps_original_primitive_and_native_shader_evidence(self):
        self.writer.section_sources.clear()
        uv = {"_origin": [(0, 3, 0)]*4}
        item = _subset(([None]*4, [None]*4, uv, [], 0, 0), [3, 2, 0], 1)
        def geometry(pts, ns, streams, ix, joint, family):
            self.assertNotIn("_origin", streams)
            return 512, None
        self.writer.geometry = geometry
        DrawableWriter.encode_section(self.writer, item)
        report = self.record(assembly=SimpleNamespace(bindings={}, diagnostics={"lf": {"wheel": {}}}))
        with TemporaryDirectory() as out:
            path = Path(out)/"conversion-report.json"
            report.save(path)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("lf", data["wheelCorners"])
        section = data["tiers"]["High"]["levels"]["0"][0]
        self.assertEqual((section["primitive"], section["joint"], section["nativeSlot"]), (3, "window", 1))
        self.assertEqual(data["sourceMaterials"][0]["sourceShader"], "vehicle_mesh")
        self.assertIn("unknown", str(data["decisions"][0]["unresolved"]))
        self.assertIn("fine", str(data["decisions"][0]["unresolved"]))
        tier = data["tiers"]["High"]
        self.assertEqual(tier["templates"]["0"]["parameters"]["bumpiness"], [1])
        self.assertEqual(tier["templates"]["0"]["textures"][DIFFUSE], "0000001e")
        self.assertEqual(tier["materials"][0]["changedParameters"], {"bumpiness": [0]})
        self.assertEqual(tier["materials"][0]["generatedTextures"][NORMAL], "generated_2")

    def test_rejects_stale_donor_bindings_and_missing_parameters(self):
        for i in range(3):
            self.f.link(912+8*i, 1232+128*i)
            with self.assertRaisesRegex(ValueError, "donor inheritance"):
                self.record()
            self.f.link(912+8*i, 1696+128*i)
        self.template["constants"].pop()
        with self.assertRaisesRegex(ValueError, "specMapIntMask"):
            self.record()

    def test_rejects_missing_image_and_invalid_texture_dictionary(self):
        self.appearance["textures"][0]["source"] = -1
        with self.assertRaisesRegex(ValueError, "normalTexture"):
            self.record()
        self.appearance["textures"][0]["source"] = 0
        self.f.v[1168] = 0
        with self.assertRaisesRegex(ValueError, "texture dictionary"):
            self.record()

    def test_detects_invalid_sections_and_lost_wheel_bindings(self):
        with self.assertRaisesRegex(ValueError, "Missing imported wheel"):
            self.record(assembly=SimpleNamespace(bindings={(8, 1): "wheel"}))
        self.f.v[352] = 0
        with self.assertRaisesRegex(ValueError, "joint"):
            self.record()
        self.f.v[352] = 2
        self.f.v[336] = 0
        with self.assertRaisesRegex(ValueError, "material"):
            self.record()
        self.f.v[336] = 1
        self.writer.section_sources[512] = (0, 3, 0, 0, 1, 3, 2)
        with self.assertRaisesRegex(ValueError, "more than once"):
            self.record()

    def test_retained_section_and_filtered_sampler_are_explicit(self):
        self.writer.section_sources.clear()
        self.f.v[336] = 0
        with self.assertRaisesRegex(ValueError, "retained donor assignment"):
            self.record()
        self.writer.retained_sections[512] = 0
        self.appearance["materials"] = [dict(name="coat")]
        data = self.record(source_materials=self.doc["materials"]).data
        self.assertTrue(data["tiers"]["High"]["levels"][0][0]["retainedDonor"])
        self.assertIn("normalTexture", data["sourceMaterials"][0])
        self.assertNotIn("normalTexture", data["decisions"][0]["effectiveInput"])

    def test_reflected_normal_must_be_owned_on_glass_and_lamps(self):
        self.f.link(928, 1488)
        for family in ("fa9cc069", "5a693bbe"):
            self.template["name_hash"] = family
            struct.pack_into("<I", self.f.v, 736, int(family, 16))
            with self.assertRaisesRegex(ValueError, NORMAL):
                self.record()

    def test_detects_invalid_channels_and_wrong_corner_joint(self):
        attrs = self.doc["meshes"][0]["primitives"][0]["attributes"]
        attrs["TEXCOORD_4"] = 0
        with self.assertRaisesRegex(ValueError, "UV channel"):
            self.record()
        del attrs["TEXCOORD_4"]
        self.doc["accessors"].append(dict(count=1))
        attrs["NORMAL"] = 1
        with self.assertRaisesRegex(ValueError, "vertex count"):
            self.record()
        del attrs["NORMAL"]
        assembly = SimpleNamespace(bindings={(0, 3): "wheel"}, diagnostics={
            "lf": dict(primitives=[dict(node=0, primitive=3, joint="wheel_lf")])})
        with self.assertRaisesRegex(ValueError, "Incorrect wheel joint"):
            self.record(assembly=assembly)

    def test_distinct_material_variant_cannot_be_substituted_on_later_lod(self):
        self.appearance["materials"].append(dict(name="second"))
        self.appearance["automotive"].append(dict(shader="412da645"))
        self.compiler.templates.append(self.template)
        self.f.link(656, 736)
        self.f.v[152] = 3
        report = self.record()
        self.writer.section_sources[512] = (0, 3, 0, 1, 1, 3, 1)
        self.f.v[336] = 2
        with self.assertRaisesRegex(ValueError, "across LODs"):
            report.record("Medium", self.writer, self.ref, self.compiler)
