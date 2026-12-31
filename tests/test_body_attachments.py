import os
import struct
import unittest
from pathlib import Path

from body_attachments import PresetLinks, catalogue, identify, keys, replaced_body, without_drawables, retain
from late_vehicle_package import address, directory, hash32
from startup_family import BODY_GROUP, PLATE_GROUP, component_choices, native_plate_parts
from wheel_parts import COMPLETE, WHEEL_GROUPS, verified_parts, wheel_choices


class BodyParts(unittest.TestCase):
    def test_only_separate_drawables_are_optional(self):
        bonnet = hash32("bonnet")
        wheel = next(iter(WHEEL_GROUPS))
        visuals = [(1, 0, 1, 88), (2, BODY_GROUP, 2, 45), (3, bonnet, 3, 137),
                   (4, bonnet, 2, 0), (5, bonnet, 4, 99), (6, wheel, 2, 99)]
        items = [(7, bonnet, [2,3]), (8, bonnet, [1,2]), (9, bonnet, []),
                 (10, bonnet, [2,99]), (11, BODY_GROUP, [2]), (12, wheel, [3]),
                 (13, COMPLETE, [3]), (14, PLATE_GROUP, [3])]
        index = identify(visuals, items, [PLATE_GROUP])
        self.assertEqual(index.parts, {7})
        self.assertEqual(index.visuals, {2,3})
        self.assertRaises(ValueError, identify, visuals + visuals[:1], items)
        self.assertRaises(ValueError, identify, visuals, items + items[-1:])

    def test_repeated_alternatives_only_in_inventory(self):
        parts = [2,3,7,8,7,8,4,4]
        self.assertEqual(retain(parts, {7,8}, 3, repeated=True), [2,3,4,4])
        self.assertRaises(ValueError, retain, parts, {7,8}, 3)
        self.assertRaises(ValueError, retain, parts, {7,8}, 4, repeated=True)
        self.assertRaises(ValueError, retain, parts, {5}, 3, repeated=True)
        self.assertRaises(ValueError, retain, parts, {3}, 3)

    def test_weights_keep_unrelated_choices_and_probabilities(self):
        data = bytearray(struct.pack("<IfIfIfIf", 1, 1., 7, 2., 8, 3., 7, 94.))
        without_drawables(data, 3, {7}, 12)
        self.assertEqual(struct.unpack("<IfIfIfIf", data), (1, 1., 12, 2., 8, 3., 7, 94.))
        self.assertRaises(ValueError, without_drawables, data, 5, set(), 0)
        self.assertRaises(ValueError, keys, b"", [], struct.pack("<IIQ", 2, 3, 123), 0)


    def test_follow_nested_trim_edges_without_changing_shared_sets(self):
        # Both a direct link and an indirect choice reach other local
        # presets. Two copies of the family must never select each other.
        choices = struct.pack("<4I", 61, 93, 52, 61)
        shared = struct.pack("<2I", 7, 9)
        arrays = struct.pack("<IIQIIQ", 4, 4, 1, 2, 2, 16 << 20 | 1)
        stock = choices + shared + arrays
        table = [(0x4a, 24, 0x50000000),(0x5c,32,0x50000018)] + [(0,0,0)]*69
        pools = {54:bytearray(),71:bytearray()}
        def add(pool, data):
            ptr = len(pools[pool]) << 20 | pool
            pools[pool].extend(data)
            return ptr

        def packed():
            out = bytearray(stock)
            for pool, kind in ((54,0x4a), (71,0x5c)):
                table[pool-1] = kind,len(pools[pool]),0x50000000+len(out)
                out.extend(pools[pool])
            return out

        packed()
        first = PresetLinks(stock, table, {61:71,52:72}, add)
        second = PresetLinks(stock, table, {61:81,52:82}, add)
        rows = []
        for links in (first, second):
            group = bytearray(128)
            struct.pack_into("<IIQ", group, 40, 2, 2, 2)
            struct.pack_into("<IIQ", group, 104, 0, 0, 0)
            direct = bytearray(240)
            struct.pack_into("<IIQ", direct, 32, 4, 4, 1)
            self.assertTrue(links.direct(direct))
            self.assertTrue(links.nested(group, 2))
            self.assertEqual(group[64:],bytes(64))
            rows.append((links, direct, group))
        merged = packed()
        for i,(links, direct, group) in enumerate(rows):
            links.verify(merged, table)
            expected = (71+10*i, 93, 72+10*i, 71+10*i)
            self.assertEqual(keys(merged, table, direct, 32), expected)
            ptr = struct.unpack_from("<Q",group,48)[0]
            kind, start = address(ptr,table,32)
            self.assertEqual(kind,0x5c)
            self.assertEqual(keys(merged,table,merged,start), expected)
            self.assertEqual(keys(merged,table,merged,start+16), (7,9))
        self.assertEqual(merged[:len(stock)],stock)
        self.assertEqual(len(pools[54]),32)
        merged[-1] ^= 1
        self.assertRaises(ValueError, second.verify, merged, table)
        self.assertRaises(ValueError, second.nested, group, 3)
        struct.pack_into("<IIQ", group, 40, 1, 2, 2)
        self.assertRaises(ValueError, second.nested, group, 2)
        struct.pack_into("<IIQ", group, 40, 1, 1, 1)
        self.assertRaises(ValueError, second.nested, group, 2)

    def test_ownership_not_inferred_from_runner_or_wheels(self):
        self.assertFalse(replaced_body({"donorWheelCatalog":1}))
        for key in ("meshletJointRevision", "deformationRevision", "nativeArticulation"):
            self.assertTrue(replaced_body({key:1}))

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"), "pinned original game data needed")
    def test_attachments_are_disjoint_from_brakes_wheels_and_number_plates(self):
        from title_data import read_catalogue
        archive = Path(os.environ["FORGE_TEST_PACKS"])
        stock = read_catalogue(archive)
        table = directory(stock)
        parts = catalogue(stock, PLATE_GROUP).parts
        groups = component_choices(stock, table)
        self.assertGreater(len(parts & groups[hash32("bonnet")]), 0)
        self.assertGreater(len(parts & groups[hash32("spoiler")]), 0)
        self.assertTrue(parts.isdisjoint(native_plate_parts(stock, table)))
        for wheels in wheel_choices(groups, verified_parts(archive, stock, table)).values():
            self.assertTrue(parts.isdisjoint(wheels))
