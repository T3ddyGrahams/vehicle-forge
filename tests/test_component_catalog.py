"""Component catalog linking on original synthetic catalogs. No game data."""
import struct
import unittest
from unittest.mock import patch
import component_catalog as cat
from build_startup_mount_fixtures import framed
from late_vehicle_package import directory
from metadata_control import system

ROOTS = 2


def slot_map(groups, slots, parts):
    """Spread slots over all groups; the last slot owns the remaining parts."""
    raw = bytearray()
    for _ in range(groups):
        raw += b"\x80"*16 + bytes(256)
    for n in range(slots):
        group, i = n % groups, n // groups
        raw[group*272+i] = n
        size = parts-slots+1 if n == slots-1 else 1
        struct.pack_into("<IIHH", raw, group*272+16+16*i, 0x1000+n, 0, n, size)
    return raw


class Catalog:
    """Minimal catalog holding any number of donors with their own block lengths."""

    def __init__(self, layout, donors):
        self.layout = layout
        self.pools = {kind: bytearray() for kind in layout.types}
        self.pools[cat.ROOT] += bytes(56)
        self.bodies = {}
        for name, groups, slots, parts in donors:
            self.donor(name, groups, slots, parts)
        refs = self.pools[cat.REFS]
        struct.pack_into("<IIQ", self.pools[cat.ROOT], 40, len(refs)//8, len(refs)//8, layout.index(cat.REFS))

    def add(self, kind, raw):
        pool = self.pools[kind]
        ref = len(pool) << 20 | self.layout.index(kind)
        pool += raw
        return ref

    def donor(self, name, groups, slots, parts):
        ident = cat.identity(name)
        header = bytearray(56)
        struct.pack_into("<Q", header, 8, ident)
        struct.pack_into("<IIQ", header, 16, 4, 4, self.add(cat.OFFSETS, bytes(4*28)))
        struct.pack_into("<IIQ", header, 32, 4, 4, self.add(cat.SHORTS, bytes(8)))
        lod = bytearray(24)
        names = struct.pack("<3Q", *(cat.identity(name+s) for s in ("_hi", "_mid", "")))
        struct.pack_into("<IIQ", lod, 8, 3, 3, self.add(cat.HASHES, names))
        body = bytearray(176)
        struct.pack_into("<QIIQ", body, 8, ident, 3, 3, 0)
        struct.pack_into("<Q", body, 24, self.add(cat.LOD, lod))
        struct.pack_into("<IIQ", body, 32, 3, 3, self.add(cat.FLAGS, bytes(3)))
        lists = b"".join(struct.pack("<IIQ", n, n, self.add(cat.NAMES, bytes([n])*n)) for n in (1, 5, 9))
        struct.pack_into("<IIQ", body, 48, 3, 3, self.add(cat.LISTS, lists))
        struct.pack_into("<IIQ", body, 112, parts, parts, self.add(cat.PARTS, bytes(parts*16)))
        struct.pack_into("<IIQ", body, 160, groups, slots, self.add(cat.SLOTS, slot_map(groups, slots, parts)))
        self.bodies[name] = len(self.pools[cat.BODY])
        self.pools[cat.REFS] += struct.pack("<QQ", self.add(cat.HEADER, header), self.add(cat.BODY, body))

    def build(self, sizes=None):
        data = bytearray(b"PSIN"+bytes(4))
        for kind in self.layout.types:
            data += struct.pack("<IIQ", kind, len(self.pools[kind]), 0xaaaaaaaaaaaaaaaa)
        data += bytes(self.layout.start-len(data))
        for kind in self.layout.types:
            data += self.pools[kind]
            data += b"p"*(-len(data) % 16)
        struct.pack_into(">I", data, 4, len(data))
        sizes = {**cat.RECORDS, **(sizes or {})}
        rows = b"".join(struct.pack("<IIQQIHH", kind, 0, 0, 0xaaaaaaaaaaaaaaaa, size, 0, 1) for kind, size in sizes.items())
        fields = bytes(16*len(sizes))
        data += b"LSCH"+struct.pack(">I", 8+len(rows)+len(fields))+rows+fields
        return framed(data+b"CHKS\0\0\0\x14"+bytes(8)+b"zppp")


def vehicle_info(tables, refs_block, root_block):
    """Smallest metadata resource accepted by the linker."""
    body = bytearray(256)
    rows = []
    for n in range(1, tables+1):
        kind, raw = 0x9000+n, bytes(16)
        if n == refs_block:
            kind, raw = 7, bytes(8*ROOTS)
        elif n == root_block:
            kind, raw = 0xd25ffb01, bytes(40)+struct.pack("<IIQ", ROOTS, ROOTS, refs_block)
        rows.append((kind, len(raw), 0x50000000+len(body)))
        body += raw+bytes(-len(raw) % 16)
    struct.pack_into("<Q", body, 8, 0x50000000+128)
    struct.pack_into("<Q", body, 40, 0x50000000+len(body))
    struct.pack_into("<H", body, 72, 0)
    struct.pack_into("<Q", body, 56, 0x50000000+len(body))
    struct.pack_into("<HH", body, 76, tables, 64)
    for row in rows:
        body += struct.pack("<IIQ", *row)
    return b"RSC8\x03\0\0\0"+struct.pack("<II", len(body), 0)+body


class ComponentCatalogTests(unittest.TestCase):
    DONORS = (("donortwo", 2, 11, 23), ("donorfour", 4, 28, 90))

    def setUp(self):
        self.layout = cat.STANDARD
        self.info = (15, 5, 9)

    def profiles(self, **change):
        rows = {name: cat.NativeDonorProfile(name, self.layout, ROOTS, parts, slots, groups, info=self.info)
                for name, groups, slots, parts in self.DONORS}
        for name, values in change.items():
            rows[name] = cat.NativeDonorProfile(**{**vars(rows[name]), **values})
        return patch.dict(cat.PROFILES, rows)

    def link(self, catalog, donor, model="addon", **change):
        with self.profiles(**change):
            return cat.link_donor_info(vehicle_info(*self.info), catalog, model, donor)

    def rejects(self, message, catalog, donor="donorfour", model="addon", **change):
        with self.assertRaisesRegex(ValueError, message):
            self.link(catalog, donor, model, **change)

    def test_two_and_four_groups_link_their_own_blocks_in_both_layouts(self):
        for self.layout, self.info in ((cat.STANDARD, (15, 5, 9)), (cat.COMPACT, (13, 4, 8)), (cat.COMPACT, (15, 5, 9))):
            catalog = Catalog(self.layout, self.DONORS).build()
            for name, groups, slots, parts in self.DONORS:
                with self.subTest(name, layout=len(self.layout.types)):
                    result = self.link(catalog, name)
                    self.assertEqual(result, self.link(catalog, name))
                    blocks = directory(result[16:])
                    sizes = {}
                    for kind, size, pointer in blocks[self.info[0]:]:
                        sizes.setdefault(kind, []).append(size)
                        if kind == cat.SLOTS:
                            self.assertEqual(result[16+system(pointer):][:size], slot_map(groups, slots, parts))
                    self.assertEqual(sizes[cat.SLOTS], [groups*272])
                    self.assertEqual(sizes[cat.PARTS], [parts*16])
                    self.assertEqual(sizes[cat.NAMES], [1, 5, 9])
                    self.assertIn(struct.pack("<3Q", *(cat.identity("addon"+s) for s in ("_hi", "_mid", ""))), result)
                    self.assertNotIn(struct.pack("<Q", cat.identity(name)), result)

    def test_extended_catalog_keeps_the_other_donor(self):
        for self.layout in (cat.STANDARD, cat.COMPACT):
            catalog = Catalog(self.layout, self.DONORS).build()
            with self.profiles():
                extended = cat.extend_catalog(catalog, "addon", "donorfour")
                pools, _ = cat.split(extended, self.layout)
                self.assertEqual(len(pools[self.layout.index(cat.BODY)]), 3*176)
                with self.assertRaisesRegex(ValueError, "duplicate model"):
                    cat.extend_catalog(extended, "addon", "donortwo")
                cat.extend_catalog(extended, "another", "donortwo")

    def test_group_count_must_match_the_profile(self):
        catalog = Catalog(self.layout, self.DONORS).build()
        self.rejects("unexpected component slots", catalog, donorfour=dict(groups=2))
        self.rejects("unexpected component slots", catalog, donorfour=dict(slots=27))
        self.rejects("unsupported component counts", catalog, donorfour=dict(parts=91))

    def corrupt(self, change):
        catalog = Catalog(self.layout, self.DONORS)
        change(catalog, catalog.pools[cat.SLOTS], catalog.pools[cat.BODY], catalog.bodies["donorfour"])
        return catalog.build()

    def test_corrupt_references_and_slots(self):
        start = 2*272  # donorfour follows the two groups of donortwo
        def ref(value):
            return lambda c, s, b, at: struct.pack_into("<Q", b, at+168, value(c))
        def put(offset, fmt, *values):
            return lambda c, s, b, at: struct.pack_into(fmt, s, start+offset, *values)
        index = self.layout.index(cat.SLOTS)
        cases = (
            ("bad catalog reference", ref(lambda c: (start+272) << 20 | index)),
            ("bad catalog reference", ref(lambda c: start << 20 | self.layout.index(cat.PARTS))),
            ("missing or duplicate component slot", ref(lambda c: index)),
            ("missing or duplicate component slot", put(0, "<B", 0x80)),
            ("missing or duplicate component slot", put(272+16, "<I", 0x1000)),
            ("unsupported component slot state", put(0, "<B", 0xfe)),
            ("do not cover the part list", put(16+8, "<HH", 1, 1)),
            ("do not cover the part list", put(16+8, "<HH", 0, 0)),
            ("bad catalog reference", lambda c, s, b, at: struct.pack_into("<Q", b, at+120, (1 << 40) | self.layout.index(cat.PARTS))),
            ("unexpected optional fields", lambda c, s, b, at: struct.pack_into("<I", b, at+128, 1)),
        )
        for message, change in cases:
            with self.subTest(message):
                self.rejects(message, self.corrupt(change))

    def test_identity_collisions(self):
        catalog = Catalog(self.layout, self.DONORS+(("donorfour", 4, 28, 90),))
        self.rejects("missing or ambiguous donor", catalog.build())
        catalog = Catalog(self.layout, self.DONORS)
        self.rejects("duplicate model", catalog.build(), model="donortwo")
        catalog.pools[cat.HASHES] += struct.pack("<Q", cat.identity("addon_mid"))
        self.rejects("fragment identity collision", catalog.build())

    def test_unknown_schemas_and_donors(self):
        catalog = Catalog(self.layout, self.DONORS)
        self.rejects("unsupported catalog record size", catalog.build({cat.SLOTS: 544}))
        data = bytearray(catalog.build())
        data[self.layout.start] ^= 1
        self.rejects("invalid catalog checksum", bytes(data))
        self.rejects("Unknown component donor", catalog.build(), "notregistered")
        self.rejects("missing or ambiguous donor", Catalog(self.layout, self.DONORS[:1]).build())
        self.rejects("schema mismatch", Catalog(cat.COMPACT, self.DONORS).build())
        data = bytearray(catalog.build())
        struct.pack_into("<I", data, 8+16*(self.layout.index(cat.SLOTS)-1), 0x102)
        self.rejects("schema mismatch", framed(data))

    def test_missing_layout_and_truncated_blocks(self):
        data = Catalog(self.layout, self.DONORS).build()
        for layout in (None, cat.CatalogLayout(self.layout.types[:-1])):
            with self.assertRaisesRegex(ValueError, "unknown catalog layout"):
                cat.split(data, layout)
        for kind in (cat.ROOT, cat.HEADER, cat.BODY, cat.SLOTS):
            catalog = Catalog(self.layout, self.DONORS)
            catalog.pools[kind].pop()
            self.rejects("invalid catalog block size", catalog.build())

    def test_bad_root_and_lod_references(self):
        catalog = Catalog(self.layout, self.DONORS)
        refs = catalog.pools[cat.REFS]
        refs[:8] = refs[8:16]
        self.rejects("invalid catalog root references", catalog.build())
        for offset in (1, 1 << 30):
            def change(c, slots, body, at):
                struct.pack_into("<Q", body, at+24, offset << 20 | self.layout.index(cat.LOD))
            self.rejects("invalid LOD reference", self.corrupt(change))

    def test_archive_required_only_for_dedicated_catalogs(self):
        for donor in ("schafter3", "italirsx"):
            with self.assertRaisesRegex(ValueError, "Original game archives required"):
                cat.donor_catalog(donor, None, None)

    def test_public_profiles_are_unchanged(self):
        self.assertEqual({p.name: (len(p.layout.types), p.roots, p.parts, p.slots, p.groups) for p in cat.PROFILES.values()},
                         {"phoenix": (14, 34, 22, 22, 2), "deviant": (14, 47, 18, 17, 2),
                          "schafter3": (14, 13, 135, 27, 2), "italirsx": (13, 38, 856, 20, 2)})


if __name__ == "__main__":
    unittest.main()
