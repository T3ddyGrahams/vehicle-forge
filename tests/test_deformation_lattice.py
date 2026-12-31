from itertools import product
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from deformation_lattice import DamageCheck, DamageMap, Lattice, RIGID, rigid
from donor_deformation import rigid_samples
from donor_profiles import PINS, TIERS
from reference_data import extract
from reference_fragment import ReferenceFragment


def two_parts():
    # A skewed, non-affine body cell and an independent identical door cell.
    xyz = np.array(list(product((0., 1.), repeat=3)))
    xyz[:, 0] += .2 * xyz[:, 2]
    xyz[7] += [.07, .13, -.09]
    blocks = np.array([[0, 3, 8, 0, 1, 0, 0], [0, 3, 8, 8, 1, 1, 1]], dtype="<u2")
    cells = np.arange(16, dtype="<u2").reshape(2, 8)
    return blocks, np.vstack((xyz, xyz)), cells


class SpatialDamage(unittest.TestCase):
    def setUp(self):
        self.grid = Lattice(*two_parts())
        self.grid.bones = np.zeros((3, 24), dtype="<u2")
        self.layout = [("root", 65535), ("door", 0), ("window", 1)]

    def test_round_trip_skewed_grid_and_component_ownership(self):
        grid = self.grid
        rng = np.random.default_rng(998)
        rows = rng.integers(0, 65536, (5173, 4), dtype="<u2")
        rows[:, 0] = 0
        xyz = grid.decode(rows)
        np.testing.assert_array_equal(grid.project(0, xyz), rows)
        rows[:, 0] = 1
        np.testing.assert_array_equal(grid.project(1, xyz), rows)
        np.testing.assert_array_equal(grid.decode(rows), xyz)
        endpoints = grid.project(1, [[-7, 0, 0], [20, 1., 1.]])
        self.assertEqual(list(endpoints[:, 0]), [1, 1])
        self.assertEqual(list(endpoints[:, 1]), [0, 65535])

    def test_position_and_owner_are_independently_checked(self):
        grid = self.grid
        xyz = np.array([[.4, .3, .7], [.7, .1, .9]])
        damage = DamageMap(grid, {0: 0, 1: 1, 2: RIGID | 2})
        check = DamageCheck(grid)
        for joint in range(3):
            values = np.frombuffer(damage.encode(joint, xyz), "<u8")
            check.verify(self.layout, joint, xyz, values)
            self.assertNotEqual(values[0], values[1])
            with self.assertRaises(ValueError):
                check.verify(self.layout, joint, xyz, values[::-1].copy())
        with self.assertRaisesRegex(ValueError, "unrelated"):
            DamageCheck(grid).verify(self.layout, 0, xyz, np.frombuffer(damage.encode(1, xyz), "<u8"))
        with self.assertRaisesRegex(ValueError, "Mixed rigid"):
            check.verify(self.layout, 1, xyz, rigid(2, xyz).view("<u8"))
        self.assertEqual(damage.report()["rigidVertices"], 2)

    def test_long_body_unsigned_end_stops_are_per_axis_within_the_measured_cage(self):
        blocks, points, cells = two_parts()
        points[:, 1] = points[:, 1]*12 - 6
        grid = Lattice(blocks, points, cells)
        grid.bones = self.grid.bones
        coords = np.array([[.25,-5.7,.1],[.5,5.,.8]])
        before = coords.copy()
        damage = DamageMap(grid,{2:RIGID | 2})
        raw = damage.encode(2,coords)
        rows = np.frombuffer(raw,"<u2").reshape(-1,4)
        np.testing.assert_array_equal(rows[:,2],[0,65535])
        np.testing.assert_array_equal(coords,before)
        values = np.frombuffer(raw,"<u8")
        DamageCheck(grid).verify(self.layout,2,coords,values)
        with self.assertRaises(ValueError):
            DamageCheck(grid).verify(self.layout,2,coords,values[::-1].copy())
        for wrong in ([[5.,0,0]],[[.1,-12,0]]):
            with self.assertRaises(ValueError):
                damage.encode(2,wrong)

    def test_bounded_exterior_and_corrupt_inputs(self):
        blocks, xyz, cells = two_parts()
        cells[1, 0] = 0
        with self.assertRaisesRegex(ValueError, "incompatible"):
            Lattice(blocks, xyz, cells)
        for point in (np.nan, np.inf, -np.inf):
            with self.assertRaises(ValueError):
                self.grid.project(0, [[point, 0, 1.]])
        with self.assertRaises(ValueError):
            rigid(2, [[7., 0, 0]])
        points = np.array([[1.5, .2, .5]])
        damage = DamageMap(self.grid, {1: 1})
        values = np.frombuffer(damage.encode(1, points), "<u8")
        DamageCheck(self.grid).verify(self.layout, 1, points, values)
        self.assertEqual(damage.report()["outside1mm"], 1)
        with self.assertRaisesRegex(ValueError, "matching native"):
            damage.encode(2, points)


@unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
class OriginalDamage(unittest.TestCase):
    def test_verified_regions_and_real_joint_projection(self):
        folder = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])

        def reference(name):
            path = folder / name
            return path, extract(path)

        for donor in PINS:
            if not all((folder / (donor + suffix + ".zft")).is_file() for suffix in TIERS):
                continue
            with self.subTest(donor=donor), patch("reference_data.reference", reference):
                damage = DamageMap.from_stock(donor)
                grid = damage.grid
                anchors = grid.bones[grid.bones[:, 4] != 65535]
                xyz = anchors[:, 8:16].copy().view("<f4")[:, :3]
                for region in np.unique(anchors[:, 2]):
                    mask = anchors[:, 2] == region
                    rows = grid.project(region, xyz[mask])
                    np.testing.assert_array_equal(rows[:, 0], anchors[mask, 4])
                    np.testing.assert_allclose(grid.decode(rows), xyz[mask], rtol=0, atol=3.e-5)
                fragment = ReferenceFragment(folder / (donor + "_hi.zft"))
                ids, x, native = (np.concatenate(items) for items in zip(*rigid_samples(fragment, 0)))
                original = native.view("<u2").reshape(-1, 4)
                for joint in np.unique(ids):
                    mask = ids == joint
                    source = original[mask]
                    actual = np.frombuffer(damage.encode(int(joint), x[mask]), "<u2").reshape(-1, 4)
                    if source[0, 0] >= RIGID:
                        np.testing.assert_allclose(actual, source, atol=1, rtol=0)
                    else:
                        np.testing.assert_array_equal(grid.owner[actual[:, 0]], grid.owner[source[:, 0]])
                        previous = np.linalg.norm(grid.decode(source) - x[mask], axis=1)
                        current = np.linalg.norm(grid.decode(actual) - x[mask], axis=1)
                        self.assertLess(float(np.quantile(current - previous, .999)), .0001)
