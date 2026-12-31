"""Private fixtures for the shared glass support solver. No game data required."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from deformation_lattice import Lattice, NONE
from pane_support import SharedFit, expand, _error, _owners, _regular


def fixture(size=.7):
    vertices = ((np.arange(8)[:,None] >> np.array([2,1,0])) & 1) - .5
    main = vertices * size
    panel = vertices * .2
    blocks = np.zeros((3,11), dtype="<u2")
    blocks[:,2] = 8
    blocks[:,3] = 0,8,16
    blocks[:,4] = 1
    blocks[:,5] = 0,1,2
    blocks[:,6] = 0,7,7
    blocks[:,7] = NONE,0,0
    blocks[:,8] = NONE
    blocks[:,10] = NONE,2,1
    grid = Lattice(blocks, np.concatenate([main,panel,panel]), np.arange(24).reshape(3,8))
    grid.bones = np.empty((0,24), dtype="<u2")
    grid.changed = {1,2}
    return grid


class GlassSupport(unittest.TestCase):
    def test_only_the_needed_face_of_both_copies_moves(self):
        for axis in range(3):
            for sign in (-1,1):
                for region in (1,2):
                    with self.subTest(axis=axis, sign=sign, region=region):
                        grid = fixture()
                        points = np.array([[.03,.04,.05],[-.04,-.05,-.03],[0.,0.,0.]])
                        points[:2,axis] = sign*.125
                        new, notes = expand(grid, {region: points})
                        self.assertEqual(notes[region]["movedCorners"], 4)
                        self.assertAlmostEqual(notes[region]["maxExtensionMetres"], .025, delta=5.e-5)
                        self.assertLess(_error(new,region,points).max(), .0001)
                        np.testing.assert_array_equal(grid.points, fixture().points)
                        np.testing.assert_array_equal(grid.points[:8], new.points[:8])
                        np.testing.assert_array_equal(new.points[8:16], new.points[16:])
                        affected = (grid.points != new.points).any(1)
                        self.assertEqual(affected.sum(), 8)
                        self.assertTrue((sign*grid.points[affected,axis] > 0).all())
                        again, unchanged = expand(new, {region: points})
                        self.assertIs(again,new)
                        self.assertFalse(unchanged)

    def test_require_linked_ownership_and_measured_contact(self):
        grid = fixture()
        damage = SimpleNamespace(grid=grid, regions={8:1,7:1}, windows={(12,"pane")})
        bones = [dict(index=7,name="carrier"),dict(index=8,name="pane")]
        groups = {"pane":dict(parent="carrier", children=[12])}
        with patch("pane_support.read_groups", return_value=groups):
            eligible = lambda: _owners(None,bones,damage,{"pane"})
            self.assertEqual(eligible(), {"pane":(12,1)})
            damage.regions[7] = 2
            self.assertEqual(eligible(), {})
            damage.regions[7] = 1
            groups["pane"]["children"] = [12,13]
            self.assertEqual(eligible(), {})
            groups["pane"]["children"] = [12]
            grid.blocks[1,6] = 4
            self.assertEqual(eligible(), {})

    def test_refuse_unsupported_or_ambiguous_extension(self):
        for case in ("spring","peer","parent","shared","body","both","opposite","corner",
                     "large","inside","bad","empty","shape","unchanged","missing","stale"):
            with self.subTest(case=case):
                grid = fixture(.21 if case=="body" else .7)
                p = np.array([[.01,-.02,.12],[-.01,.02,.12]])
                if case=="spring": grid.blocks[2,8] = 1
                if case=="peer": grid.blocks[2,10] = NONE
                if case=="parent": grid.blocks[2,7] = 1
                if case=="shared": grid.changed.remove(2)
                if case=="opposite": p[1,2] *= -1.
                if case=="corner": p[:,1] = .15
                if case=="large": p[:,2] = .2
                if case=="inside": p[:,2] = .09
                if case=="bad": p[0,2] = np.nan
                if case=="empty": p = p[:0]
                if case=="shape": p = p[:,0]
                if case=="unchanged": grid.changed.clear()
                if case=="missing": grid.blocks[1,10] = NONE
                if case=="stale": grid.points[16,1] += .01
                after, notes = expand(grid,{1:p,2:p} if case=="both" else {1:p})
                self.assertIs(after,grid)
                self.assertFalse(notes)

    def test_detect_negative_and_folded_cells(self):
        grid = fixture()
        normal = grid.points[grid.indices[1]]
        mirror = normal.copy()
        mirror[:,0] *= -1.
        folded = normal.copy()
        folded[-1] = normal[0]
        lo, hi = _regular(np.stack([normal,mirror,folded]))
        self.assertGreater(lo[0],0)
        self.assertLess(hi[1],0)
        self.assertLess(lo[2]*hi[2],0)

    def test_do_not_silently_substitute_a_different_pose(self):
        raw = fixture()
        points = np.array([[.01,-.02,.12],[-.01,.02,.12]])
        solved, report = expand(raw,{1:points})
        fit = SharedFit(raw,solved,{},report)
        actual = fixture()
        np.testing.assert_array_equal(fit.apply(actual,None,{},{},{}).points,solved.points)
        actual.points[8,1] += .001
        with self.assertRaisesRegex(ValueError, "attachment changed"):
            fit.apply(actual,None,{},{},{})
        actual = fixture()
        actual.blocks[2,8] = 1
        with self.assertRaisesRegex(ValueError, "topology"):
            fit.apply(actual,None,{},{},{})
