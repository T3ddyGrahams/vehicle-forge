"""Numerical roof seating and typed outer-face decoding, independent of game assets."""
import struct
import unittest

import numpy as np

from glass_roof import align, triangles


def roof(xs=(-.6, .6), ys=(-.8, .8), height=lambda x, y: .91 + .045*y):
    faces = []
    for x, u in zip(xs, xs[1:]):
        for y, v in zip(ys, ys[1:]):
            a, b, c, d = [(i, j, height(i, j)) for i, j in ((x, y), (u, y), (u, v), (x, v))]
            faces.extend([[a, b, c], [c, d, a]])
    return np.asarray(faces, float)


def pane(y):
    frame = np.eye(4)[:, :3]
    frame[3] = [0., y, 1.]
    box = np.array([[-.51, -.31, -.012], [.51, .31, .012]])
    face = roof((-.5, .5), (-.3, .3), lambda x, y: .004)
    outer = np.concatenate((face, face[:, ::-1] - [0., 0., .008]))
    return outer + frame[3], box, frame


class ContactOwnership(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        self.skeleton = [dict(name=name, parent=parent) for name, parent in
                         [("chassis", None), ("sunroof_f_anim", 0), ("sunroof_f", 1),
                          ("sunroof_r", 0), ("boot", 0)]]
        self.layout = [(b["name"], b["parent"]) for b in self.skeleton]
        self.groups = {n: dict(parent="chassis", children=[i])
                       for n, i in [("sunroof_f", 42), ("sunroof_r", 43)]}
        self.record = bytes(72) + struct.pack("<3H", 1, 1, 0) + bytes(34)
        self.windows = dict.fromkeys((42, 43), self.record)
        self.grid = SimpleNamespace(blocks=np.zeros((2, 8), int))

    def prove(self, record=None):
        from glass_roof import placeholders, shared
        tiers = [placeholders(self.groups, records, self.skeleton, base=i == 0) for i, records in
                 enumerate(({}, self.windows, self.windows if record is None else record))]
        return shared(tiers, self.grid, self.layout)

    def test_only_empty_contacts_with_unanimous_ownership(self):
        self.assertEqual(self.prove(), {"sunroof_f": 42, "sunroof_r": 43})
        self.assertFalse(self.prove({42: self.record}))
        self.assertFalse(self.prove({**self.windows, 43: bytes(72)+struct.pack("<3H", 8, 8, 64)}))
        self.groups["sunroof_r"]["children"] = [42]
        self.assertFalse(self.prove())

    def test_skip_moving_groups_and_independent_damage_regions(self):
        self.grid.blocks[1, 6] = 2
        self.assertFalse(self.prove())
        self.grid.blocks[1, 6] = 0
        self.skeleton[2]["parent"] = 4
        self.assertFalse(self.prove())
        self.skeleton[2]["parent"] = 1
        self.groups["sunroof_r"]["parent"] = "boot"
        self.assertFalse(self.prove())

    def test_opaque_cover_must_not_replace_a_real_glazed_insert(self):
        from glass_roof import seat
        from unittest.mock import patch
        outer, box, frame = pane(.3)
        f = object()
        contact = {"sunroof_f": 0}
        bounds = np.array([[-1., -2., 0.], [1., 2., 1.1]])
        with patch("glass_roof.triangles", return_value=outer), patch("physics_pose._box",return_value=box):
            self.assertIsNotNone(seat(f, [0], [frame], contact, (roof(), None), bounds))
            self.assertIsNone(seat(f, [0], [frame], contact, (roof(), roof()), bounds))
            self.assertIsNotNone(seat(f, [0], [frame], contact, (roof(), roof() + [0., 2., 0.]), bounds))


class RoofFit(unittest.TestCase):
    def setUp(self):
        self.parts = {"sunroof_f": pane(.3), "sunroof_r": pane(-.3)}
        self.solid = roof()
        self.bounds = np.array([[-1., -2., 0.], [1., 2., 1.1]])

    def test_one_rigid_pose_preserves_seam_and_input_frames(self):
        for value in [self.solid, self.bounds, *(a for row in self.parts.values() for a in row)]:
            value.flags.writeable = False
        poses, report = align(self.parts, self.solid, self.bounds)
        self.assertEqual(set(poses), set(self.parts))
        self.assertAlmostEqual(report["verticalShiftMetres"], -.094)
        self.assertAlmostEqual(report["rotationDegrees"], np.degrees(np.arctan(.045)), places=5)
        self.assertLess(report["afterMetres"], .0001)
        self.assertGreater(report["beforeMetres"], .1)
        offsets = []
        moved = {}
        for name, pose in poses.items():
            body, box, frame = self.parts[name]
            np.testing.assert_allclose(pose[:3] @ pose[:3].T, np.eye(3), atol=1.e-10)
            self.assertAlmostEqual(np.linalg.det(pose[:3]), 1.)
            offsets.append(pose[3] - frame[3] @ pose[:3])
            moved[name] = ((body - frame[3]) @ pose[:3] + pose[3], box, pose)
        np.testing.assert_allclose(offsets[0], offsets[1], atol=1.e-10)
        np.testing.assert_allclose(poses["sunroof_f"][:3], poses["sunroof_r"][:3])
        self.assertIsNone(align(moved, self.solid, self.bounds))

    def test_retriangulating_the_skin_and_reordering_the_panels_preserves_the_fit(self):
        other = roof(xs=(-.6, -.37, .1, .2, .6), ys=(-.8, -.38, .11, .13, .8))
        first, _ = align(self.parts, self.solid, self.bounds)
        second, _ = align(dict(reversed(self.parts.items())), other[::-1], self.bounds)
        for key in first:
            np.testing.assert_allclose(first[key], second[key], atol=1.e-10)

    def test_a_pinhole_between_samples_rejects_both_panels(self):
        patch = roof((-.6, .0965, .0966, .6), (-.8, .1041, .1043, .8))
        self.assertIsNotNone(align(self.parts, patch, self.bounds))
        self.assertIsNone(align(self.parts, np.delete(patch, [8, 9], axis=0), self.bounds))

    def test_open_half_separate_skins_and_inverted_or_ambiguous_faces_are_ignored(self):
        for body in (roof(ys=(.01, .8)), np.concatenate((roof(ys=(-.8, -.01)), roof(ys=(.01, .8)))),
                     self.solid[:, ::-1], np.concatenate((self.solid, self.solid - [0., 0., .025])),
                     np.concatenate((self.solid, self.solid[:1])), self.solid[:0]):
            with self.subTest(length=len(body)):
                self.assertIsNone(align(self.parts, body, self.bounds))

    def test_nearby_already_seated_too_distant_and_unfit_curvatures_are_ignored(self):
        for body in (roof(height=lambda x, y: 1.), roof(height=lambda x, y: 1.04),
                     roof(height=lambda x, y: .76),
                     roof(xs=(-.6, 0., .6), height=lambda x, y: .96 - .17*abs(x))):
            self.assertIsNone(align(self.parts, body, self.bounds))

    def test_one_out_of_envelope_box_or_invalid_frame_rejects_all_children(self):
        clip = self.bounds.copy()
        clip[0, 2] = .89
        self.assertIsNone(align(self.parts, self.solid, clip))
        self.assertIsNone(align({"window_lf": pane(0.)}, self.solid, self.bounds))
        self.assertIsNone(align({}, self.solid, self.bounds))
        self.assertIsNone(align(self.parts, np.full((2, 3, 3), np.nan), self.bounds))
        for value in (np.nan, -1., 1.1):
            self.parts["sunroof_f"][2][0, 0] = value
            self.assertIsNone(align(self.parts, self.solid, self.bounds))

    def test_single_static_roof_uses_its_own_oriented_local_frame(self):
        faces, box, frame = pane(0.)
        frame[:3] = np.diag([-1., -1., 1.])
        poses, _ = align({"sunroof_f": (faces, box, frame)}, self.solid, self.bounds)
        self.assertAlmostEqual(poses["sunroof_f"][0, 0], -1.)
        self.assertAlmostEqual(poses["sunroof_f"][3, 2], .906, places=4)


class ReadRoofFaces(unittest.TestCase):
    def setUp(self):
        self.v = bytearray(512)
        self.v[16] = 4
        struct.pack_into("<H", self.v, 132, 3)
        struct.pack_into("<Q", self.v, 136, 320)
        struct.pack_into("<3f", self.v, 144, .5, .5, .5)
        struct.pack_into("<3f", self.v, 160, 1., 0., 0.)
        struct.pack_into("<Q", self.v, 176, 352)
        struct.pack_into("<II", self.v, 208, 3, 1)
        struct.pack_into("<3H", self.v, 324, 1, 2, 0)
        struct.pack_into("<9h", self.v, 352, 0, 0, 0, 2, 0, 0, 0, 2, 0)
        self.frame = np.eye(4)[:, :3]
        self.frame[3] = [0., 0., 2.]

    def ptr(self, field):
        return struct.unpack_from("<Q", self.v, field)[0]

    def test_only_the_external_face_table_is_decoded_in_native_order(self):
        original = bytes(self.v)
        mesh = triangles(self, 0, self.frame)
        np.testing.assert_array_equal(mesh, [[[2., 0., 2.], [1., 1., 2.], [1., 0., 2.]]])
        self.assertEqual(bytes(self.v), original)

    def test_unrelated_bound_bad_count_non_triangle_or_bad_index_is_rejected(self):
        for at, value in ((16, 3), (132, 2), (323, 1), (324, 3)):
            original = self.v[at]
            self.v[at] = value
            self.assertIsNone(triangles(self, 0, self.frame))
            self.v[at] = original
