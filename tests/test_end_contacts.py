"""Peripheral hulls have to follow the closing edge, even on a front boot."""
import unittest

import numpy as np

from end_contacts import offsets


def box(y0,y1):
    return np.array([[-.7,y0,.12],[.7,y1,.73]])


class PeripheralContacts(unittest.TestCase):
    def plan(self,sign=1,manual=(),panel=True):
        parents = {"boot":"chassis", "boot_latch":"boot","boot_lock":"chassis",
                   "boot_breakin":"boot","cargo_volume":"chassis","body_storage":"chassis",
                   "plate_r":"boot", "plate_f":"bumper_f", "platelight1":"boot",
                   "platelight1_glass":"platelight1", "headlight_l":"chassis"}
        def linked(a,b):
            return box(*sorted([sign*a,sign*b]))
        return offsets(dict.fromkeys(parents),parents,
                       {"boot":linked(-2.2,-1.15),"cargo_volume":linked(-2,-1.4)},
                       box(-2.4,2.4),linked(-2.25,2.4),
                       {"boot":linked(-2.06,-1.38)} if panel else {},manual)

    def test_inset_follows_actual_edge_for_both_opening_directions(self):
        for sign in (-1,1):
            adjustments = self.plan(sign)
            self.assertEqual(set(adjustments),{"plate_r","platelight1","boot_latch","boot_lock",
                                               "boot_breakin","body_storage","cargo_volume"})
            for value in adjustments.values():
                self.assertAlmostEqual(value,.14*sign)
            self.assertFalse(self.plan(sign,manual={"boot"}))
            self.assertAlmostEqual(self.plan(sign,panel=False)["cargo_volume"],.15*sign)

    def test_pipe_children_share_one_correction_but_engine_and_cabin_stay_put(self):
        parents = {"exhaust_pipe_break":"engine","exhaust_pipe_left":"exhaust_pipe_break",
                   "exhaust_pipe_right":"exhaust_pipe_break","exhaust_midsec":"engine",
                   "exhaust_pipe_break_2":"engine", "wheel_lr":"chassis"}
        contacts = {key:box(-2.42,-.8) for key in parents}
        contacts["exhaust_pipe_break_2"] = box(-2.27,.20)
        contacts["exhaust_pipe_left"] = box(-2.5,-1.25)
        def plan(start):
            return offsets(dict.fromkeys(parents),parents,contacts,box(-2.5,2.5),box(start,2.5),{},set())
        self.assertEqual(plan(-2.25),{"exhaust_pipe_break":.25})
        self.assertFalse(plan(-2.5))
        self.assertFalse(plan(-1.3))

    def test_longer_body_does_not_drag_stowage_or_extend_exhaust(self):
        parents = {"body_storage":"chassis","cargo_volume":"chassis",
                   "exhaust_pipe_break":"engine"}
        contacts = {"boot":box(-2.20,-1.39),"cargo_volume":box(-2.10,-1.40),
                    "exhaust_pipe_break":box(-2.21,-.8)}
        self.assertFalse(offsets(dict.fromkeys(parents),parents,contacts,box(-2.23,2.3),
                                 box(-2.6,2.6),{"boot":box(-2.39,-1.2)},()))

    def trim(self, contacts, *, parents=None, positions=(), chassis=None, controls=None, skip=(), rotated=()):
        from types import SimpleNamespace
        from unittest.mock import patch
        from end_contacts import fit
        native = box(-2.6, 2.45)
        names = ["chassis", *(parents or {}).values(), *contacts]
        names = list(dict.fromkeys(names))
        skeleton = [dict(name=name, parent=names.index((parents or {}).get(name, "chassis")) if i else None,
                         pivot=[0., 0., 0.]) for i, name in enumerate(names)]
        frames = np.tile(np.eye(4)[:, :3], (len(contacts), 1, 1))
        data = bytearray(len(contacts) + 16)
        groups = {}
        for i, name in enumerate(contacts):
            if name in rotated:
                frames[i, :2, :2] = np.array([[.8, .6], [-.6, .8]])
            data[i+16] = 8 if name in skip else 4
            groups[name] = dict(children=[i])
        parts = None, native, frames, list(range(len(contacts))), groups
        targets = {"chassis": box(-2.4, 2.25) if chassis is None else chassis}
        rig = SimpleNamespace(positions=dict.fromkeys(positions), targets=targets, joints={}, details={})
        with patch("physics_pose._physical_parts", return_value=parts), \
                patch("physics_pose._box", side_effect=lambda f, shape: list(contacts.values())[shape]):
            fit(SimpleNamespace(v=data), skeleton, rig, controls or {})
        self.assertEqual(rig.positions, dict.fromkeys(positions))
        targets.pop("chassis")
        return targets

    def test_only_overhangs_outside_the_entire_import_are_fitted(self):
        contacts = dict(plate_f=box(2.35, 2.36), wing_lf=box(.7, 2.40),
                        wing=box(-2.53, -1.96), spoiler=box(-2.45, -2.01))
        targets = self.trim(contacts, parents={"wing":"active_aero"})
        self.assertEqual(set(targets), set(contacts))
        np.testing.assert_allclose(targets["plate_f"], box(2.24, 2.25))
        np.testing.assert_allclose(targets["wing_lf"], box(.7, 2.25))
        np.testing.assert_allclose(targets["wing"], box(-2.4, -1.96))
        np.testing.assert_allclose(targets["spoiler"], box(-2.4, -2.01))
        self.assertFalse(self.trim(contacts, chassis=box(-2.55, 2.44)))

    def test_no_second_fit_under_a_moved_or_manually_sized_parent(self):
        contacts = dict(plate_r=box(-2.51, -2.50), splitter_f=box(1.7, 2.4))
        parents = {"plate_r":"bumper_r", "splitter_f":"bumper_f"}
        self.assertFalse(self.trim(contacts, parents=parents, positions=("bumper_f","bumper_r")))
        self.assertFalse(self.trim(contacts, controls={"colliders":{"chassis":123}}))
        self.assertFalse(self.trim(contacts, positions=tuple(contacts)))

    def test_never_refit_unrelated_invalid_or_ambiguous_contacts(self):
        contacts = dict(wheel_lf=box(1., 2.36), engine=box(1.1, 2.4), wing=box(-2.5, .2),
                        plate_f=box(2.41, 2.42), spoiler=box(-2.5, -2.41),
                        wing_rf=box(.72, 2.36), splitter_f=box(1.65, 2.39))
        self.assertFalse(self.trim(contacts, rotated={"wing_rf"}, skip={"plate_f"},
                                   parents={"splitter_f":"splitter_f"}))
        self.assertFalse(self.trim({"wing_lf":box(.75, 2.4)}, chassis=box(-1., 1.)))
