"""Plane-aware glass contacts using synthetic hulls and optional native fixtures."""
import itertools
from pathlib import Path
import os
import struct
import unittest

import numpy as np

from glass_contact import align, limits
from pane_parts import contact_sheet
from physics_pose import _mesh, _physical_parts, sync
from vehicle_glass import read_windows


def sheet(half_width,half_height,angle):
    return np.array([[x*half_width,y*half_height*np.cos(angle),y*half_height*np.sin(angle)]
                     for x,y in itertools.product((-1,1), repeat=2)])


def plane():
    record=bytearray(112)
    basis=np.diag([40.,40.,1.,1.]).astype("<f4")
    record[:64]=basis.tobytes()
    struct.pack_into("<HH",record,72,48,20)
    return record


class GlassContact(unittest.TestCase):
    def setUp(self):
        points=sheet(.6,.25,0.)
        points[:,2]=.009
        self.hull=np.vstack((points,-points))
        self.box=limits(self.hull)
        self.pose=np.eye(4)[:,:3]
        self.envelope=np.array([[-1,-2,-1],[1,2,1]])

    def fit(self,points):
        return align(plane(),self.hull,self.pose,self.box,points,self.envelope)

    def test_sloped_to_upright_uses_rigid_rotation_and_two_tangent_lengths(self):
        for tilt,offset in ((1.38,[.12,-.55,.2]),(-1.18,[-.04,.84,-.3])):
            sheet_xyz=sheet(.28,.11,tilt)+offset
            old_pose=self.pose.copy()
            box,orientation,initial,error=self.fit(sheet_xyz)
            np.testing.assert_array_equal(self.pose,old_pose)
            self.assertAlmostEqual(np.linalg.det(orientation),1.)
            np.testing.assert_allclose(orientation @ orientation.T,np.eye(3),atol=1.e-6)
            self.assertLess(error,.01)
            self.assertLess(error,initial)
            self.assertTrue((box[1]>box[0]).all())
            self.assertGreater(box[1,2]-box[0,2],0.)
            actual=(box.mean(axis=0) @ orientation + self.pose[3])
            np.testing.assert_allclose(actual,offset,atol=1.e-6)

    def test_already_fitting_or_incompatible_contact_not_replaced(self):
        self.assertIsNone(self.fit(sheet(.6,.25,0.)))
        self.assertIsNone(self.fit(sheet(.8,.3,1.)+[4,0,0]))
        self.assertIsNone(self.fit(np.zeros((10,3))))
        self.assertIsNone(self.fit(np.full((10,3),np.inf)))
        self.pose[:3,:3]*=2.
        self.assertIsNone(self.fit(sheet(.4,.1,1.3)))

    def test_stacked_skin_and_small_lens_do_not_widen_a_sheet(self):
        pane=sheet(.5,.2,.4)
        attachment=np.tile(sheet(.14,.02,.1), (12,1)) + [0,.5,.5]
        for pair in ((pane,attachment),(attachment,pane)):
            faces={j:(3,item)for j,item in enumerate(pair)}
            self.assertIs(contact_sheet(faces),pane)


