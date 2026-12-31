"""An unavailable donor insert is never a new breakable pane."""
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from deformation_lattice import DamageMap, RIGID
from donor_sources import TIERS
from import_reference_vehicle import glass_warnings


class FixedDoorGlass(unittest.TestCase):
    def setUp(self):
        self.bones = [
            {"name": name, "parent": parent} for name, parent in
            (("chassis", None), ("door_dside_r", 0), ("window_lr_mover", 1),
             ("window_lr", 2), ("window_lm1", 1), ("windscreen", 0))]
        self.groups = dict(window_lr={"parent": "door_dside_r", "children": [49]},
                           window_lm1={"parent": "door_dside_r", "children": [48]},
                           windscreen={"parent": "chassis", "children": [38]})
        self.real = bytearray(112)
        struct.pack_into("<3H", self.real, 72, 9, 12, 145)
        self.sentinel = bytearray(112)
        struct.pack_into("<3H", self.sentinel, 72, 1, 1, 0)
        self.records = {suffix: dict.fromkeys([38, 49, 48], self.real) for suffix in TIERS}
        del self.records[""][48]
        self.ids = {"": [1, 3], "_hi": [1, 3, 4], "_mid": [1, 3, 4]}
        self.owner = {1: 0, 3: RIGID | 3, 4: 0}

    def damage(self):
        grid = SimpleNamespace(bones=range(len(self.bones)), owner=np.array([35, 40]))
        fragments = []
        for suffix in reversed(TIERS):
            v = bytearray(128)
            struct.pack_into("<Q", v, 80, 1)
            fragments.append((suffix, SimpleNamespace(v=v, draw=0, suffix=suffix),
                              {"drawable": {"skeleton": self.bones}}))

        def samples(f, lod):
            ids = self.ids[f.suffix]
            yield np.array(ids), None, np.array([self.owner[i] for i in ids], dtype="<u8")

        with patch("articulation.read_groups", return_value=self.groups), \
                patch("articulation.read_windows", side_effect=[self.records[s] for s in reversed(TIERS)]), \
                patch("deformation_lattice.Lattice.read", return_value=grid), \
                patch("deformation_lattice.rigid_samples", samples):
            return DamageMap.from_tiers(fragments)

    def test_insert_and_ambiguous_window_have_separate_messages_and_unchanged_bindings(self):
        damage = self.damage()
        self.assertEqual(damage.fixed_without_base, {48: "window_lm1"})
        self.assertEqual(damage.windows, {(49, "window_lr"), (38, "windscreen")})
        writer = SimpleNamespace(damage=damage, window_links=dict(damage.windows), unmatched_windows=[38, 48])
        for tier in ("High", "Medium"):
            fixed, other = glass_warnings(tier, writer)
            self.assertIn("window_lm1", fixed)
            self.assertIn("no separate shatter map in Base LOD", fixed)
            self.assertNotIn("unique", fixed)
            self.assertIn("no unique glass match for windscreen.", other)
        writer.unmatched_windows = []
        self.assertFalse(list(glass_warnings("Base", writer)))

    def test_existing_base_record_or_sentinel_is_not_an_absent_record(self):
        for record in (self.real, self.sentinel):
            self.records[""][48] = record
            self.assertEqual(self.damage().fixed_without_base, {})

    def test_requires_real_high_and_medium_records(self):
        for record in (None, self.sentinel):
            if record is None:
                del self.records["_mid"][48]
            else:
                self.records["_mid"][48] = record
            self.assertEqual(self.damage().fixed_without_base, {})

    def test_requires_unique_group_and_same_direct_parent_as_moving_window(self):
        insert = self.groups["window_lm1"]
        insert["children"].append(50)
        self.assertEqual(self.damage().fixed_without_base, {})
        insert["children"].pop()
        insert["parent"] = "chassis"
        self.assertEqual(self.damage().fixed_without_base, {})
        insert["parent"] = "door_dside_r"
        self.bones[4]["parent"] = 2
        self.assertEqual(self.damage().fixed_without_base, {})
        self.bones[4]["parent"] = 1
        self.bones[2]["parent"] = 0
        self.assertEqual(self.damage().fixed_without_base, {})

    def test_requires_both_near_tiers_to_share_the_actual_door_damage_region(self):
        self.owner[4] = 1
        self.assertEqual(self.damage().fixed_without_base, {})
        self.owner[4] = 0
        self.ids["_hi"].remove(4)
        self.assertEqual(self.damage().fixed_without_base, {})

    def test_unrelated_windows_and_legacy_fallback_keep_their_warning(self):
        writer = SimpleNamespace(damage=SimpleNamespace(fixed_without_base={79: "window_lm1"}),
                                 unmatched_windows=[34, 79])
        warning, = glass_warnings("High", writer)
        self.assertIn("no unique glass match for windscreen, 79.", warning)
        self.assertNotIn("Base", warning)
