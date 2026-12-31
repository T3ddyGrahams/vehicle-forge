"""Passive damage cages follow a parent only under a verified translation."""
import unittest

import numpy as np

from deformation_lattice import Lattice, NONE
from physics_pose import adjusted_grid


class InheritedCages(unittest.TestCase):
    def setUp(self):
        unit = ((np.arange(8)[:, None] >> [2, 1, 0]) & 1).astype(float)
        # Storage order is deliberately different from attachment order.
        # Body -> sprung bumper (2) -> passive blade (1) -> trim (3).
        points = np.vstack([unit, .3 + .4*unit, .2 + .6*unit, .4 + .2*unit])
        blocks = np.full((4, 11), NONE, dtype="<u2")
        bones = np.full((4, 24), NONE, dtype="<u2")
        for i, parent in enumerate((0, 2, 0, 1)):
            blocks[i, 2:8] = 8, 8*i, 1, i, i, parent
            bones[i, 1:4] = parent, parent, i
        blocks[2, 8] = 1
        self.grid = Lattice(blocks, points.astype("<f4"), np.arange(32).reshape(4, 8))
        self.grid.bones = bones
        self.bind = np.stack([np.eye(4)] * 4)
        self.pose = self.bind.copy()
        self.pose[1:, 3, 1] -= .16

    def test_preserves_offsets_attachment_weights_and_child_dimensions(self):
        grid = self.grid
        old = grid.points.copy()
        fitted = adjusted_grid(grid, self.bind, self.pose)
        self.assertEqual(fitted.changed, {1, 2, 3})
        np.testing.assert_array_equal(grid.points, old)
        np.testing.assert_array_equal(fitted.points[:8], old[:8])
        np.testing.assert_allclose(fitted.points[8:], old[8:] - [0., .16, 0.], atol=1e-6)
        np.testing.assert_array_equal(fitted.blocks, grid.blocks)
        np.testing.assert_array_equal(fitted.indices, grid.indices)
        for i, parent in ((1, 2), (3, 1)):
            span = slice(8*i, 8*i+8)
            weights = grid.project(parent, old[span])
            np.testing.assert_allclose(fitted.decode(weights), fitted.points[span], atol=1e-5)

    def test_independent_child_motion_and_explicit_targets_are_not_inherited(self):
        def changed(pose, regions=None):
            return adjusted_grid(self.grid, self.bind, pose, regions).changed

        shifted = self.pose.copy()
        shifted[1, 3, 0] += .005
        self.assertEqual(changed(shifted), {2})
        turned = self.pose.copy()
        turned[1, :2, :2] = [[0., -1.], [1., 0.]]
        self.assertEqual(changed(turned), {2})
        self.assertEqual(changed(self.pose, {1: np.array([[.2]*3, [.75]*3])}), {2})
        self.grid.bones[1, 2] = 0
        self.assertEqual(changed(self.pose), {2})

    def test_unrepresentable_children_and_shared_body_corners_stay_put(self):
        self.grid.points[8, 1] = .12
        self.assertEqual(adjusted_grid(self.grid, self.bind, self.pose).changed, {2})
        self.grid.points[8] = self.grid.points[0]
        self.assertEqual(adjusted_grid(self.grid, self.bind, self.pose).changed, {2})
        self.grid.points[16] = self.grid.points[0]
        self.assertIs(adjusted_grid(self.grid, self.bind, self.pose), self.grid)
