"""An inset on native glass must not become a sawtooth along the source rim."""
import os
from pathlib import Path
import struct
import unittest

import numpy as np

from glass_attributes import Pane, transferred


CORNERS = np.array([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]])
CENTRE = np.array([[.5, .5, 0.]])
SHEET = np.vstack((CORNERS, CENTRE))
FAN = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])


def native():
    """The perimeter and the inset share a seam, with opposed sheet normals."""
    inset = .8 * CORNERS + .2 * CENTRE
    xyz = np.vstack((CORNERS, inset, inset, CENTRE))
    ns = np.repeat([[0., 0., 1.]], len(xyz), axis=0)
    data = np.arange(2*len(xyz)*12, dtype="u1").reshape(2, len(xyz), 3, 4)
    for side, code in enumerate((254, 255)):
        data[side, :, 0, 0] = np.where(xyz[:, 0] < .5, 97, 98)
        data[side, 8:12] = data[side, 4:8]
        data[side, :, 1, 3] = side
        data[side, :8, 1, 2] = 0
        data[side, 8:, 1, 2] = code
    return Pane(np.eye(3)[:, :2], np.vstack((xyz, xyz)), np.vstack((ns, -ns)),
                data.reshape(-1, 3, 4))


def streams(pane, xyz, triangles=None, normals=None):
    if normals is None:
        normals = np.repeat([[0., 0., 1.]], len(xyz), axis=0)
    result = transferred(pane, xyz, normals, indices=triangles)
    return np.stack([np.frombuffer(result[slot], "u1").reshape(-1, 4)
                     for slot in (1, 12, 13)], axis=1)


class GlassRegions(unittest.TestCase):
    def test_only_proven_code_changes_on_each_side_even_at_coincident_seams(self):
        pane = native()
        original = pane.attributes.copy()
        xyz = np.vstack((SHEET, SHEET))
        normals = np.repeat([[0., 0., 1.], [0., 0., -1.]], 5, axis=0)
        faces = np.vstack((FAN, FAN[:, ::-1] + 5))
        expected = streams(pane, xyz, normals=normals)
        np.testing.assert_array_equal(expected[:, 1, 2], [0]*4 + [254] + [0]*4 + [255])
        expected[:, 1, 2] = [254]*5 + [255]*5
        for offset in range(3):
            result = streams(pane, xyz, np.roll(faces, offset, axis=1).ravel(), normals)
            np.testing.assert_array_equal(result, expected)
        np.testing.assert_array_equal(pane.attributes, original)

    def test_duplicate_triangle_points_follow_sheet_but_independent_trim_stays(self):
        xyz = np.vstack((SHEET, SHEET[[0, 1, 4]], SHEET[[0, 1]], [.5, .08, 0.]))
        faces = np.vstack((FAN, [5, 6, 7], [8, 9, 10]))
        expected = streams(native(), xyz)
        expected[:8, 1, 2] = 254
        np.testing.assert_array_equal(streams(native(), xyz, faces), expected)

    def test_steep_connected_edge_cannot_create_a_new_transition(self):
        # The extra triangle is flat in the old sample. Filtering its steep
        # corner before finding components would leave the other two changed.
        xyz = np.vstack((SHEET, [.5, .02, 0.]))
        faces = np.vstack((FAN, [1, 0, 5]))
        normals = np.repeat([[0., 0., 1.]], len(xyz), axis=0)
        normals[-1] = [.96, 0., -.28]
        pane = native()
        baseline = streams(pane, xyz, normals=normals)
        self.assertEqual(len(set(baseline[faces[-1], 1, 2])), 1)
        np.testing.assert_array_equal(streams(pane, xyz, faces, normals), baseline)
        # Matching native codes allow a continuous edge to follow its sheet.
        pane.attributes[pane.attributes[:, 1, 2] == 255, 1, 2] = 254
        expected = streams(pane, xyz, normals=normals)
        expected[:, 1, 2] = 254
        np.testing.assert_array_equal(streams(pane, xyz, faces, normals), expected)
        # A true opposite-facing surface cannot be absorbed even then.
        normals[-1] = [0., 0., -1.]
        np.testing.assert_array_equal(streams(pane, xyz, faces, normals),
                                      streams(pane, xyz, normals=normals))

    def test_even_a_wide_ring_does_not_cover_the_centre(self):
        xyz = np.vstack((CORNERS, .2 * CORNERS + .8 * CENTRE))
        faces = []
        for i in range(4):
            j = (i+1) % 4
            faces.extend([[i, j, j+4], [i, j+4, i+4]])
        baseline = streams(native(), xyz)
        self.assertEqual(set(baseline[:, 1, 2]), {0, 254})
        np.testing.assert_array_equal(streams(native(), xyz, faces), baseline)

    def test_no_assumption_for_a_strip_ambiguous_sheet_or_unreferenced_points(self):
        narrow = SHEET * [1., .07, 1.]
        np.testing.assert_array_equal(streams(native(), narrow, FAN), streams(native(), narrow))
        two = np.vstack((SHEET, SHEET))
        np.testing.assert_array_equal(streams(native(), two, np.vstack((FAN, FAN+5))),
                                      streams(native(), two))
        loose = np.vstack((SHEET, SHEET[0]))
        result = streams(native(), loose, FAN)
        np.testing.assert_array_equal(result[:, 1, 2], [254]*5 + [0])
        np.testing.assert_array_equal(streams(native(), SHEET, []), streams(native(), SHEET))

    def test_unmatched_and_nonbinary_native_patterns_preserve_the_original_sample(self):
        for fault in ("position", "other_bytes", "third_code", "inset", "centre", "orientation"):
            with self.subTest(fault=fault):
                pane = native()
                if fault == "position":
                    pane.positions[4:8, 2] = .002
                elif fault == "other_bytes":
                    pane.attributes[4:8, 2, 2] ^= 1
                elif fault == "third_code":
                    pane.attributes[6, 1, 2] = 1
                elif fault == "inset":
                    pane.positions[[4, 8], 0] = 0.
                elif fault == "centre":
                    pane.positions[1] = CENTRE[0]
                else:
                    pane.normals[:] = [0., 0., 1.]
                np.testing.assert_array_equal(streams(pane, SHEET, FAN), streams(pane, SHEET))

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
    def test_drawable_writer_passes_the_source_topology_to_glass_transfer(self):
        from complex_drawable import DrawableWriter
        from glass_attributes import read_attributes
        from reference_fragment import PHYSICAL, ReferenceFragment
        from reference_data import skeleton
        from vehicle_glass import GLASS_SHADER

        f = ReferenceFragment(Path(os.environ["FORGE_TEST_PHOENIX_DIR"])/"phoenix_hi.zft")
        joint = next(b["index"] for b in skeleton(f) if b["name"] == "windscreen_r")
        writer = DrawableWriter(f, 0)
        writer.pane_samples = {joint: native()}
        ns = np.repeat([[0., 0., 1.]], len(SHEET), axis=0)
        geom, _ = writer.geometry(SHEET, ns, {}, FAN.ravel().tolist(), joint, GLASS_SHADER)
        vb = f.ptr(geom+8)
        offset = struct.unpack_from("<Q", f.v, vb+24)[0] - PHYSICAL
        length = 4*struct.unpack_from("<I", f.v, vb+8)[0]
        attributes = read_attributes(f.v, f.p, f.ptr(vb+64), offset, length, len(SHEET))
        np.testing.assert_array_equal(attributes, streams(native(), SHEET, FAN))