class FaceContact(unittest.TestCase):
    def make(self, taper=.45, scale=1.15):
        # The two outlines taper in opposite directions, but have the same box.
        grid = np.linspace(0., 1., 13)
        t, v = (axis.ravel() for axis in np.meshgrid(grid, grid))
        points = np.column_stack((-.5+taper*v+t*(1.-taper*v), .5*v-.25, np.zeros(len(t))))
        xy = np.array([[-.5, -.25], [.5, -.25], [.5-taper, .25], [-.5, .25]]) * scale
        outer = np.column_stack((xy, np.full(4, .005)))
        hull = np.vstack((outer, outer-[0., 0., .010]))
        faces = np.array([[0, 1, 2], [0, 2, 3], [6, 5, 4], [7, 6, 4]], dtype="<u2")
        envelope = np.array([[-1., -1., -1.], [1., 1., 1.]])
        return (plane(), hull, np.eye(4)[:, :3], limits(hull), points, envelope), faces

    def assertSame(self, a, b):
        for old, new in zip(a, b, strict=True):
            np.testing.assert_array_equal(old, new)

    def test_taper_changes_only_translation_and_keeps_both_local_hulls_in_register(self):
        args, faces = self.make()
        for value in (*args[1:], faces):
            value.flags.writeable = False
        previous = align(*args)
        self.assertSame(previous, align(*args, faces=None))
        new, rotation, before, after = align(*args, faces=faces)
        old, orientation, fallback, _ = previous
        self.assertAlmostEqual(before, fallback)
        self.assertLess(after, before)
        self.assertGreater(new[0, 0], old[0, 0])
        np.testing.assert_allclose(new[:, 1:], old[:, 1:], atol=1.e-10)
        np.testing.assert_array_equal(orientation, rotation)
        np.testing.assert_allclose(np.ptp(old, axis=0), np.ptp(new, axis=0))
        _, hull, _, box, _, _ = args
        for vertices in (hull, hull*.9):
            def world(target):
                return ((vertices-box[0])*np.ptp(target, axis=0)/np.ptp(box, axis=0)+target[0]) @ rotation
            np.testing.assert_allclose(world(new)-world(old),
                                       np.broadcast_to((new[0]-old[0]) @ rotation, vertices.shape),
                                       atol=1.e-10)

    def test_ordinary_fit_can_slide_up_to_the_envelope_when_orientation_does_not_fit(self):
        args, faces = self.make(0., 1.)
        args[4][:, 2] += .030
        args[5][1, 2] = .020
        self.assertIsNone(align(*args, regular=args[3]))
        box, pose, before, after = align(*args, regular=args[3], faces=faces)
        self.assertGreater(box[0, 2], args[3][0, 2])
        self.assertLess(box[1, 2], args[5][1, 2])
        self.assertLess(after, before)
        np.testing.assert_array_equal(pose, args[2][:3])

    def test_curved_glass_does_not_inflate_a_thin_flat_contact(self):
        args, faces = self.make(0.)
        points = args[4]
        points[:, 2] = .080*(points[:, 0]*2)**2
        old, _, _, _ = align(*args)
        box, _, before, after = align(*args, faces=faces)
        self.assertLess(after, before)
        self.assertLess(box[0, 2], old[0, 2])
        np.testing.assert_allclose(np.ptp(box, axis=0), np.ptp(old, axis=0))

    def test_missing_incomplete_or_unusable_faces_retain_the_original_result(self):
        args, faces = self.make()
        previous = align(*args)
        for invalid in (None, [], faces[:2], faces.ravel(), faces.astype(float),
                        faces.astype(int)-1, faces+1, np.zeros_like(faces)):
            self.assertSame(previous, align(*args, faces=invalid))

    def test_no_refinement_for_mixed_layers_or_an_already_seated_contact(self):
        args, faces = self.make()
        points = args[4]
        mixed = np.vstack((points, points+[0., 0., .025]))
        args = (*args[:4], mixed, args[5])
        self.assertSame(align(*args), align(*args, faces=faces))
        regular, faces = self.make(0.)
        self.assertSame(align(*regular), align(*regular, faces=faces))


@unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
class NativeContact(unittest.TestCase):
    def test_both_hulls_keep_their_indices_and_follow_the_same_plane_in_every_lod(self):
        from reference_fragment import ReferenceFragment
        from reference_data import extract
        from deformation_lattice import Lattice
        from donor_profiles import TIERS
        from articulation import window_links
        from panels import word
        root=Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        grid=Lattice.read(ReferenceFragment(root/"phoenix.zft"))
        checked=0
        for suffix in TIERS:
            path=root/("phoenix"+suffix+".zft")
            bones=extract(path)["drawable"]["skeleton"]
            f=ReferenceFragment(path)
            links=window_links(f,bones)
            ix=next(i for i,n in links.items() if n=="windscreen_r")
            _,bounds,frames,shapes,_=_physical_parts(f,bones)
            sh=shapes[ix]
            count=word(f.v,sh+208,"I")
            raw=[bytes(f.v[f.ptr(sh+field):f.ptr(sh+field)+6*count]) for field in (120,176)]
            original_map=read_windows(f.v)
            old_frame=frames[ix].copy()
            own_bounds=limits(_mesh(f,sh,frames[ix],count,176))
            pts=sheet(.34,.14,1.27)+own_bounds.mean(0)
            target=limits(pts)
            _,res=sync(f,bones,grid,targets={"windscreen_r":target},panes={"windscreen_r":pts})
            self.assertIn("windscreen_r",res["orientedPanes"])
            self.assertEqual(read_windows(f.v),original_map)
            np.testing.assert_array_equal(old_frame[3],frames[ix,3])
            self.assertAlmostEqual(np.linalg.det(frames[ix,:3]),1.,places=5)
            normal=np.array([0,-np.sin(1.27),np.cos(1.27)])
            for before,field in zip(raw,(120,176),strict=True):
                self.assertEqual(before,bytes(f.v[f.ptr(sh+field):f.ptr(sh+field)+6*count]))
                xyz=_mesh(f,sh,frames[ix],count,field)
                self.assertLess(abs((xyz-pts.mean(0))@normal).max(),.06)
            checked+=1
        self.assertEqual(checked,3)
