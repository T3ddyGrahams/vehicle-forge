"""Self-contained geometry regressions for Studio's synthetic seat envelope."""
import unittest

import numpy as np

from mannequin_mesh import CROWN_OFFSET, DEFAULT_HEIGHT, EYE_OFFSET, mesh


def seated():
    """Synthetic landmarks in metres. No native model or animation is needed."""
    p = {
        "SKEL_Pelvis": (0., .08, .01),
        "SKEL_Neck_1": (0., .586, .112),
        "SKEL_Head": (0., .723, .065),
    }
    for sign, side in ((-1, "L"), (1, "R")):
        for key, x, y, z in (("UpperArm", .19, .526, .085), ("Forearm", .24, .33, -.123),
                             ("Hand", .178, .446, -.354), ("Grip", .17, .477, -.423),
                             ("Thigh", .096, .073, .005), ("Calf", .129, .151, -.395),
                             ("Foot", .137, -.164, -.658), ("Toe0", .146, -.204, -.812)):
            p[f"SKEL_{side}_{key}"] = (x*sign, y, z)
    return p


class Mannequin(unittest.TestCase):
    def test_closed_surfaces_outward_normals_and_reusable_budget(self):
        for grip in (False, True):
            with self.subTest(grip=grip):
                pos, normal, rgb, tri = mesh(seated(), grip=grip)
                for array in (pos, normal, rgb, tri):
                    self.assertTrue(array.flags.c_contiguous)
                    self.assertEqual(array.shape[1], 3)
                    self.assertTrue(np.isfinite(array).all())
                self.assertEqual(tri.dtype, np.uint32)
                self.assertEqual([x.dtype for x in (pos, normal, rgb)], [np.float32]*3)
                self.assertEqual(pos.shape, normal.shape)
                self.assertEqual(pos.shape, rgb.shape)
                self.assertLess(len(tri), 20000)
                self.assertEqual(len(np.unique(tri)), len(pos))
                self.assertGreater(len(np.unique(rgb, axis=0)), 6)
                self.assertTrue(np.all((rgb >= 0.) & (rgb <= 1.)))
                np.testing.assert_allclose(np.linalg.norm(normal, axis=1), 1., atol=2.e-6)
                points = pos[tri]
                face = np.cross(points[:, 1]-points[:, 0], points[:, 2]-points[:, 0])
                self.assertTrue(np.all((face*normal[tri].mean(axis=1)).sum(axis=1) > 0.))
                # Every directed edge has one and only one opposite neighbour.
                a = tri.astype(np.int64)
                b = np.roll(a, 1, axis=1)
                edges = np.sort((a*len(pos) + b).ravel())
                np.testing.assert_array_equal(edges, np.sort((b*len(pos) + a).ravel()))
                self.assertGreater(np.diff(edges).min(), 0)

    def test_seat_rotation_translation_and_inverse_scale_for_normals(self):
        pose = seated()
        base, directions, rgb, tri = mesh(pose, grip=(True, False))
        yaw = -57.
        c, s = np.cos(np.deg2rad(yaw)), np.sin(np.deg2rad(yaw))
        turn = np.array(((c, 0., s), (0., 1., 0.), (-s, 0., c)))
        units = np.array([43., 28., 65.])
        shift = np.array([.38, .45, .96])
        points = {k: (turn @ p + shift)*units for k, p in pose.items()}
        pos, normal, c2, t2 = mesh(points, yaw=yaw, units=units, grip=(True, False))
        expected = (directions @ turn.T)/units
        expected /= np.linalg.norm(expected, axis=1)[:, None]
        np.testing.assert_allclose(pos/units, base @ turn.T+shift, atol=2.e-6)
        np.testing.assert_allclose(normal, expected, atol=2.e-6)
        np.testing.assert_array_equal(rgb, c2)
        np.testing.assert_array_equal(tri, t2)

    def test_eye_targets_and_head_clearance_follow_the_same_height_and_yaw(self):
        head = np.array([-.31, .75, .355])
        rot = np.array([[0., 0., 1.], [0., 1., 0.], [-1., 0., 0.]])
        for h in (1.52, DEFAULT_HEIGHT, 1.93):
            vertices = mesh({"SKEL_Head": head}, height=h, yaw=90.)[0]
            ratio = h/DEFAULT_HEIGHT
            self.assertAlmostEqual(vertices[:, 1].max(), head[1] + CROWN_OFFSET[1]*ratio, places=6)
            for x in (-.0315, .0315):
                eye = head + rot @ (np.array(EYE_OFFSET) + (x, 0, 0))*ratio
                self.assertLess(np.linalg.norm(vertices-eye, axis=1).min(), 1.e-6)
        narrow = mesh(seated(), width=.85)[0]
        wide = mesh(seated(), width=1.15)[0]
        self.assertGreater(np.ptp(wide[:, 0]), np.ptp(narrow[:, 0]))

    def test_hands_wrap_reference_rim_on_both_sides(self):
        p = seated()
        v, _, _, tri = mesh(p, grip=True)
        a, b = np.array([.069, .031])/np.hypot(.069, .031)
        # Three and nine o'clock on a synthetic 340 mm reference circle.
        # Its tilt follows the supplied grip approach. Check both vertices
        # and centroids so flat facets cannot bridge across the open space.
        points = np.vstack((v, v[tri].mean(axis=1)))
        center = (np.array(p["SKEL_L_Grip"])+p["SKEL_R_Grip"])*.5
        for sign in (-1, 1):
            delta = points[points[:, 0]*sign > 0.] - center
            radial = np.hypot(delta[:, 0], delta @ (0., a, b)) - .17
            depth = delta @ (0., -b, a)
            distance = np.hypot(radial, depth)
            self.assertGreater(distance.min(), .016)
            close = distance < .021
            self.assertTrue(np.any(radial[close] < -.01))
            self.assertTrue(np.any(radial[close] > .01))
            self.assertTrue(np.any(depth[close] > .01))
            self.assertTrue(np.any(depth[close] < -.01))

    def test_one_limb_changes_without_rebuilding_the_opposite_or_the_topology(self):
        p = seated()
        v, _, color, tri = mesh(p, grip=True)
        p["SKEL_L_Grip"] = (-.179, .515, -.391)
        new, _, tint, faces = mesh(p, grip=True)
        self.assertTrue(np.any(np.linalg.norm(new-v, axis=1) > .02))
        np.testing.assert_array_equal(v[v[:, 0] > 0], new[v[:, 0] > 0])
        np.testing.assert_array_equal(color, tint)
        np.testing.assert_array_equal(tri, faces)
        p["SKEL_Spine1"] = (0., .286, .093)
        self.assertGreater(np.linalg.norm(mesh(p, grip=True)[0]-new, axis=1).max(), .02)

    def test_partial_guides_degenerate_axes_and_uncoupled_storage(self):
        for arr in mesh({}):
            self.assertEqual(arr.shape, (0, 3))
        p = seated()
        p["SKEL_L_Hand"] = p["SKEL_L_Forearm"]
        p["SKEL_R_Forearm"] = (.31, .526, .085)
        p["SKEL_L_Toe0"] = p["SKEL_L_Foot"]
        p["SKEL_R_Grip"] = (np.nan, 0., 0.)
        p["SKEL_R_Toe0"] = None
        first = mesh(p, grip=True)
        for data in first:
            self.assertTrue(np.isfinite(data).all())
            data[:] = 0
        for data in mesh(p, grip=True):
            self.assertTrue(np.any(data))
        for args in (dict(units=(1, 0, 1)), dict(width=-1), dict(height=0), dict(yaw=np.inf)):
            with self.assertRaises(ValueError):
                mesh(seated(), **args)
