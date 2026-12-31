"""Independent limits of the verified native startup catalogue."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from startup_colours import compact
from startup_component import StartupCapacityError
from vehicle_runtime import startup


def linked(slot, offset=0, n=2):
    row = bytearray(240)
    struct.pack_into("<IIQ", row, 128, n, n, (offset << 20) | slot)
    return row


class PresetColours(unittest.TestCase):
    def setUp(self):
        self.data = {15: b"AABBCCDDAABBCCDD", 16: b"AABBCCDDEEFFGGHHEEFFGGHH",
                     56: linked(15) + linked(15, 8) + linked(16),
                     57: linked(16, 8) + linked(16, 16) + bytearray(240)}
        self.table = [(0, 0, 0)] * 57
        for slot, buf in self.data.items():
            self.table[slot - 1] = (0x15 if slot < 56 else 0xfc1c7000, len(buf), 0)

    def test_exact_arrays_only_and_distinct_original_pools(self):
        extra = {57: linked(15, 8) + linked(16, 16)}
        original = {k: bytes(b) for k, b in self.data.items()}
        result = compact(self.table, self.data.__getitem__, extra)
        self.assertEqual(self.data, original)
        self.assertEqual(result[15], b"AABBCCDD")
        self.assertEqual(result[16], b"AABBCCDDEEFFGGHH")
        self.assertEqual(result[56], linked(15) * 2 + linked(16))
        self.assertEqual(result[57], linked(16, 8) * 2 + bytearray(240))
        self.assertEqual(extra[57], linked(15) + linked(16, 8))

    def test_invalid_or_partial_vector_does_not_mutate_additions(self):
        for other in (linked(15, 4), linked(15, 0, 1), linked(12), linked(16, 24), linked(16, 1)):
            incoming = linked(15, 8) + other
            with self.subTest(other=other[128:144]), self.assertRaises(ValueError):
                compact(self.table, self.data.__getitem__, {56: incoming})
            self.assertEqual(incoming, linked(15, 8) + other)

    def test_overlap_or_incomplete_coverage_blocked(self):
        for rows in (linked(15) * 2, linked(15), linked(15, 8), linked(15) + b"bad"):
            self.data[56] = rows
            with self.assertRaises(ValueError):
                compact(self.table, self.data.__getitem__, {})


class FixedBlock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.body = bytes(range(121)) * 20
        self.key = hashlib.sha256(self.body).hexdigest()

    def encode(self):
        return startup.compressed_body(self.cache, self.key, self.body)

    def test_too_large_uses_best_measurement_and_publishes_nothing(self):
        with patch.object(startup, "STORED", 71), patch(
            "zopfli.zlib.compress", side_effect=[bytes(i) for i in (84, 76, 80, 83)]
        ), self.assertRaisesRegex(StartupCapacityError, "5 more bytes"):
            self.encode()
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_non_paddable_first_attempt_retries_and_reads_back(self):
        good = zlib.compress(self.body, 9)
        with patch.object(startup, "STORED", len(good) + 6), patch(
            "zopfli.zlib.compress", side_effect=[bytes(len(good) + 3), good]
        ) as encode:
            packed = self.encode()
            self.assertEqual(zlib.decompress(packed), self.body)
            self.assertEqual(self.encode(), packed)
            self.assertEqual(encode.call_count, 2)
