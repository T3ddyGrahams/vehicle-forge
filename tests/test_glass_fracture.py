"""Private native window maps. No reference vehicle or game installation required."""
import struct
import unittest
from types import SimpleNamespace

import numpy as np

from glass_fracture import pack, rebuild, unpack, verify
from meshlet_buffer import decode_triangles, encode_meshlets
from physics_pose import _child_frame, _write_child_frame
from test_vehicle_glass import fixture
from vehicle_glass import geometry_slot, read_windows, verify_glass_fit, write_windows


class Field(unittest.TestCase):
    def setUp(self):
        self.f = fixture()
        self.original = read_windows(self.f.v)
        self.template = self.original[34]
        self.points = np.array([[-.6,.76,.35],[.6,.76,.35],[.35,.39,.87],[-.35,.39,.87],
                                [.0,.597,.67]])
        self.faces = np.array([[0,1,4],[1,2,4],[2,3,4],[3,0,4]])

    def test_curved_trapezoid_owns_dimensions_and_contour(self):
        record = rebuild(self.template, self.points, self.faces)
        verify_glass_fit(record, self.points)
        verify(record, self.points, self.faces)
        field = unpack(record)
        self.assertEqual(field.shape[1], 48)
        self.assertGreater(field.shape[0], 24)
        self.assertEqual(field[field.shape[0]//2, 24], 255)
        self.assertLess(field[0, 0]*field[-1, 0], 0)
        self.assertTrue(np.all(abs(field-field[:,::-1]) <= 1))
        self.assertEqual(len(record)%16,0)
        self.assertEqual(record[64:72],self.template[64:72])
        self.assertEqual(record[78:112],self.template[78:112])
        # Rotating/changing the donor frame in the same hemisphere must
        # not change the perspective, resolution, strength or clipping.
        another = bytearray(self.template)
        struct.pack_into("<HH",another,72,61,23)
        struct.pack_into("<3f",another,0,9.,1.,.04)
        struct.pack_into("<3f",another,48,9.,13.,2.)
        another[112:] = b"\x91"*16
        actual = rebuild(another, self.points, self.faces)
        self.assertEqual(actual,record)

    def test_winding_duplicates_and_uv_seams_do_not_split_the_field(self):
        a = rebuild(self.template, self.points, self.faces)
        both = np.vstack([self.faces,self.faces[:,::-1]])
        b = rebuild(self.template, self.points, both)
        self.assertEqual(a,b)
        corners = self.points[self.faces.ravel()]
        seam = rebuild(self.template, corners, np.arange(len(corners)).reshape(-1,3))
        self.assertTrue(np.array_equal(unpack(a)>=0,unpack(seam)>=0))

    def test_indexed_surface_detects_changed_topology(self):
        a = rebuild(self.template, self.points, self.faces)
        with self.assertRaisesRegex(ValueError,"indexed surface"):
            verify(a,self.points,self.faces[:-1])
        mutated = bytearray(a)
        height = struct.unpack_from("<H",a,74)[0]
        mutated[112+2*height+2] ^= 0x10
        with self.assertRaisesRegex(ValueError,"indexed surface"):
            verify(mutated,self.points,self.faces)
        with self.assertRaisesRegex(ValueError,"packed surface"):
            verify(a,self.points+np.array((.01,0.,0.)),self.faces)

    def test_two_runs_inclusive_ends_and_empty_row(self):
        field = np.array([[-1,-1,-1,-1,-1,-1,-1,-1],
                          [-1,0,60,255,255,147,18,-1],
                          [-1,6,79,177,154,7,-1,-1]],dtype=np.int16)
        payload = pack(field)
        self.assertEqual(payload[6:15],bytes((255,1,2,0,60,5,6,147,18)))
        rec = bytearray(self.template[:112])+payload
        struct.pack_into("<3H",rec,72,8,3,len(payload))
        np.testing.assert_array_equal(field,unpack(rec))
        for index,bad in ((112,1),(114,0),(119,8),(120,8),(123,2),(124,1)):
            with self.subTest(offset=index),self.assertRaises(ValueError):
                copy = rec.copy()
                copy[index]=bad
                unpack(copy)
        with self.assertRaises(ValueError):
            unpack(rec[:-1])

    def test_relocation_keeps_adjacent_allocations_and_directory_word(self):
        r = self.original.copy()
        slots = {34:57,43:7}
        before = bytes(self.f.v)
        for key in slots:
            r[key] = rebuild(r[key],self.points,self.faces)
        write_windows(self.f.v,r,slots)
        at = struct.unpack_from("<Q",self.f.v,240)[0]-0x50000000
        self.assertEqual(at,len(before))
        self.assertEqual(self.f.v[248:at],before[248:])
        self.assertEqual(struct.unpack_from("<I",self.f.v,at+28)[0],1234)
        after = read_windows(self.f.v)
        self.assertEqual({k:geometry_slot(v) for k,v in after.items()},slots)
        for key in slots:
            verify(after[key],self.points,self.faces)

    def test_seal_distance_and_free_upper_edge(self):
        from glass_fracture import _strength, SUBPIXELS
        mask = np.ones((16*SUBPIXELS,30*SUBPIXELS),bool)
        enclosed = _strength(mask)
        open_top = _strength(mask, frameless=True)
        self.assertEqual(open_top[0,12], 255)
        self.assertLess(open_top[-1,12], 145)
        self.assertLess(enclosed[0,12], 125)
        self.assertGreater(enclosed[0,12], 85)
        self.assertGreater(enclosed[0,12], _strength(mask, legacy=True)[0,12])
        self.assertTrue(np.all(enclosed[::-1] == enclosed))
        mask[:,:SUBPIXELS] = False
        for mode in (False,True):
            self.assertTrue((_strength(mask,frameless=mode)[:,0] == -1).all())

    def test_compact_frame_has_a_full_centre_and_an_independent_rim(self):
        points = np.array([[0., .9, .15], [.16, .9, .075], [0., .9, 0.]])
        faces = np.array([[0, 1, 2]])
        rec = rebuild(self.template, points, faces, framed=True)
        field = unpack(rec)
        self.assertEqual(field.max(), 255)
        self.assertTrue((field < 0).any())
        self.assertTrue(((0 <= field) & (field < 128)).any())
        self.assertTrue(((128 <= field) & (field < 255)).any())
        verify(rec, points, faces)
        mirror = rebuild(self.template, points, faces[:, ::-1], framed=True)
        np.testing.assert_array_equal(field, unpack(mirror))
        self.assertEqual(rec[64:72], self.template[64:72])

    def test_small_seal_only_changes_an_enclosed_sheet_without_a_full_centre(self):
        from glass_fracture import _strength, SUBPIXELS
        s = SUBPIXELS
        full = np.ones((16*s, 12*s), bool)
        strip = np.ones((3*s, 20*s), bool)
        strip[:, 8*s:10*s] = False
        for mask, frameless in ((strip, True), (full, False)):
            old = _strength(mask, frameless=frameless, compact=False)
            np.testing.assert_array_equal(old, _strength(mask, frameless=frameless))
        old = _strength(strip, compact=False)
        new = _strength(strip)
        self.assertLess(old.max(), 255)
        self.assertEqual(new.max(), 255)
        np.testing.assert_array_equal(old == -1, new == -1)
        np.testing.assert_array_equal(new[:, ::-1], _strength(strip[:, ::-1]))
        np.testing.assert_array_equal(new.T, _strength(strip.T))
        single = np.zeros_like(full)
        single[:s, :s] = True
        only = _strength(single)
        self.assertEqual(only[0, 0], 255)
        self.assertEqual((only >= 0).sum(), 1)

    def test_compact_revision_five_remains_distinct_and_verifiable(self):
        from glass_fracture import _field
        points = self.points * .135
        rec = rebuild(self.template, points, self.faces, framed=True)
        matrix = np.frombuffer(rec, "<f4", 16).reshape(4,4)
        width, height = struct.unpack_from("<HH", rec, 72)
        data = pack(_field(points, self.faces, matrix, width, height, compact=False))
        old = bytearray(rec[:112]) + data
        struct.pack_into("<H", old, 76, len(data))
        self.assertLess(unpack(old).max(), 255)
        verify(old, points, self.faces, revision=5)
        verify(rec, points, self.faces, revision=6)
        for record, revision in ((old, 6), (rec, 5)):
            with self.assertRaisesRegex(ValueError, "indexed surface"):
                verify(record, points, self.faces, revision=revision)

    def test_existing_revision_four_is_still_verified(self):
        from glass_fracture import _field
        record = bytearray(rebuild(self.template, self.points, self.faces))
        matrix = np.frombuffer(record,"<f4",16).reshape(4,4)
        w,h = struct.unpack_from("<HH",record,72)
        data = pack(_field(self.points, self.faces, matrix, w, h, legacy=True))
        struct.pack_into("<H",record,76,len(data))
        old = record[:112]+data
        verify(old,self.points,self.faces,revision=4)
        with self.assertRaisesRegex(ValueError,"indexed surface"):
            verify(old,self.points,self.faces)

    def test_upper_sash_comes_from_the_moving_source_door(self):
        from pane_parts import upper_frame
        pane = np.array([[.9,-.6,.6],[.9,.45,.6],[.75,.3,.98],[.75,-.53,.98]])
        sill = np.array([[.95,-.59,.18],[.95,.47,.18],[.94,.5,.61],[.94,-.59,.61]])
        mirror = np.array([[1.25,.25,.71],[1.22,.28,.74]])
        sash = np.array([[.76,-.55,1.],[.76,.3,.99]])
        for sign in ([1.,1.,1.],[-1.,1.,1.]):
            self.assertIs(upper_frame(pane*sign,np.vstack((sill,mirror))*sign),False)
            self.assertIs(upper_frame(pane*sign,np.vstack((sill,sash))*sign),True)
            self.assertIsNone(upper_frame(pane*sign,sash*sign))
            self.assertIsNone(upper_frame(pane*sign,-sill*sign))

    def test_regeneration_replaces_only_a_recognised_edge_mode(self):
        full = rebuild(self.template, self.points, self.faces,framed=False)
        self.assertEqual(full[96:98], b"\x01\0")
        verify(full,self.points,self.faces)
        held = rebuild(full,self.points,self.faces,framed=True)
        self.assertEqual(held[96:98], b"\0\0")
        self.assertEqual(full[:76],held[:76])
        self.assertFalse(np.array_equal(unpack(full),unpack(held)))
        original = bytearray(self.template)
        original[96] = 9
        self.assertEqual(rebuild(original,self.points,self.faces,framed=False)[96],9)

    def test_packed_drawable_topology_across_meshlet_boundaries(self):
        points = np.column_stack((np.arange(261),np.zeros(261),np.arange(261)%2))
        ix = np.array([[a+2,a,a+1]for a in range(259)])
        encoded = encode_meshlets(points,ix.ravel(),joint_width=2)
        np.testing.assert_array_equal(decode_triangles(encoded,261),ix)
        for field in (0,4,8,12,13,16,18,63):
            data = bytearray(encoded)
            data[field] ^= 0x04
            with self.subTest(field=field),self.assertRaises(ValueError):
                decode_triangles(data,len(points))

    def test_local_contact_rotation_and_translation_reconstruct_the_same_surface(self):
        f = SimpleNamespace(v=bytearray(b"\x55"*400),ptr=lambda offset:80)
        at = 80+2*80
        struct.pack_into("<4f",f.v,at,0,0,0,-1)
        before = bytes(f.v)
        parent = np.array([[0.,1.,0.,0.],[-1.,0.,0.,0.],[0.,0.,1.,0.],[1.,2.,3.,1.]])
        goal = np.array([[0.,0.,1.],[0.,1.,0.],[-1.,0.,0.],[.63,-.52,1.23]])
        _write_child_frame(f,2,parent,goal)
        np.testing.assert_allclose(_child_frame(f,2,parent),goal,atol=2.e-6)
        self.assertEqual(f.v[:at],before[:at])
        self.assertEqual(f.v[at+28:],before[at+28:])
        self.assertLess(struct.unpack_from("<f",f.v,at+12)[0],0.)
        with self.assertRaises(ValueError):
            _write_child_frame(f,2,parent,goal*2)
