"""Synthetic Phoenix-shaped glass records. No game or archive required."""
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from complex_drawable import DrawableWriter
from native_preflight import check_windows
from reference_fragment import ReferenceFragment, append
from vehicle_fit import exclude_sections
from vehicle_glass import bind_windows, geometry_slot, read_windows, write_windows


BASE = 0x50000000
BONES = {"chassis": 0, "windscreen": 275, "windscreen_r": 276, "window_lf": 59}


def fixture():
    v = bytearray(1536)
    struct.pack_into("<Q", v, 0xf0, BASE+512)
    # Two shader records after a reserved donor slot. Only the last is glass.
    struct.pack_into("<QH", v, 272, BASE+320, 3)
    struct.pack_into("<QQQ", v, 320, BASE+360, BASE+360, BASE+364)
    struct.pack_into("<II", v, 360, 0x412da645, 0xfa9cc069)
    struct.pack_into("<4sHHI", v, 512, b"HWGV", 112, 3, 48+3*128)
    struct.pack_into("<I", v, 556, 1234)
    for i, child in enumerate((34, 35, 43)):
        off = 48 + 128*i
        struct.pack_into("<II", v, 524+8*i, child, off)
        # Maps for unit squares in the XY plane, two metres apart.
        struct.pack_into("<16f", v, 512+off, 4,0,0,0, 0,4,0,0, 0,0,1,0, -8*i,0,0,1)
        struct.pack_into("<4s5H", v, 512+off+64, b"CWGV", child, 13, 4, 4, 12)
        struct.pack_into("<12B", v, 512+off+112, *range(12))
    return SimpleNamespace(v=v, group=256)


def part(*xs, joint=0, material=1, z=0, size=1):
    points = [(x+u*size, v*size, z) for x in xs
              for u,v in ((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))]
    indices = list(range(len(points)))
    uv = {"TEXCOORD_0": [(i,0) for i in indices], "TEXCOORD_1": [(0,i) for i in indices]}
    return points, [(0,0,1)]*len(points), uv, indices, joint, material


