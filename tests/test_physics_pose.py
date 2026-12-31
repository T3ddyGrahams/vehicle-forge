import os
from pathlib import Path
import unittest

import numpy as np

from collision_fit import read_envelope
from deformation_lattice import Lattice
from donor_profiles import PINS, TIERS
from joint_pose import translate
from physics_pose import (_array, _mesh, _physical_parts, _table, _tree_bounds,
                          _world_box, sync)
from reference_data import extract
from reference_fragment import ReferenceFragment


class BoundsTree(unittest.TestCase):
    def test_preorder_parent_bounds_derived_from_both_children(self):
        nodes = np.zeros((5, 8), "<i2")
        nodes[:, 6:] = [(5, 0), (3, 0), (2, 1), (0, 1), (1, 1)]
        boxes = np.array([[[0, -4, 1], [4, 5, 8]],
                          [[-6, -1, 0], [6, 9, 8]],
                          [[-3, 2, -2], [4, 6, 10]]])
        _tree_bounds(nodes, boxes)
        np.testing.assert_array_equal(nodes[0], [-6, -4, -2, 6, 9, 10, 5, 0])
        np.testing.assert_array_equal(nodes[1], [-3, -4, -2, 4, 6, 10, 3, 0])
        for node, tag in ((0, 4), (1, 2), (2, 0), (4, 3)):
            broken = nodes.copy()
            broken[node, 6] = tag
            with self.assertRaises(ValueError):
                _tree_bounds(broken, boxes)

    def test_projection_of_a_rotated_box_uses_all_corners(self):
        mat = np.eye(4)[:, :3]
        mat[:2, :2] = np.array([[1., 1.], [-1., 1.]]) / np.sqrt(2.)
        box = _world_box(np.array([[-1., -1., -1.], [1., 1., 1.]]), mat)
        np.testing.assert_allclose(box[1], [np.sqrt(2.), np.sqrt(2.), 1.])


@unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
class PhysicalPose(unittest.TestCase):
    def test_components_and_damage_tables_follow_pose_without_moving_shared_cells(self):
        folder = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        for donor in PINS:
            base = folder/(donor + ".zft")
            if not base.is_file():
                continue
            grid = Lattice.read(ReferenceFragment(base))
            levels = []
            for suffix in TIERS:
                with self.subTest(donor=donor, suffix=suffix):
                    path = folder / (donor + suffix + ".zft")
                    f = ReferenceFragment(path)
                    bones = extract(path)["drawable"]["skeleton"]
                    old = bytes(f.v)
                    sync(f, bones, grid)
                    self.assertTrue(bytes(f.v) == old)
                    delta = np.array([.012, .013, .055])
                    names = ("seat_base_lf_mover", "door_droop_dside_f", "bonnet", "steeringwheel")
                    pos = {b["name"]: np.array(b["pivot"]) + delta
                           for b in bones if b["name"].lower() in names}
                    translate(f, bones, pos, allow_child=lambda a, b: True)
                    targets = dict(chassis=np.array([[-.9, -2.3, -.24], [.89, 2.1, .85]]),
                                   door_dside_f=np.array([[-.92, -.45, -.03], [-.65, .53, .58]]))
                    current, report = sync(f, bones, grid, targets=targets)
                    self.assertIn("door_dside_f", report["hullsFitted"])
                    levels.append(read_envelope(f)[1])
                    root, _, transforms, shapes, groups = _physical_parts(f, bones)
                    for name in ("door_dside_f", "seat_back_lf", "steeringwheel", "window_lf"):
                        index, = groups[name]["children"]
                        joint, = [b for b in bones if b["name"] == name]
                        np.testing.assert_allclose(transforms[index, 3], delta+joint["pivot"], atol=5.e-6)
                    tree = f.ptr(root + 0xa0)
                    nodes = _array(f, f.ptr(tree+80), (2*len(shapes)-1, 8), "<i2")
                    expected = nodes.copy()
                    leaves = nodes[nodes[:, 7] == 1]
                    _tree_bounds(expected, leaves[np.argsort(leaves[:, 6]), :6])
                    np.testing.assert_array_equal(nodes, expected)
                    if suffix:
                        continue
                    self.assertGreater(report["collisionVertices"], 0)
                    self.assertLess(report["maxAnchorOutsideMetres"], .00003)
                    actual = Lattice.read(f)
                    np.testing.assert_allclose(actual.points, current.points)
                    for i, block in enumerate(grid.blocks):
                        owner = bones[block[6]]["name"]
                        if owner.startswith("door_") or owner == "chassis":
                            self.assertNotIn(i, current.changed)
                        if owner == "seat_base_lf":
                            self.assertIn(i, current.changed)
                    lattice = f.ptr(0xa0)
                    descriptors = _table(f, lattice, 0x90, 24)
                    child, = groups["door_dside_f"]["children"]
                    row, = descriptors[descriptors[:, 6] == child]
                    count, start = map(int, row[16:18])
                    for field, offset in ((0xa0, 176), (0xb0, 120)):
                        xyz = _mesh(f, shapes[child], transforms[child], count, offset)
                        links = _table(f, lattice, field, 4)[start:start+count]
                        region = int(actual.owner[links[0, 0]])
                        np.testing.assert_array_equal(links, actual.project(region, xyz))
            for level in levels:
                np.testing.assert_allclose(level, levels[0], atol=2.e-6, rtol=0)
