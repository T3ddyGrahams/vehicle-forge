"""Cross-tier agreement can restore an orientation, never an attribute or a missing skin."""
import os
from pathlib import Path
import struct
import unittest

import numpy as np

from glass_attributes import Pane, exterior_directions, high_directions, transferred


def sheet():
    triangle = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    positions = np.vstack((triangle, triangle))
    normals = np.repeat([[0., 0., 1.], [0., 0., -1.]], 3, axis=0)
    data = np.arange(6*12, dtype="u1").reshape(6, 3, 4)
    data[:, 1, 3] = [0]*3 + [1]*3
    return Pane(np.eye(3)[:, :2], positions, normals, data)


class GlassDirection(unittest.TestCase):
    def test_inverted_distant_normals_recover_only_the_matching_joint(self):
        high = sheet()
        reduced = sheet()
        reduced.normals[:] *= -1
        reduced.attributes[:, 2, :] = 213
        reference = high_directions({7: high})
        directions = exterior_directions({7: reduced, 8: reduced}, high=reference)
        np.testing.assert_array_equal(directions[7], [0., 0., 1.])
        np.testing.assert_array_equal(directions[8], [0., 0., -1.])
        streams = transferred(reduced, high.positions, high.normals, exterior=directions[7])
        self.assertEqual(streams[12], reduced.attributes[:, 1].tobytes())
        self.assertEqual(streams[13], bytes([213])*24)

    def test_cancelling_normals_and_extra_rim_are_not_evidence_on_their_own(self):
        high = sheet()
        reference = high_directions({7: high})
        reduced = sheet()
        reduced.normals[3:] = reduced.normals[:3]
        self.assertEqual(high_directions({7: reduced}), {})
        self.assertEqual(exterior_directions({7: reduced}), {})
        self.assertIn(7, exterior_directions({7: reduced}, high=reference))
        data = np.concatenate([high.attributes, high.attributes[:1]])
        data[-1, 1, 3] = 4
        rim = Pane(high.axes, np.vstack([high.positions, high.positions[:1]]),
                   np.vstack([high.normals, high.normals[:1]]), data)
        self.assertEqual(high_directions({7: rim}), {})
        self.assertEqual(exterior_directions({7: rim}), {})
        self.assertIn(7, exterior_directions({7: rim}, high=reference))
        data[-1, 1, 3] = 5
        self.assertEqual(exterior_directions({7: rim}, high=reference), {})

    def test_single_skin_or_unreliable_high_cannot_enable_repair(self):
        high = sheet()
        reduced = sheet()
        reduced.attributes[:, 1, 3] = 0
        self.assertEqual(exterior_directions({7: reduced}, high=high_directions({7: high})), {})
        self.assertEqual(high_directions({7: reduced}), {})
        weak = sheet()
        weak.normals[[0, 3]] *= -1
        self.assertEqual(high_directions({7: weak}), {})
        weak = sheet()
        weak.attributes[0, 1, 3] = 2
        self.assertEqual(high_directions({7: weak}), {})

    def test_other_plane_or_uncertain_disagreement_does_not_override_this_level(self):
        near = high_directions({7: sheet()})
        reduced = sheet()
        reduced.normals[3:] = reduced.normals[:3]
        for axes in (np.eye(3)[:, 1:], np.zeros((3, 2))):
            self.assertEqual(exterior_directions({7: reduced._replace(axes=axes)}, high=near), {})
        reduced = sheet()
        reduced.normals[:3] = [.6, 0., -.8]
        reduced.normals[3:] = -reduced.normals[:3]
        self.assertEqual(high_directions({7: reduced}), {})
        directions = exterior_directions({7: reduced}, high=near)
        np.testing.assert_allclose(directions[7], [.6, 0., -.8])

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
    def test_real_second_medium_level_keeps_its_own_streams_and_outer_shatter_face(self):
        from articulation import window_links
        from complex_drawable import DrawableWriter
        from glass_attributes import samples, read_attributes
        from reference_fragment import PHYSICAL, ReferenceFragment
        from reference_data import skeleton
        from vehicle_glass import GLASS_SHADER, opening_score, read_windows

        def lookup(suffix, level):
            f = ReferenceFragment(Path(os.environ["FORGE_TEST_PHOENIX_DIR"])/("phoenix"+suffix+".zft"))
            layout = skeleton(f)
            bones = {b["name"]: b["index"] for b in layout}
            records = read_windows(f.v)
            return f, bones["windscreen_r"], samples(f, level, records, window_links(f, layout), bones)

        _, joint, high = lookup("_hi", 0)
        f, other, medium = lookup("_mid", 1)
        self.assertEqual(joint, other)
        self.assertNotIn(joint, exterior_directions(medium))
        writer = DrawableWriter(f, 0)
        writer.pane_samples = medium
        writer.pane_exteriors = exterior_directions(medium, high=high_directions(high))
        direction = writer.pane_exteriors[joint]
        pane = medium[joint]
        n = np.repeat([direction], 3, axis=0)
        triangle = np.array([[0., 0.], [.2, 0.], [0., .2]]) @ pane.axes.T + pane.positions.mean(axis=0)
        self.assertGreater(opening_score(triangle, n, [0, 1, 2], direction),
                           opening_score(triangle*1.1, -n, [0, 2, 1], direction))
        geom, _ = writer.geometry(np.vstack([triangle]*2), np.vstack([n, -n]), {},
                                  [0, 1, 2, 3, 5, 4], joint, GLASS_SHADER)
        vb = f.ptr(geom+8)
        offset = struct.unpack_from("<Q", f.v, vb+24)[0] - PHYSICAL
        length = 4*struct.unpack_from("<I", f.v, vb+8)[0]
        attributes = read_attributes(f.v, f.p, f.ptr(vb+64), offset, length, 6)
        np.testing.assert_array_equal(attributes[:, 1, 3], [0]*3 + [1]*3)
        self.assertLessEqual(set(map(bytes, attributes)), set(map(bytes, pane.attributes)))
