"""An opening must fit its parent as well as its visible skin."""
import unittest

import numpy as np

from deformation_lattice import Lattice, NONE
from physics_pose import adjusted_grid, _supported_cage


class CoupledCages(unittest.TestCase):
    def setUp(self):
        points = ((np.arange(8)[:,None] >> [2,1,0]) & 1).astype(float)
        # The outer edge of the roof slopes down, as in a hatchback.
        points[3,2] = points[7,2] = .8
        self.local = np.arange(8)[None]
        flap = .2 + .6*points
        blocks = np.full((3,11),NONE,dtype="<u2")
        for i in range(3):
            blocks[i,2:8] = (8,8*i,1,i,int(i != 0),0)
        blocks[1,10],blocks[2,10] = 2,1
        self.grid = Lattice(blocks,np.vstack((points,flap,flap)).astype("<f4"),np.arange(24).reshape(3,8))
        self.grid.bones = np.zeros((2,24),dtype="<u2")
        self.bind = np.stack([np.eye(4)]*2)

    def test_attached_box_stays_on_parent_and_mirrored_block(self):
        before = self.grid.points.copy()
        to = self.bind.copy()
        to[1,3,:3] += [.015,-.03,.095]
        targets = {1: np.array([[.15,.1,.25],[.85,.89,1.08]])}
        limits = {}
        g = adjusted_grid(self.grid,self.bind,to,targets,limits=limits)
        self.assertEqual(g.changed,{1,2})
        np.testing.assert_array_equal(self.grid.points,before)
        self.assertFalse(limits[1]["retainedNative"])
        self.assertGreater(limits[1]["maxAdjustmentMetres"],.1)
        np.testing.assert_array_equal(g.points[:8],before[:8])
        np.testing.assert_array_equal(g.points[8:16],g.points[16:])
        pts = g.points[8:]
        np.testing.assert_allclose(g.decode(g.project(0,pts)),pts,atol=2.e-5)
        self.assertGreater(g.points[:,2][8:].max(),before[8:,2].max())
        np.testing.assert_array_equal(g.indices,self.grid.indices)
        np.testing.assert_array_equal(g.blocks,self.grid.blocks)

    def test_original_shared_and_spring_backed_remain_independent_of_fitting(self):
        self.assertIs(adjusted_grid(self.grid,self.bind,self.bind),self.grid)
        world = self.bind.copy()
        world[1,3,2] += .35
        self.grid.blocks[2,8] = 1
        g = adjusted_grid(self.grid,self.bind,world)
        np.testing.assert_allclose(g.points[8:],self.grid.points[8:]+[0,0,.35],atol=1.e-6)
        self.grid.blocks[2,8] = NONE
        self.grid.points[[8,16]] = self.grid.points[0]
        self.assertIs(adjusted_grid(self.grid,self.bind,world),self.grid)

    def test_supported_translation_and_original_offsets_are_not_projected(self):
        base = self.grid.points[8:16]
        wanted = base+[.005,.003,.008]
        self.assertIs(_supported_cage(self.grid,base,wanted,self.local),wanted)
        outside = base+[0,0,.7]
        desired = outside+[0,.1,0]
        self.assertIs(_supported_cage(self.grid,outside,desired,self.local),desired)

    def test_inversion_or_collapse_retains_the_original_pair(self):
        base = self.grid.points[8:16]
        for request in (base+[2,0,0], base[[4,1,2,3,0,5,6,7]]+[0,0,.2]):
            self.assertIs(_supported_cage(self.grid,base,request,self.local),base)
