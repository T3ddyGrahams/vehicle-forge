from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zlib

from vehicle_runtime import catalogue


class SessionCatalogue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root/"Original"/"packs.rpf"
        self.source.parent.mkdir()
        self.target = root/"Änderung in Kopie"
        self.target.mkdir()
        self.result = self.target/catalogue.NAME
        prefix, suffix = b"9FPR"+bytes(83), b"other records"
        self.altered = b"compiled"*100
        self.body = catalogue._sha(self.altered)
        self.packed = zlib.compress(self.altered)
        nested = prefix + bytes(len(self.packed)) + suffix
        self.original = b"header" + nested + b"following archive"
        self.source.write_bytes(self.original)
        self.enterContext(patch.multiple(catalogue, START=6, SIZE=len(nested), OFFSET=len(prefix),
                                        PLAIN=len(self.altered), STORED=len(self.packed),
                                        PREFIX=catalogue._sha(prefix), SUFFIX=catalogue._sha(suffix),
                                        ORIGINAL=catalogue._sha(nested)))

    def create(self):
        return catalogue.create(self.source, self.target, self.packed, self.body)

    def test_direct_and_compressed_streams_are_identical(self):
        target = self.target / catalogue.STREAM_NAME
        self.assertIsNone(catalogue.direct(self.source, None, self.altered, self.body))
        self.assertEqual(list(self.target.iterdir()), [])
        with patch.object(catalogue, "_check_stream", side_effect=AssertionError):
            direct = catalogue.direct(self.source, self.target, self.altered, self.body)
        other = self.target / "older"
        other.mkdir()
        compressed = catalogue.create(self.source, other, self.packed, self.body, streamed=True)
        self.assertEqual(direct, compressed)
        self.assertEqual(target.read_bytes(), (other / catalogue.STREAM_NAME).read_bytes())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_direct_measuring_and_staging_verify_source_size_and_body(self):
        for target in (None, self.target):
            for data, digest in ((self.altered, "0"*64), (self.altered[:-1], catalogue._sha(self.altered[:-1]))):
                with self.assertRaises(ValueError):
                    catalogue.direct(self.source, target, data, digest)
        with self.assertRaisesRegex(ValueError, "outside the original game"):
            catalogue.direct(self.source, self.source.parent, self.altered, self.body)
        self.source.write_bytes(self.original[:46]+b"!"+self.original[47:])
        for target in (None, self.target):
            with self.assertRaisesRegex(ValueError, "original vehicle catalogue"):
                catalogue.direct(self.source, target, self.altered, self.body)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_only_one_changed_entry_and_readback(self):
        certificate = self.create()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.result.read_bytes(), b"9FPR"+bytes(83)+self.packed+b"other records")
        self.assertEqual(catalogue.verify(self.result, self.body), certificate)
        with self.assertRaises(ValueError):
            self.create()
        for pos in (0, 93, -1):
            data = bytearray(b"9FPR"+bytes(83)+self.packed+b"other records")
            data[pos] ^= 0x10
            self.result.write_bytes(data)
            with self.assertRaises(ValueError):
                catalogue.verify(self.result, self.body)

    def test_stream_catalogue_has_exact_header_body_digest_and_single_name(self):
        import struct
        target = self.target / catalogue.STREAM_NAME
        expected = struct.pack("<4s4BII", b"RSC8", 3, 31, 0, 0, len(self.altered), 3) + self.altered
        with patch.object(catalogue, "require_space") as space:
            result = catalogue.create(self.source, self.target, self.packed, self.body, streamed=True)
        space.assert_called_once_with(self.target, len(expected), "vehicle catalogue")
        self.assertEqual(list(self.target.iterdir()), [target])
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(result, catalogue._sha(expected))
        self.assertEqual(self.source.read_bytes(), self.original)
        with self.assertRaises(ValueError):
            catalogue.create(self.source, self.target, self.packed, self.body, streamed=True)
        for offset in (0, 4, 5, 6, 8, 12, 16, -1):
            with self.subTest(offset=offset):
                tampered = bytearray(expected)
                tampered[offset] ^= 1
                target.write_bytes(tampered)
                with self.assertRaises(ValueError):
                    catalogue.verify(target, self.body)

    def test_stream_catalogue_still_requires_verified_source_and_block(self):
        def create(folder, packed, body):
            return catalogue.create(self.source, folder, packed, body, streamed=True)
        with self.assertRaises(ValueError):
            create(self.source.parent, self.packed, self.body)
        self.assertFalse((self.source.parent / catalogue.STREAM_NAME).exists())
        for data, body in ((self.packed, "0" * 64), (self.packed[:-1], self.body),
                           (bytes(len(self.packed)), self.body)):
            with self.assertRaises(ValueError):
                create(self.target, data, body)
        self.source.write_bytes(self.original[:46] + b"!" + self.original[47:])
        with self.assertRaisesRegex(ValueError, "original vehicle catalogue"):
            create(self.target, self.packed, self.body)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_no_write_to_game_no_unverified_source_no_oversized_stream(self):
        with self.assertRaises(ValueError):
            catalogue.create(self.source, self.source.parent, self.packed, self.body)
        self.assertFalse((self.source.parent/catalogue.NAME).exists())
        with patch.object(catalogue, "PLAIN", 8), self.assertRaises(ValueError):
            self.create()
        self.source.write_bytes(self.original[:46] + b"!" + self.original[47:])
        with self.assertRaises(ValueError):
            self.create()
        self.assertFalse(self.result.exists())
