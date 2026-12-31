"""Preserve semantically identical arrays under catalogue compression pressure."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import startup_vectors as vectors
from startup_component import StartupCapacityError
from vehicle_runtime import startup


def sample(*, alias=False):
    data = bytearray(512)
    origin = 0x50000000
    struct.pack_into("<Q", data, 40, origin+80)
    struct.pack_into("<Q", data, 56, origin+208)
    struct.pack_into("<H", data, 72, 1)
    struct.pack_into("<H", data, 76, 3)
    struct.pack_into("<I", data, 80, 321)
    struct.pack_into("<QIHH", data, 96, origin+128, 32, 0, 4)
    for i, field in enumerate([(256, 0, 0x4a, 0), (111, 0, 0x5c, 0),
                                (256, 0, 0x4a, 0), (112, 16, (2<<16)|0x52, 0)]):
        struct.pack_into("<IIII", data, 128+i*16, *field)
    struct.pack_into("<IIQ", data, 208, 0x4a, 16, origin+256)
    struct.pack_into("<IIQ", data, 224, 321, 64 if alias else 32, origin+288)
    struct.pack_into("<IIQ", data, 240, 0x5c, 16, origin+368)
    data[256:272] = b"yyyyaaaabbbbcccc"
    struct.pack_into("<IIQ", data, 288, 2, 2, (4<<20)|1)
    struct.pack_into("<QHH", data, 304, (12<<20)|1, 1, 1)
    struct.pack_into("<IIQ", data, 368, 1, 1, 1)
    if alias:
        data[320:352] = data[288:320]
    return bytes(data)


class TypedVectors(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(vectors, "_MAX_POOL", 16))
        self.stock = sample()
        self.body = sample(alias=True)

    def test_pins_model_rows_and_all_direct_inherited_aliases(self):
        with patch.object(vectors, "MODEL", 321):
            self.assertEqual(vectors.grouped(self.stock, self.body), self.body)
            moved = vectors.grouped(self.stock, self.body, preserve_models=False)
            self.assertEqual(moved[256:272], b"aaaabbbbccccyyyy")

    def test_fills_gaps_with_whole_arrays_without_moving_models(self):
        table = [(vectors.MODEL, 0, 0), (0x4a, 0, 0)]
        ranges = [(1, 0, 4, 8), (2, 0, 0, 4), (2, 4, 12, 4),
                  (2, 8, 16, 8), (2, 12, 24, 4)]
        plan = vectors._place_between_models(ranges, table, 28)
        self.assertEqual(plan, {(4, 8): 4, (16, 8): 12, (0, 4): 0, (12, 4): 20, (24, 4): 24})
        self.assertEqual(plan, vectors._place_between_models(list(reversed(ranges)), table, 28))

    def test_pressure_can_skip_the_slow_trial_without_skipping_readback(self):
        source = bytes(range(256))*2
        stock = bytes(len(source))
        candidate = b"q" * len(source)
        checksum = hashlib.sha256(source).hexdigest()
        digest = hashlib.sha256(candidate).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(startup, "STORED", 256), \
                patch.object(vectors, "grouped", return_value=candidate), \
                patch("zopfli.zlib.compress", side_effect=AssertionError("unexpected slow path")):
            folder = Path(work)
            data, key, stream = startup._fit_catalogue(folder, stock, source, checksum)
            self.assertEqual((data, key), (candidate, digest))
            self.assertTrue(startup.valid_stream(stream, candidate))
            self.assertFalse(startup.valid_stream(stream, source))
            self.assertEqual(stream, (folder/(digest+".deflate")).read_bytes())
            self.assertEqual(startup._fit_catalogue(folder, stock, source, checksum)[2], stream)

    def test_pressure_hint_is_not_a_capacity_decision(self):
        source = bytes(range(256))*2
        stock = bytes(len(source))
        checksum = hashlib.sha256(source).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(startup, "STORED", 256), \
                patch.object(vectors, "grouped", return_value=source[::-1]), \
                patch.object(startup, "compressed_body", side_effect=[StartupCapacityError(), b"old"]) as encode:
            a = startup._fit_catalogue(Path(work), stock, source, checksum)
            self.assertTrue(encode.call_args_list[0].kwargs["quick"])
            self.assertEqual(a, (source, checksum, b"old"))

    def test_full_verified_permutation_remains_available_when_stable_does_not_fit(self):
        key = hashlib.sha256(self.body).hexdigest()
        final = vectors.grouped(self.stock, self.body, preserve_models=False)
        with tempfile.TemporaryDirectory() as work, patch.object(vectors, "MODEL", 321), \
                patch.object(startup, "compressed_body", side_effect=[
                    StartupCapacityError(), StartupCapacityError(), b"last"
                ]) as encode:
            result = startup._fit_catalogue(Path(work), self.stock, self.body, key)
            self.assertEqual(result, (final, hashlib.sha256(final).hexdigest(), b"last"))
            self.assertEqual(encode.call_count, 3)

    def test_both_schema_encodings_and_inherited_aliases(self):
        folded = vectors.grouped(self.stock, self.body)
        self.assertEqual(len(folded), len(self.body))
        self.assertEqual(folded[256:272], b"aaaabbbbccccyyyy")
        self.assertEqual(self.body, sample(alias=True))
        self.assertEqual(self.stock, sample())
        for pos, start in ((296, 0), (304, 8), (328, 0), (336, 8), (376, 12)):
            self.assertEqual(struct.unpack_from("<Q", folded, pos)[0], (start<<20)|1)
        self.assertEqual(folded[:256], self.body[:256])
        self.assertEqual(folded[384:], self.body[384:])

    def test_disjoint_complete_coverage_required(self):
        for value in (1, (4<<20)|1, (14<<20)|1):
            partial = bytearray(self.stock)
            struct.pack_into("<Q", partial, 304, value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                vectors.grouped(partial, self.body)

    def test_cannot_relocate_an_unknown_slice_or_an_altered_pool(self):
        for pos, value in ((328, (8<<20)|1), (256, 0), (100, 8), (288, 3)):
            partial = bytearray(self.body)
            struct.pack_into("<Q", partial, pos, value)
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                vectors.grouped(self.stock, partial)

    def test_fitting_original_never_switches_layout(self):
        key = hashlib.sha256(self.body).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(
            startup, "compressed_body", return_value=b"old"
        ) as encode:
            self.assertEqual(startup._fit_catalogue(Path(work), self.stock, self.body, key),
                             (self.body, key, b"old"))
            encode.assert_called_once()

    def test_reuse_verified_alternate_and_reject_wrong_cached_payload(self):
        key = hashlib.sha256(self.body).hexdigest()
        other = vectors.grouped(self.stock, self.body)
        digest = hashlib.sha256(other).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(startup, "STORED", 256):
            folder = Path(work)
            def compressed(source, **options):
                return b"x"*257 if source == self.body else zlib.compress(source)
            with patch("zopfli.zlib.compress", side_effect=compressed) as encode:
                a = startup._fit_catalogue(folder, self.stock, self.body, key)
                self.assertEqual(a[:2], (other, digest))
                self.assertEqual(zlib.decompress(a[2]), other)
                self.assertEqual(startup._fit_catalogue(folder, self.stock, self.body, key), a)
                self.assertEqual(encode.call_count, 2)
                (folder/(digest+".deflate")).write_bytes(startup.pad_deflate(zlib.compress(self.body), 256))
                self.assertEqual(startup._fit_catalogue(folder, self.stock, self.body, key), a)
                self.assertEqual(encode.call_count, 3)

    def test_fallback_is_still_tried_if_grouping_cannot_fit(self):
        key = hashlib.sha256(self.body).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(
            startup, "compressed_body", side_effect=[StartupCapacityError(), StartupCapacityError(), b"old"]
        ) as encode:
            a = startup._fit_catalogue(Path(work), self.stock, self.body, key)
            self.assertEqual(a, (self.body, key, b"old"))
            self.assertEqual(encode.call_count, 3)
