"""Optical ownership, stream area and isolated table growth without game data."""
import struct
import unittest
from unittest.mock import patch

import numpy as np

import lamp_areas
from meshlet_buffer import encode_meshlets
from position_buffer import encode_positions
from reference_fragment import FragmentView, ReferenceFragment, PHYSICAL, VIRTUAL, append
from signal_lamps import FAMILY


class Fragment(FragmentView):
    link = ReferenceFragment.link

    def __init__(self):
        self.v = bytearray(32)
        self.p = bytearray()
        self.draw = self.new(24,184)
        self.sk = self.new(self.draw+24,128)
        desc = self.new(self.sk+40,80*4)
        self.put(self.sk+108,"H",4)
        for i,name in enumerate((b"root",b"old_wing",b"new_side",b"repeat")):
            self.link(desc+80*i+48,append(self.v,name+b"\0"))
        self.table = q = self.new(self.sk+80,200)
        self.put(q+24,"IIQ",1,1,8)
        self.put(q+64,"4IQ",1,0,2,2,40)
        self.link(q+88,q)
        self.put(q+96,"3I",0xffff0001,0x76543210,0xdb82b1cc)
        self.put(q+120,"IIQIIQ",0xdb82b1cc,0xffff0018,0,2,2,40)
        self.put(q+152,"IIQIIQ",0xfae1878f,0xffff0017,0,2,2,16)
        self.put(q+184,"IIff",3,1,0.75,0.125)
        group = self.new(self.draw+16,32)
        shaders = self.new(group+16,16)
        self.put(group+24,"H",2)
        for i,family in enumerate((int(FAMILY,16),42)):
            self.put(self.new(shaders+8*i,8),"I",family)
        self.streams = []

    def put(self, at, fmt, *values):
        struct.pack_into("<"+fmt,self.v,at,*values)

    def new(self, field, size):
        pos = append(self.v,bytes(size))
        self.link(field,pos)
        return pos

    def gpu(self, field, data):
        block = self.new(field,80)
        data = bytes(data)+bytes(-len(data)%4)
        self.put(block+8,"I",len(data)//4)
        self.put(block+24,"Q",PHYSICAL+append(self.p,data))
        return block

    def level(self, lod, entries):
        root = self.new(self.draw+80+8*lod,16)
        self.put(root+8,"H",1)
        m = self.new(self.new(root,8),64)
        self.put(m+16,"H",len(entries))
        table = self.new(m+8,len(entries)*8)
        slots = self.new(m+32,len(entries)*2)
        for i,(owner,slot,width) in enumerate(entries):
            self.put(slots+2*i,"H",slot)
            geom = self.new(table+8*i,80)
            points = [(0.,0.,0.),(.25,0.,0.),(0.,.5,0.)]
            record,packed = encode_positions(points)
            vertices = struct.pack("<I",64<<8)+bytes(92)+record+packed+owner.to_bytes(width,"little")*3
            vb = self.gpu(geom+8,vertices)
            decl = self.new(vb+64,320)
            self.put(decl+312,"Q",3<<10)
            self.put(decl+80,"I",152)
            self.put(decl+228,"B",width)
            self.gpu(self.new(geom+64,8),encode_meshlets(points,[0,1,2],joint_width=width))
            self.streams.append((struct.unpack_from("<Q",self.v,vb+24)[0]-PHYSICAL,decl))


class LampAreaTests(unittest.TestCase):
    def setUp(self):
        self.f = Fragment()
        self.rows = {"one":dict(mode="switch",joint="repeat"),
                     "two":dict(mode="switch",joint="old_wing",contact="new_side"),
                     "three":dict(mode="unlit",joint="old_wing"),
                     "four":dict(mode="switch",joint="unknown")}
        self.f.level(0,[(2,0,1),(3,0,1),(1,0,1),(2,1,1)])
        self.f.level(1,[(2,0,2),(2,0,2)])

    def test_production_compiler_completes_new_contacts_once(self):
        before = lamp_areas.read(self.f)
        self.assertEqual(lamp_areas.complete(self.f, self.rows), {"2": 3/16})
        self.assertEqual(lamp_areas.read(self.f), {**before, 2: 3/16})
        saved = bytes(self.f.v), bytes(self.f.p)
        self.assertEqual(lamp_areas.complete(self.f, self.rows), {})
        self.assertEqual((self.f.v, self.f.p), saved)

    def test_only_measured_automatic_surfaces_recalibrate_existing_apertures(self):
        original = lamp_areas.read(self.f)
        self.rows["one"]["measuredOptics"] = True
        self.rows["manual"] = dict(self.rows["one"], measuredOptics=False)
        lamp_areas.complete(self.f, self.rows)
        for joint, expected in original.items():
            self.assertEqual(lamp_areas.read(self.f)[joint], expected)
        del self.rows["manual"]
        changed = lamp_areas.complete(self.f, self.rows)
        self.assertTrue(changed)
        self.assertEqual(lamp_areas.complete(self.f, self.rows), {})

    def test_optical_area_integrates_folds_without_cancelling_closed_faces(self):
        # One and the same two-triangle signal, compared at three fold angles.
        f = Fragment()
        f.level(0, [(2,0,1)])
        vertices = np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1]], dtype=float)
        with patch.object(lamp_areas, "decode_positions", return_value=vertices), \
             patch.object(lamp_areas, "decode_triangles") as tri:
            for second, expected in (([0,1,2],1.), ([0,1,3],.5 + .5**1.5), ([0,2,1],.5)):
                tri.return_value = np.array([[0,1,2],second])
                self.assertEqual(lamp_areas._measure(f, {2})[2], 1.)
                self.assertAlmostEqual(lamp_areas._measure(f, {2}, optical={2})[2],expected)
                self.assertEqual(lamp_areas._measure(f, {2}, optical={3})[2], 1.)

    def test_no_unlit_emitter_or_missing_tier(self):
        self.assertEqual(lamp_areas.complete(None, {}), {})
        self.assertEqual(lamp_areas.complete(None, {"a": self.rows["three"]}), {})
        struct.pack_into("<Q", self.f.v, self.f.sk+80, 0)
        self.assertEqual(lamp_areas.complete(self.f, self.rows), {})

    def test_sums_each_emitting_section_once_per_level(self):
        measured = lamp_areas.measure(self.f,self.rows)
        self.assertEqual(set(measured),{2,3})
        self.assertAlmostEqual(measured[2],3/16)
        self.assertAlmostEqual(measured[3],1/16)
        self.assertEqual(lamp_areas.measure(self.f,[2,3,2,999,-1]),measured)
        self.assertEqual(lamp_areas.measure(self.f,["new_side","repeat"]),measured)

    def test_growth_preserves_old_list_self_link_other_values_and_gpu(self):
        f = self.f
        before,p = bytes(f.v),bytes(f.p)
        changes = lamp_areas.update(f,self.rows,missing_only=True)
        self.assertEqual(set(changes),{2})
        self.assertIsNone(changes[2][0])
        self.assertAlmostEqual(changes[2][1],3/16)
        q = f.ptr(f.sk+80)
        self.assertGreaterEqual(q,len(before))
        self.assertEqual(f.ptr(q+88),q)
        self.assertEqual(f.ptr(f.table+88),f.table)
        self.assertEqual(struct.unpack_from("<I",f.v,q+100)[0],0x76543210)
        self.assertEqual(struct.unpack_from("<IIQ",f.v,q+168),(3,3,20))
        self.assertEqual(struct.unpack_from("<III",f.v,q+184),(3,1,2))
        self.assertEqual(struct.unpack_from("<ff",f.v,q+196),(0.75,0.125))
        self.assertEqual(f.v[:f.sk+80],before[:f.sk+80])
        self.assertEqual(f.v[f.sk+88:len(before)],before[f.sk+88:])
        self.assertEqual(f.p,p)
        after = bytes(f.v)
        self.assertEqual(lamp_areas.update(f,self.rows,missing_only=True),{})
        self.assertEqual(f.v,after)

    def test_existing_rows_change_only_the_measured_scalar(self):
        f = self.f
        old = bytes(f.v)
        changed = lamp_areas.update(f,[3])
        self.assertEqual(changed[3][0],0.75)
        self.assertAlmostEqual(changed[3][1],1/16)
        at = f.table+192
        self.assertEqual(f.v[:at],old[:at])
        self.assertEqual(f.v[at+4:],old[at+4:])
        self.assertEqual(lamp_areas.update(f,[3]),{})

    def test_mixed_growth_updates_existing_and_new(self):
        f = self.f
        self.assertEqual(set(lamp_areas.update(f,self.rows)),{2,3})
        self.assertEqual(lamp_areas.read(f)[1],0.125)
        self.assertEqual(lamp_areas.update(f,self.rows),{})

    def test_absent_table_missing_or_inactive_switch_keeps_resource(self):
        f = self.f
        before = bytes(f.v)
        self.assertEqual(lamp_areas.update(f,{"x":dict(mode="unlit",joint="repeat")}),{})
        self.assertEqual(lamp_areas.update(f,["unknown"]),{})
        self.assertEqual(f.v,before)
        f.put(f.sk+80,"Q",0)
        before = bytes(f.v)
        self.assertEqual(lamp_areas.update(f,self.rows),{})
        self.assertEqual(lamp_areas.read(f),{})
        self.assertEqual(f.v,before)

    def test_rejects_malformed_and_shared_tables_before_writes(self):
        for offset,fmt,value in [(88,"Q",VIRTUAL),(104,"I",0),(136,"I",3),(176,"Q",0),
                                 (188,"I",3),(188,"I",4),(192,"f",float("nan")),(196,"f",0)]:
            with self.subTest(offset=offset):
                f = Fragment()
                f.level(0,[(2,0,1)])
                f.put(f.table+offset,fmt,value)
                before = bytes(f.v)
                with self.assertRaises(ValueError):
                    lamp_areas.update(f,self.rows)
                self.assertEqual(f.v,before)
        for pos in (self.f.table,self.f.table+184):
            f = self.f
            f.link(8,pos)
            before = bytes(f.v)
            with self.assertRaisesRegex(ValueError,"shared"):
                lamp_areas.update(f,[2])
            self.assertEqual(f.v,before)

    def test_rejects_ambiguous_mesh_without_partial_write(self):
        f = self.f
        offset,_ = f.streams[0]
        f.p[offset+153] = 3
        before = bytes(f.v)
        with self.assertRaisesRegex(ValueError,"several owners"):
            lamp_areas.update(f,self.rows)
        self.assertEqual(before,f.v)

    def test_readback_failure_restores_original_section(self):
        for bindings in ([2],[3],[2,3]):
            with self.subTest(bindings=bindings):
                f = self.f
                before = bytes(f.v)
                with patch.object(lamp_areas,"read",return_value={}):
                    with self.assertRaisesRegex(ValueError,"readback"):
                        lamp_areas.update(f,bindings)
                self.assertEqual(f.v,before)


if __name__ == "__main__":
    unittest.main()
