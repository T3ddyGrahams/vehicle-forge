import os
from pathlib import Path
import struct
import unittest

from late_vehicle_package import directory, hash32
from startup_family import detach_roof_animation


class RoofLink(unittest.TestCase):
    def setUp(self):
        self.stock = b"".join(struct.pack("<4I", *row) for row in [
            (0x73611f13, 196, 74, 0), (0x71050bd3, 200, 74, 0),
            (0x100, 0, 98, 0x14b10183), (0x3ac6029f, 208, 0x1d0052, 0)])
        self.table = [(0x101, 16, 0x50000000)]
        self.source = bytearray([0xc3] * 1152)
        struct.pack_into("<II", self.source, 196, 8, 9)
        struct.pack_into("<QHH", self.source, 208, 1, 4, 4)

    def test_only_unsupported_controller_is_detached(self):
        result = self.source.copy()
        expected = self.source.copy()
        struct.pack_into("<II", expected, 196, hash32("null"), hash32("null"))
        expected[208:220] = bytes(12)
        for _ in range(2):
            detach_roof_animation(self.stock, self.table, result)
            self.assertEqual(result, expected)
        self.assertNotEqual(result, self.source)

    def test_incomplete_or_wrong_window_list_fails_closed(self):
        for stock, table in [(b"", self.table), (self.stock*2, self.table),
                             (self.stock, [(0x101, 8, 0x50000000)]),
                             (self.stock, [(0x102, 16, 0x50000000)])]:
            row = self.source.copy()
            self.assertRaises(ValueError, detach_roof_animation, stock, table, row)
            self.assertEqual(row, self.source)
        for field in (196, 200, 208, 216, 218):
            row = self.source.copy()
            struct.pack_into("<H", row, field, 0)
            self.assertRaises(ValueError, detach_roof_animation, self.stock, self.table, row)

    @unittest.skipUnless(os.getenv("FORGE_TEST_PACKS"), "needs the verified local catalogue")
    def test_all_stock_controllers_use_the_same_fixed_roof_encoding(self):
        import title_data
        stock = title_data.read_catalogue(Path(os.environ["FORGE_TEST_PACKS"]))
        table = directory(stock)
        definitions = title_data.definitions(stock)
        empty = {(d[196:204], d[208:220]) for _, d in definitions.values() if not any(d[216:218])}
        self.assertEqual(len(empty), 1)
        changed = 0
        for _, original in definitions.values():
            private = bytearray(original)
            detach_roof_animation(stock, table, private)
            self.assertIn((bytes(private[196:204]), bytes(private[208:220])), empty)
            self.assertEqual(private[:196]+private[204:208]+private[220:],
                             original[:196]+original[204:208]+original[220:])
            changed += private != original
        self.assertEqual((len(definitions), changed), (327, 10))
