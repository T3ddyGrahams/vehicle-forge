"""Only measured, independently bound decals may opt into the stock cutout pass."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from automotive import plan
from glb_geometry import GeometryDocument, read_geometry_source
from light_assignments import fingerprint
from material_edits import apply
from material_sources import store_materials
from native_materials import MaterialCompiler, _decal_template
from source_livery import decal_masks


def fixture(alpha=(0, 0, 192, 230)):
    pixels = Image.new("RGBA", (4, 4))
    pixels.putdata([(255, 255, 255, value) for value in alpha] * 4)
    output = BytesIO()
    pixels.save(output, "PNG")
    data = output.getvalue()
    material = dict(name="A", pbrMetallicRoughness=dict(
        baseColorTexture=dict(index=0, texCoord=1), metallicFactor=0, roughnessFactor=.5),
        extras=dict(sourceShader="vehicle_badges", samplers=dict(diffusesampler="map"),
                    samplerBindings=dict(diffusesampler=dict(status="bound", texture="map"))))
    solid = deepcopy(material)
    solid["name"] = "badge decal"
    solid["extras"]["sourceShader"] = "vehicle_mesh"
    doc = GeometryDocument(asset=dict(version="2.0", generator="Vehicle Forge"),
        extras=dict(sourceModel="fixture"), images=[dict(bufferView=0, mimeType="image/png")],
        buffers=[dict(byteLength=len(data))], bufferViews=[dict(buffer=0, byteLength=len(data))],
        textures=[dict(source=0)], materials=[material, solid], meshes=[])
    return doc, data


class DecalCoverage(unittest.TestCase):
    def test_load_keeps_identity_and_mask_is_independent_of_print_selection(self):
        doc, data = fixture()
        raw = json.dumps(doc).encode()
        raw += b" " * (-len(raw) % 4)
        blob = data + bytes(-len(data) % 4)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"sample.glb"
            path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 28+len(raw)+len(blob), len(raw), b"JSON")
                             + raw + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
            source, buffer = read_geometry_source(path)
        self.assertEqual(source, doc)
        self.assertEqual(source._decal_masks, {0})
        identity = fingerprint(source, buffer)
        self.assertEqual(identity, fingerprint(doc, data))
        for cfg in ({}, {"livery": 0}):
            for preview in (True, False):
                effective = apply(source, cfg, preview=preview)
                self.assertEqual(effective["materials"][0], dict(doc["materials"][0], alphaMode="MASK"))
                self.assertIs(effective["materials"][1], source["materials"][1])
                row = plan(effective)[0]
                self.assertEqual(row["textures"]["baseColorTexture"], 1)
                self.assertEqual(row["shader"], "412da645")
                self.assertNotIn("paintFinish", row)
        self.assertEqual(identity, fingerprint(source, buffer))

    def test_only_a_bound_decal_with_holes_and_visible_ink_qualifies(self):
        for alpha in ((0, 0, 0, 0), (0, 1, 64, 127), (251, 255, 255, 255), (88, 88, 88, 88)):
            self.assertFalse(decal_masks(*fixture(alpha)))
        for kind in ("vehicle_badges", "vehicle_decal", "vehicle_decal2"):
            doc, data = fixture()
            doc["materials"][0]["extras"]["sourceShader"] = kind
            self.assertEqual(decal_masks(doc, data), {0})
        for case in ("foreign", "unbound", "light", "blend", "opaque", "paint", "print"):
            doc, data = fixture()
            m = doc["materials"][0]
            if case == "foreign":
                doc["asset"]["generator"] = "other"
            elif case == "unbound":
                m["extras"]["samplerBindings"]["diffusesampler"]["status"] = "missing"
            elif case == "light":
                m["emissiveFactor"] = [1., 1., 1.]
            elif case == "paint":
                m["extras"]["sourceShader"] = "vehicle_paint1"
            elif case == "print":
                m["extras"]["liveries"] = [dict(index=0, texCoord=1, name="layer")]
            else:
                m["alphaMode"] = case.upper()
            self.assertFalse(decal_masks(doc, data), case)

    def test_explicit_choices_and_replacements_win_and_undo_restores_mask(self):
        doc, data = fixture()
        doc._decal_masks = decal_masks(doc, data)
        doc["meshes"] = [dict(primitives=[dict(material=0)])]
        copy = dict(source=0, name="copy", primitives=[[0, 0]])
        for cfg in (dict(material_overrides={"A": "gloss"}),
                    dict(material_edits={"0": {"alphaMode": "OPAQUE"}}),
                    dict(material_edits={"0": {"textures": {"baseColorTexture": None}}}),
                    dict(material_edits={"0": {"emissiveFactor": [1., 1., 1.]}})):
            cfg["material_copies"] = [copy]
            m, _, duplicate = apply(doc, cfg)["materials"]
            self.assertEqual(m.get("alphaMode", "OPAQUE"), "OPAQUE")
            self.assertEqual(duplicate["alphaMode"], "MASK")
        cfg = dict(material_copies=[copy], material_edits={"2": {"alphaMode": "BLEND"}})
        self.assertEqual(plan(apply(doc, cfg))[2]["role"], "glass")
        self.assertEqual(apply(doc, {})["materials"][0]["alphaMode"], "MASK")
        self.assertNotIn("alphaMode", doc["materials"][0])

    def test_preview_cutoff_does_not_remove_automatic_native_coverage(self):
        doc, data = fixture()
        doc._decal_masks = decal_masks(doc, data)
        for edit in (dict(alphaCutoff=.35), dict(alphaMode="MASK", alphaCutoff=.35)):
            cfg = dict(material_edits={"0": edit})
            preview = apply(doc, cfg, preview=True)["materials"][0]
            compiled = apply(doc, cfg)["materials"][0]
            self.assertEqual(preview.get("alphaMode"), "MASK")
            self.assertEqual(preview.get("alphaCutoff"), .35)
            self.assertEqual(compiled.get("alphaMode"), "MASK")
            self.assertNotIn("alphaCutoff", compiled)

    def test_group_cutouts_preserves_complete_records_and_fixed_slots(self):
        from types import SimpleNamespace
        from native_materials import group_cutouts
        # The table starts after two retained slots. Generated light
        # variants follow the imported materials and have no source slot.
        base, table = 2, 64
        memory = bytearray(1024)
        fragment = SimpleNamespace(v=memory, group=0,
            ptr=lambda offset: struct.unpack_from("<Q", memory, offset)[0])
        struct.pack_into("<Q", memory, 16, table)
        materials = []
        for slot, (family, bucket, mode) in enumerate((
                (0x412da645, 3, "MASK"), (0xfa9cc069, 1, "BLEND"),
                (0x412da645, 0, "OPAQUE"), (0x476ac73a, 0, "OPAQUE"),
                (0x412da645, 3, "OPAQUE"), (0x5a693bbe, 0, "OPAQUE"),
                (0x476ac73a, 0, "OPAQUE")), base):
            start = 192 + slot * 64
            struct.pack_into("<Q", memory, table + 8*slot, start)
            struct.pack_into("<I", memory, start, family)
            memory[start+57], memory[start+60] = bucket, 1 << bucket
            materials.append(dict(alphaMode=mode))
        materials[-1]["emissiveFactor"] = [1., 1., 1.]
        source = [(i, slot, (i, i+1), 100+i) for i, slot in enumerate(
            [2, 3, 4, 2, 5, 6, 7, 8, 9, 0])]
        ordered = list(source)
        group_cutouts(ordered, fragment, base, materials)
        self.assertEqual(ordered, [source[i] for i in (2, 1, 4, 0, 3, 5, 6, 7, 8, 9)])
        group_cutouts(ordered, fragment, base, materials)
        self.assertEqual([x[0] for x in ordered], [2, 1, 4, 0, 3, 5, 6, 7, 8, 9])
        original = list(source)
        materials[0]["alphaMode"] = "OPAQUE"
        group_cutouts(original, fragment, base, materials)
        self.assertEqual(original, source)

    def test_matching_local_template_is_selected_independently_of_order(self):
        from types import SimpleNamespace
        fragment = SimpleNamespace(v=bytearray(192))
        opaque, invalid, decal = (dict(name_hash="412da645", record_off=start)
                                   for start in (0, 64, 128))
        for item, bucket, mask in ((opaque, 0, 1), (invalid, 3, 1), (decal, 3, 8)):
            fragment.v[item["record_off"]+57] = bucket
            fragment.v[item["record_off"]+60] = mask
        for group in ([opaque, invalid, decal], [decal, invalid, opaque]):
            with patch("native_materials.select_template", return_value=decal) as select:
                self.assertIs(_decal_template(fragment, group, opaque), decal)
                select.assert_called_once_with([decal], "412da645", fragment)
        with patch("native_materials._local_template", return_value=(None, {})):
            self.assertIsNone(_decal_template(fragment, [invalid, opaque], opaque))

    @unittest.skipUnless(os.getenv("FORGE_TEST_PHOENIX_DIR") and os.getenv("FORGE_TEST_ENCODER"),
                         "requires prepared stock references and texture encoder")
    def test_shared_decal_and_solid_atlas_users_survive_fragment_round_trip(self):
        import reference_data
        from donor_probe import MemoryFile
        from native_finishes import sampler_objects
        from reference_fragment import ReferenceFragment
        from tools import setup_sources

        root = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        encoder = Path(os.environ["FORGE_TEST_ENCODER"]).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder), setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))

        def reference(name="phoenix.zft"):
            return root/name, reference_data.extract(root/name)

        doc, data = fixture()
        doc._decal_masks = decal_masks(doc, data)
        with patch.object(reference_data, "reference", reference), tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            appearance = store_materials(None, out, geometry=(apply(doc, {}), data))
            for suffix in ("_hi", "_mid", ""):
                path, ref = reference("phoenix"+suffix+".zft")
                f = ReferenceFragment(path)
                compiler = MaterialCompiler(f, ref["drawable"], out, encoder)
                first = compiler.compile(appearance, out, tier=suffix)
                serial = MemoryFile(f.finish())
                encoded = ReferenceFragment(serial)
                decal, solid = reference_data.extract(serial)["drawable"]["shaders"][first:]
                self.assertEqual(decal["name_hash"], "412da645")
                at = decal["record_off"]
                self.assertEqual((encoded.v[at+57], encoded.v[at+60]), (3, 8))
                self.assertEqual(solid["name_hash"], "412da645" if suffix else "476ac73a")
                if not suffix:
                    self.assertIn("sharedTemplate", compiler.templates[0])
                    self.assertNotIn("sharedTemplate", compiler.templates[1])
                inputs = sampler_objects(encoded, decal)
                self.assertEqual(inputs["c8e8c282"], sampler_objects(encoded, solid)["c8e8c282"])
                owned = {obj for _, obj in compiler.textures.values()}
                self.assertTrue({inputs[k] for k in ("c8e8c282", "1e77bf4c", "c6f46e79")} <= owned)
                self.assertNotIn("8e0d63ee", inputs)
