from pathlib import Path
import hashlib
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
import struct

from engine_sound.settings import request, MODE, SYNTH
from vehicle_runtime import runtime_capability as cap, session_audio as sound


class RecipeOwnership(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        cfg = {"engine": {"layout": "v", "cylinders": 8, "displacement_l": 5.0, "redline_rpm": 7200}, MODE: SYNTH}
        recipe = request("first", cfg)
        self.rows = [dict(modelId="first", modelHash=recipe["modelHash"], donor="donor",
                          engineSound=recipe, nativeAudio="donor"),
                     dict(modelId="second", nativeAudio="donor")]
        self.archive = self.root/"packs.rpf"
        self.trust = self.enterContext(patch.object(cap, "trusted_export", return_value=True))
        self.output = self.enterContext(patch("engine_sound.settings.output_supported", return_value=True))
        self.enterContext(patch("engine_audio.catalogue", return_value={"donor": 1}))
        self.enterContext(patch("vehicle_runtime.reference_host.game_inputs", return_value={"archive": self.archive}))

    def test_device_or_runtime_unavailable_preserves_all_native_voices(self):
        self.trust.return_value = False
        expected = ({"first": "donor", "second": "donor"}, None)
        self.assertEqual(sound.selection(self.root, self.rows, self.archive, layered=True), expected)
        self.output.assert_not_called()
        self.trust.return_value = True
        self.output.return_value = False
        self.assertEqual(sound.selection(self.root, self.rows, self.archive, layered=True), expected)
        self.output.assert_called_once()

    def test_trust_marker_and_device_irrelevant_for_donor_only(self):
        self.assertEqual(sound.selection(self.root, self.rows[1:], self.archive, layered=True),
                         ({"second": "donor"}, None))
        self.output.assert_not_called()
        self.trust.assert_not_called()

    def test_verify_uses_installed_parameters_not_receipt(self):
        from vehicle_runtime.stock_player import LAYERED_SCOPE
        voices, blob = sound.selection(self.root, self.rows, self.archive, layered=True)
        self.assertEqual(voices["first"], {"voice": "donor", "synthesis": 1})
        self.assertEqual(voices["second"], "donor")
        path = self.root/"engines.bin"
        path.write_bytes(blob)
        digest = hashlib.sha256(blob).hexdigest()
        index = dict(stagedFiles={path.name: digest}, layeredVfs=True, nativeAudio=voices)
        def verify():
            return sound.verify(self.root, self.rows, self.root, index, {"transport": LAYERED_SCOPE})
        self.assertEqual(verify(), digest)
        path.write_bytes(blob[::-1])
        index["stagedFiles"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "recipe changed"):
            verify()
        self.output.return_value = False
        with self.assertRaisesRegex(ValueError, "Engine audio changed"):
            verify()

    def test_no_extra_engine_file_or_malformed_selection(self):
        for choices in ({"first":"donor"}, {"first":{"voice":"donor","synthesis": True}},
                        {"first":{"voice":"donor","synthesis":1,"extra":2}}):
            with self.assertRaises(ValueError):
                sound.recipes(dict(stagedFiles={"engines.bin": "x"}, layeredVfs=True, nativeAudio=choices))


class PinnedExport(unittest.TestCase):
    def test_only_real_function_export_in_code_section(self):
        binary = bytearray(1536)
        binary[:2] = b"MZ"
        struct.pack_into("<I", binary, 60, 64)
        binary[64:70] = b"PE\0\0\x64\x86"
        struct.pack_into("<H", binary, 70, 1)
        struct.pack_into("<H", binary, 84, 240)
        struct.pack_into("<H", binary, 88, 0x20b)
        struct.pack_into("<III", binary, 88+108, 16, 0x1000, 0x80)
        struct.pack_into("<III", binary, 328+12, 0x1000, 1024, 512)
        struct.pack_into("<I", binary, 328+36, 0x20000000)
        struct.pack_into("<IIIII", binary, 512+20, 1, 1, 0x1028, 0x102c, 0x1030)
        struct.pack_into("<IIH", binary, 552, 0x1100, 0x1032, 0)
        binary[562:569] = b"Marker\0"
        self.assertTrue(cap.exported_function(binary, "Marker"))
        self.assertFalse(cap.exported_function(binary, "Mark"))
        for image in (binary[:210], binary[:560], b"Marker", b""):
            self.assertFalse(cap.exported_function(image, "Marker"))
        for addr in [0x1001, 0, 0xffffffff]:
            struct.pack_into("<I", binary, 552, addr)
            self.assertFalse(cap.exported_function(binary, "Marker"))
