"""Native texture names are 32-byte records, independent of their neighbors."""
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reference_data import extract, reference, texture_name_hash
from reference_fragment import ReferenceFragment


class TextureReferenceTests(unittest.TestCase):
    def test_texture_key_is_not_the_next_object_or_padding(self):
        f = object.__new__(ReferenceFragment)
        f.v = bytearray(224)
        for obj, record, key in [(0, 160, 3), (80, 192, 7)]:
            struct.pack_into("<QQQQ", f.v, record, 6, key, 0, 0)
            f.link(record+16, record+5)
            f.link(obj+48, record+16)
        self.assertEqual(texture_name_hash(f, 0), 3)
        self.assertEqual(texture_name_hash(f, 80), 7)
        f.link(176, 197)
        with self.assertRaisesRegex(ValueError, "texture name record"):
            texture_name_hash(f, 0)

    def test_only_exact_previous_cache_is_accepted_and_current_bindings_returned(self):
        # Only pinned fragments use the migrated legacy record cache.
        # Generated donors are verified against their own workspace.
        from donor_profiles import PINS
        filename = next(iter(PINS))+".zft"
        current = dict(source_sha256="same", drawable=dict(textures=["primary", "last"]))
        previous = dict(source_sha256="same", drawable=dict(textures=["primary"]))
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder/filename).touch()
            index = folder/"resources.json"
            def write(data):
                index.write_text(json.dumps(dict(schema=1, build="1.0.2.1",
                                                source=work, records={filename: data})))
            with patch("reference_data.settings", return_value=index), patch(
                    "reference_data.extract", side_effect=[current, previous, current, previous, current]):
                write(previous)
                # Even a locally supplied record and a file with identical
                # bytes cannot turn an unknown key into a legacy reference.
                unknown = "unlisted-vehicle.zft"
                (folder/unknown).touch()
                doc = json.loads(index.read_text())
                doc["records"][unknown] = previous
                index.write_text(json.dumps(doc))
                with self.assertRaisesRegex(ValueError, "Missing local reference"):
                    reference(unknown)
                self.assertEqual(reference(filename)[1], current)
                write(dict(previous, drawable={}))
                with self.assertRaisesRegex(ValueError, "Reference data changed"):
                    reference(filename)
                write(dict(previous, source_sha256="different"))
                with self.assertRaisesRegex(ValueError, "Reference data changed"):
                    reference(filename)

    def test_all_populated_native_slots_are_accounted_for(self):
        root = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not root:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR for stock native texture records")
        for path in Path(root).glob("*.zft"):
            if path.stem.split("_")[0] not in {"phoenix", "deviant"}:
                continue
            f = ReferenceFragment(path)
            for shader in extract(path)["drawable"]["shaders"]:
                at = shader["record_off"]
                info = f.ptr(at+32)
                slots = f.ptr(at+16) if f.v[info+1] else None
                expected = []
                for i in range(f.v[info+4]):
                    _, desc = struct.unpack_from("<II", f.v, info+8+8*i)
                    if desc & 3 == 0 and struct.unpack_from("<Q", f.v, slots+8*(desc>>2))[0]:
                        expected.append(desc>>2)
                self.assertEqual([t["param"] for t in shader["textures"]], expected)
