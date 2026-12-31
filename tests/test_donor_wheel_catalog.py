"""Private native wheel catalog, independently from the body and imported geometry."""
import struct
import unittest

from component_catalog import identity
from startup_component import WHEEL_HEADER, WHEEL_DATA, hash32, verify_wheel_catalog, wheel_records


def mounts():
    # Deliberately shuffled with different dimensions at each end.
    return b"".join(struct.pack("<I6f", hash32("wheel_"+c), .3, .4, .2, .28, .04, r)
                    for c,r in (("rr", .14), ("lf", .19), ("rf", .19), ("lr", .14)))


def fixture(name):
    body = bytearray(768)
    pools = [(7, 16, 304), (1, 56, 240), (WHEEL_DATA, 112, 384),
             (0x13, 8, 496), (WHEEL_HEADER, 56, 512), (0x35113883, 176, 576)]
    struct.pack_into("<I", body, 32, 2)
    struct.pack_into("<Q", body, 56, 0x50000060)
    struct.pack_into("<H", body, 76, len(pools))
    for i,(tag,n,off) in enumerate(pools):
        struct.pack_into("<IIQ", body, 96+i*16, tag, n, 0x50000000+off)
    struct.pack_into("<IIQ", body, 280, 2, 2, 1)
    struct.pack_into("<QQ", body, 304, 5, 6)
    body[384:496] = mounts()
    struct.pack_into("<QIIQIIQ", body, 520, identity(name), 4, 4, 3, 4, 4, 4)
    struct.pack_into("<Q", body, 584, identity(name))
    return body


class DonorWheelCatalog(unittest.TestCase):
    def test_native_data_preserves_every_mount_and_dimension(self):
        records = mounts()
        self.assertEqual(wheel_records(records), records)
        body = fixture("example")
        checked = verify_wheel_catalog(body, "example", (records, bytes(8), bytes(8)))
        self.assertEqual(checked, records)
        body[397] ^= 1
        with self.assertRaisesRegex(ValueError, "dimensions"):
            verify_wheel_catalog(body, "example", (records, bytes(8), bytes(8)))

    def test_replaced_mesh_ownership_is_separate_from_mount_dimensions(self):
        from vehicle_fit import wheel_catalog_flags,session_mounts
        from copy import deepcopy
        all_parts=["rims","tyres","brakediscs","calipers"]
        pair=["tyres","rims"]
        rows=[dict(modelId="stock",donorWheelCatalog=1),
              dict(modelId="mixed",donorWheelCatalog=1,importedWheelAssembly=["rims"]),
              dict(modelId="legacy",importedWheelAssembly=all_parts),
              dict(modelId="new",importedWheelAssembly=all_parts,importedWheelMounts=1),
              dict(modelId="rotors",importedWheelAssembly=pair,importedWheelMounts=1),
              dict(modelId="prescaled",importedWheelAssembly=pair)]
        first=deepcopy(rows)
        self.assertEqual([wheel_catalog_flags(row) for row in rows],
                         [(True,False),(True,False),(False,False),(False,True),(False,True),(False,False)])
        self.assertEqual(session_mounts(rows),{"legacy","new","rotors"})
        self.assertEqual(rows,first)
        for invalid in (dict(importedWheelMounts=1),dict(importedWheelMounts=True,importedWheelAssembly=pair),
                        dict(importedWheelMounts=1,importedWheelAssembly=["rims"]),
                        dict(donorWheelCatalog=1,importedWheelAssembly=pair),
                        dict(importedWheelMounts=1,importedWheelAssembly=pair,donorWheelCatalog=1)):
            with self.assertRaises(ValueError):
                wheel_catalog_flags(invalid)

    def test_body_alone_cannot_register_a_wheel_header(self):
        body = fixture("example")
        struct.pack_into("<Q", body, 304, 6)
        with self.assertRaisesRegex(ValueError, "header"):
            verify_wheel_catalog(body, "example")

    def test_wrong_owner_duplicate_and_invalid_reference_fail(self):
        with self.assertRaisesRegex(ValueError, "header"):
            verify_wheel_catalog(fixture("another"), "example")
        for offset,value in ((312, 5), (536, 4), (552, 3)):
            with self.subTest(offset=offset):
                body = fixture("example")
                struct.pack_into("<Q", body, offset, value)
                with self.assertRaises(ValueError):
                    verify_wheel_catalog(body, "example")
        damaged = fixture("example")
        damaged[384:388] = damaged[412:416]
        with self.assertRaisesRegex(ValueError, "mount"):
            verify_wheel_catalog(damaged, "example")
