"""Mirror emitters may need the door skin's spatial support without changing their contact."""
from itertools import product
import unittest
from unittest.mock import patch

import numpy as np

from deformation_lattice import DamageMap, DamageCheck, Lattice, NONE, RIGID
import lamp_support
import mirror_contacts
import test_lamp_support as sample
import test_mirror_contacts as contacts


class MirrorSupport(unittest.TestCase):
    def setUp(self):
        # The small outboard mirror cell is displaced from the imported strip.
        # The same joint can have original insert samples in a sparse tier only.
        cube = np.array(list(product((-1., 1.), repeat=3)))
        blocks = np.full((3, 11), NONE, dtype="<u2")
        for i in range(3):
            blocks[i, 2:8] = (8, 8*i, 1, i, i, max(i-1, 0))
        grid = Lattice(blocks, np.vstack((cube, cube*.6, cube*.1 + [.8, 0., 0.])),
                       np.arange(24).reshape(3, 8))
        grid.bones = np.full((4, 24), NONE, dtype="<u2")
        grid.bones[1:, :5] = ((1027, 0, 0, 1, 0), (1027, 1, 1, 2, 1), (3, 2, 2, NONE, 2))
        self.damage = DamageMap(grid, {0:0, 1:1, 2:2, 3:2})
        self.layout = [("root", NONE), ("door", 0), ("mirror", 1), ("insert", 2)]
        self.points = np.array([[.46, .22, .02], [.41, .32, .03], [.45, .26, .07]])

    def test_project_only_the_insert_and_keep_stock_leaf_eligible(self):
        damage = self.damage
        ref = contacts.MirrorContacts()
        ref.setUp()
        def leaf():
            return mirror_contacts._leaf("l", "door_dside_f", ref.rig, damage, ref.bones)
        self.assertEqual(leaf(), ("mirror_glass_l", "indicator_lm"))
        stock = damage.regions.copy()
        grid = damage.grid
        snapshots = [x.copy() for x in (grid.bones, grid.blocks, grid.points)]
        self.assertTrue(damage.bind_mirror_support(3, 2, 1))
        self.assertEqual(leaf(), ("mirror_glass_l", "indicator_lm"))
        self.assertEqual(damage.regions, stock)
        self.assertEqual(damage.encode(2, self.points), grid.project(2, self.points).tobytes())
        check = DamageCheck(grid)
        for vertices in (self.points, self.points[1:], self.points[::-1], self.points[:1]):
            raw = damage.encode(3, vertices)
            self.assertEqual(raw, damage.encode(1, vertices))
            check.verify(self.layout, 3, vertices, np.frombuffer(raw, "<u8"))
        self.assertEqual(check.owners, {3:1})
        self.assertTrue(damage.bind_mirror_support(3, 2, 1))
        with self.assertRaisesRegex(ValueError, "changes"):
            check.verify(self.layout, 3, self.points, grid.project(2, self.points).view("<u8").ravel())
        for old, current in zip(snapshots, (grid.bones, grid.blocks, grid.points), strict=True):
            np.testing.assert_array_equal(old, current)
        self.assertEqual(np.frombuffer(damage.encode(3, self.points, wheel=True), "<u2")[0], RIGID|3)

    def test_origins_added_after_initial_stock_scan_and_isolation_between_imports(self):
        d = self.damage
        del d.regions[3]
        self.assertFalse(d.bind_mirror_support(3, 2, 1))
        d.regions.setdefault(3, d.regions[2])
        self.assertTrue(d.bind_mirror_support(3, 2, 1))
        other = DamageMap(d.grid, d.regions)
        self.assertEqual(other.encode(3, self.points), other.encode(2, self.points))
        self.assertFalse(other.bind_mirror_support(3, 2, 1))
        self.assertNotEqual(other.encode(3, self.points), d.encode(3, self.points))

    def test_other_branches_and_inconsistent_springs_keep_original_region(self):
        d = self.damage
        for ids in ((3, 2, 0), (3, 1, 2), (-1, 2, 1), (4, 2, 1)):
            self.assertFalse(d.bind_mirror_support(*ids))
        for override in ({3:1}, {3:RIGID|3}, {2:0}, {1:RIGID|1}, {1:2}, {1:NONE}):
            with patch.dict(d.regions, override):
                self.assertFalse(d.bind_mirror_support(3, 2, 1))
        for attr, row, column in (("bones", 3, 1), ("bones", 3, 2), ("bones", 2, 1),
                                  ("bones", 2, 2), ("blocks", 2, 6), ("blocks", 2, 7),
                                  ("blocks", 1, 6)):
            values = getattr(d.grid, attr)
            old = values[row, column]
            values[row, column] = 0
            self.assertFalse(d.bind_mirror_support(3, 2, 1))
            values[row, column] = old
        self.assertEqual(dict(d.encoding_regions), d.regions)

    def test_final_switch_only_and_planner_reads_the_same_region_as_writer(self):
        # Reuse the indexed-surface fixture. The geometric proof belongs to
        # mirror_contacts and is isolated from this boundary test.
        scene = sample.PanelSupport()
        scene.setUp()
        bones = scene.ref["drawable"]["skeleton"]
        bones[2]["name"], bones[3]["name"] = "holder", "optic"
        scene.rig.selected.clear()
        scene.rig.targets.clear()
        d = self.damage
        def plan(**changes):
            decision = dict(joint="optic", mode="switch", role="side", contact="output")
            decision.update(changes)
            return lamp_support.plan(scene.doc, scene.blob, scene.cfg, scene.ref, scene.rig, d,
                                     scene.mapping, {"piece":decision}, set())
        with patch.object(mirror_contacts, "bind_support", create=True,
                          side_effect=lambda *args: args[5].bind_mirror_support(3,2,1)) as bind:
            for changed in (dict(contact=None), dict(role="indicator"), dict(mode="unlit")):
                plan(**changed)
            bind.assert_not_called()
            self.assertEqual(plan().surfaces["optic"][0], 1)
            bind.assert_called_once()
            self.assertIs(bind.call_args.args[6], scene.mapping)
            self.assertEqual(d.regions[3], 2)