class VehicleGlass(unittest.TestCase):
    def setUp(self):
        self.f = fixture()
        self.windows = read_windows(self.f.v)

    def test_fixed_roof_and_trim_cannot_be_taken_by_fallback_on_the_same_material(self):
        from vehicle_glass import planned_windows
        links = {34:"windscreen",35:"windscreen_r",43:"window_lf"}
        source = part(0,2,4)
        source[2]["_stationaryGlass"] = [True]*6+[False]*12
        result, slots = planned_windows([source], self.f, 1, BONES, self.windows,
                                        lambda item:item,links)
        self.assertEqual(set(slots),{35,43})
        self.assertEqual(sum(len(item[3]) for item in result),18)
        remaining, = [item for item in result if item[4]==0]
        self.assertEqual(remaining[0],source[0][:6])

    def test_an_incompatible_joint_cannot_recapture_an_unbound_cabin_pane(self):
        from vehicle_glass import planned_windows
        links = {34:"windscreen",35:"windscreen_r",43:"window_lf"}
        for excluded in ((),("windscreen_r",),("windscreen_r","window_lf")):
            result,slots = planned_windows([part(0,2,4)], self.f, 1, BONES, read_windows(self.f.v),
                                           lambda item:item,links,excluded=excluded)
            self.assertEqual(set(slots), {k for k,v in links.items() if v not in excluded})
            self.assertEqual(sum(len(x[3]) for x in result),18)
            for child,idx in slots.items():
                self.assertEqual(result[idx][4],BONES[links[child]])
            self.assertEqual(sum(len(x[3]) for x in result if x[4]==0),6*len(excluded))

    def compile(self, *items):
        result, slots = bind_windows(items, self.f, 1, BONES, self.windows, lambda item:item)
        write_windows(self.f.v, self.windows, slots)
        records = read_windows(self.f.v)
        self.assertEqual({c:geometry_slot(r) for c,r in records.items()}, slots)
        for child, record in records.items():
            before = self.windows[child]
            self.assertEqual(record[:70]+record[72:], before[:70]+before[72:])
        return result, slots

    def test_shared_material_splits_by_position_and_keeps_unmatched_faces(self):
        source = part(2, 8, 0, 4)
        output, slots = self.compile(source)
        self.assertEqual(slots, {35:0, 34:1, 43:2})
        self.assertEqual([p[4] for p in output], [276, 275, 59, 0])
        def triangles(parts):
            for points, normals, uv, indices, _, material in parts:
                for offset in range(0, len(indices), 3):
                    yield [(points[i], normals[i], uv["TEXCOORD_0"][i], uv["TEXCOORD_1"][i], material)
                           for i in indices[offset:offset+3]]
        self.assertCountEqual(list(triangles(output)), list(triangles([source])))

    def test_partial_match_compacts_odd_directory_without_moving_other_data(self):
        tail = self.f.v[944:]
        result, slots = self.compile(part(0, material=0), part(2))
        self.assertEqual(slots, {35:1})
        self.assertEqual([p[4] for p in result], [0,276])
        self.assertEqual(struct.unpack_from("<4sHHIII", self.f.v, 512),
                         (b"HWGV",112,1,160,35,32))
        self.assertEqual(self.f.v[532:540], bytes(8))
        self.assertEqual(struct.unpack_from("<I", self.f.v, 540)[0], 1234)
        self.assertEqual(self.f.v[944:], tail)

    def test_no_pane_keeps_geometry_and_clears_link_at_crash_boundary(self):
        for n in (11,12,13,14):
            with self.subTest(n=n):
                self.f = fixture()
                source = [part(0, material=0)]*n
                result, slots = self.compile(*source)
                self.assertEqual(result, source)
                self.assertEqual(slots, {})
                self.assertEqual(self.f.v[0xf0:0xf8], bytes(8))

    def test_skip_wheels_trim_off_plane_and_competing_batches(self):
        source = [part(2), part(0, joint=9), part(0, size=.1), part(0, z=.4), part(2)]
        self.assertEqual(self.compile(*source), (source, {}))

    def test_source_order_survives_splitting_around_body_sections(self):
        result, slots = self.compile(part(2,0), part(8,material=0), part(4))
        self.assertEqual([p[4] for p in result], [276,275,0,59])
        self.assertEqual(slots, {35:0,34:1,43:3})

    def write_sections(self, items, expected_count, slot_base=1):
        # Build actual model and streaming tables with placeholder GPU buffers.
        f = ReferenceFragment.__new__(ReferenceFragment)
        f.v, f.group = self.f.v, self.f.group
        f.draw = append(f.v, bytes(192))
        f.link(24, f.draw)
        stream = append(f.v, bytes(80))
        f.link(f.draw+176, stream)
        f.link(stream, append(f.v, bytes(16)))
        f.v[f.draw+184] = 3
        writer = DrawableWriter.__new__(DrawableWriter)
        writer.f, writer.slot_base = f, slot_base
        writer.model = append(f.v, bytes(64))
        writer.geom = append(f.v, bytes(80))
        skeleton = [{"name":str(i),"index":i} for i in range(277)]
        for name, index in BONES.items():
            skeleton[index]["name"] = name
        struct.pack_into("<H", f.v, writer.geom+44, len(skeleton))
        f.v[writer.model+48:writer.model+50] = bytes((len(skeleton)%256, 0x30))
        for off in (80,88):
            f.link(f.draw+off, writer.model)
        def geometry(points, *args):
            return writer.geom, (tuple(map(min,zip(*points))), tuple(map(max,zip(*points))))
        with patch.object(writer,"geometry",geometry), patch("complex_drawable.parts",return_value=items):
            count = writer.replace({}, b"", {}, {"drawable":{"skeleton":skeleton, "shaders":[]}}, 0)
        self.assertEqual(count, expected_count)
        return writer

    def test_issue_20_stale_slot_reads_material_ids(self):
        # Match the high-detail material base with a synthetic non-glass table.
        for count in range(10, 16):
            with self.subTest(sections=count):
                self.f = fixture()
                v = self.f.v
                table = append(v, struct.pack("<Q", BASE+360)*26)
                struct.pack_into("<QH", v, self.f.group+16, BASE+table, 26)
                inherited = read_windows(v)
                writer = self.write_sections([part(0, material=0)]*count, count, slot_base=25)
                f = writer.f
                self.assertEqual(read_windows(v), {})
                model = f.ptr(f.ptr(f.ptr(f.draw+80)))
                geometry, materials = f.ptr(model+8), f.ptr(model+32)
                self.assertEqual(struct.unpack_from("<H", v, model+16)[0], count)
                slot = geometry_slot(inherited[34])
                self.assertEqual(slot, 13)
                # Inspect eight serialized bytes at the old lookup offset. For
                # 11 and 12 sections these are material entries 4 through 7.
                if count in (11, 12):
                    self.assertEqual(geometry+8*slot, materials+2*4)
                    value, = struct.unpack_from("<Q", v, geometry+8*slot)
                    self.assertEqual(value, 0x0019001900190019)  # R12 in #20
                reason = "targets section 13" if count <= slot else "non-glass"
                with self.assertRaisesRegex(ValueError, reason):
                    check_windows(v, f.group, inherited, materials, [0]*count, [("chassis",)])

    def test_writer_and_section_filter_keep_both_levels_in_sync(self):
        writer = self.write_sections([part(0,2,4)], 3)
        f = writer.f
        self.assertEqual(writer.window_slots, {34:0,35:1,43:2})
        f.v = exclude_sections(f.v, (1.9,-1,-1,3.1,2,1), 1)
        self.assertEqual({k:geometry_slot(v) for k,v in read_windows(f.v).items()}, {34:0,43:1})
        for off in (80,88):
            model = f.ptr(f.ptr(f.ptr(f.draw+off)))
            self.assertEqual(struct.unpack_from("<HH", f.v, model+16), (2,2))

    def test_overlapping_projections_are_ambiguous(self):
        self.windows[35] = self.windows[34][:64]+self.windows[35][64:]
        self.assertEqual(self.compile(part(0)), ([part(0)], {}))

    def test_absent_table_preserves_mesh(self):
        struct.pack_into("<Q", self.f.v, 0xf0, 0)
        self.windows = read_windows(self.f.v)
        self.assertEqual(self.compile(part(0)), ([part(0)], {}))

    def test_reject_corrupt_links_directory_and_map_extent(self):
        for offset, fmt, value in ((240,"Q",BASE-1), (520,"I",4096), (528,"I",49),
                                   (532,"I",34), (628,"H",35), (636,"H",65535)):
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "glass"):
                v = self.f.v.copy()
                struct.pack_into("<"+fmt, v, offset, value)
                read_windows(v)

    def test_preflight_checks_bounds_before_material_then_shader_and_joint(self):
        v = self.f.v
        windows = {34:self.windows[34]}
        layout = [("chassis",), ("windscreen",)]
        def check(count, material, joint):
            struct.pack_into("<H", v, 400+2*13, material)
            check_windows(v, self.f.group, windows, 400, [joint]*count, layout)
        with self.assertRaisesRegex(ValueError, "child 34.*13 of 13"):
            check(13, 65535, 1)
        with self.assertRaisesRegex(ValueError, "material index"):
            check(14, 65535, 1)
        with self.assertRaisesRegex(ValueError, "non-glass"):
            check(14, 1, 1)
        with self.assertRaisesRegex(ValueError, "wrong joint"):
            check(14, 2, 0)
        check(14, 2, 1)
