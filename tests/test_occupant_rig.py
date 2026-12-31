import os
from pathlib import Path
import unittest

import numpy as np

from deformation_lattice import Lattice
from donor_profiles import PINS, TIERS
from occupant_pipeline import apply
from occupant_rig import fit, options
from physics_pose import frames, sync
from reference_data import extract
from reference_fragment import ReferenceFragment


class CabinOptions(unittest.TestCase):
    def test_terminal_marker_on_chassis_and_shared_bench(self):
        from occupant_rig import front_joints
        bones = [dict(name=name, index=i, pivot=pivot, parent=parent) for i,(name,parent,pivot) in enumerate((
            ("chassis",None,[0,0,0]), ("Interior",0,[0,0,0]), ("seat_base_lf_mover",1,[0,0,0]),
            ("seat_base_lf",2,[0,0,.1]), ("seat_dside_f",2,[-.4,0.,0.]),
            ("seat_pside_f",2,[.4,0.,0.]), ("seat_dside_r",0,[-.4,-1.,0.]),
            ("seat_pside_r",0,[.4,-1.,0.])))]
        self.assertEqual(front_joints(bones,"right"),(bones[5],))
        self.assertEqual(front_joints(bones,"left"),(bones[4],bones[3]))
        details = dict(track=1.65,wheelbase=2.8,cabin=[[-.8,-1.3,-.4],[.8,1.3,1.]],
                       auxiliaryMarkers={"seat_dside_r":[[-.34,-.88,.2]],
                                         "seat_pside_r":[[.34,-.88,.2]]},warnings=[])
        anchors = fit(bones,{},details,{"left":[0,.02,0],"right":[0,-.02,0]},None,True)
        self.assertEqual(set(anchors),{"seat_dside_r","seat_pside_r"})
        self.assertEqual(anchors["seat_pside_r"],[.34,-.88,.2])
        bones[5]["parent"]=3
        self.assertEqual(front_joints(bones,"right"),(bones[5],))
        self.assertEqual(front_joints(bones,"left"),(bones[4],))
        bones[3]["parent"]=5
        self.assertFalse(front_joints(bones,"right"))
        bones[3].update(parent=0,name="door_dside_f")
        self.assertFalse(front_joints(bones,"right"))
        bones[6]["parent"]=3
        self.assertNotIn("seat_dside_r",fit(bones,{},details,{},None,True))

    def test_invalid_manual_markers(self):
        for cfg in ({"mode": "bad"}, {"mode": "original", "brake": [0., 0., 0.]},
                    {"rear_left": [1., 2.]}, {"accelerator": [0., 0., float("nan")]},
                    {"rear_right": [False, 0, 0]}):
            with self.assertRaises(ValueError):
                options({"cabin": cfg})

    def test_rear_marker_uses_the_matching_leaf_and_checked_row(self):
        bones = [dict(name=name, index=i, pivot=pivot, parent=parent) for i,(name,parent,pivot) in enumerate((
            ("interior",None,[0,0,0]), ("seat_dside_f",0,[-.4,0.,0.]),
            ("seat_dside_r",0,[-.4,-1.,0.]), ("brake_mover",0,[-.4,.7,-.1]), ("brake",3,[-.4,.7,-.1])))]
        rear = [-.33,-.77,.12]
        details = dict(track=1.65,wheelbase=2.8,cabin=[[-.8,-1.3,-.4],[.8,1.3,1.]],
                       auxiliaryMarkers={"seat_dside_r": [rear]},warnings=[])
        anchors = fit(bones,{},details,{},None,True)
        np.testing.assert_allclose(anchors["seat_dside_r"],rear)
        self.assertNotIn("seat_dside_r",fit(bones,{},details,{},None,False))
        for manual in ({"rear_left": [.3,-.95,0.]}, {"rear_right": [.4,-.92,.1]},
                       {"rear_left": [-.4,.1,0.]}, {"brake": [-.5,-.4,.12]}):
            with self.assertRaises(ValueError):
                fit(bones,{"cabin":manual},details,{},None,True)
        pedal = [-.46,.63,-.03]
        np.testing.assert_allclose(fit(bones,{"cabin":{"brake":pedal}},details,{},None,True)["brake_mover"],pedal)

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
    def test_fixed_seat_children_follow_native_rail_motion_and_grip_once_on_all_tiers(self):
        folder = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        for donor in PINS:
            if not (folder / (donor+".zft")).is_file():
                continue
            grid = Lattice.read(ReferenceFragment(folder/(donor+".zft")))
            for suffix in TIERS:
                with self.subTest(donor=donor, suffix=suffix):
                    path = folder / (donor+suffix+".zft")
                    f = ReferenceFragment(path)
                    bones = extract(path)["drawable"]["skeleton"]
                    old = frames(f,bones)
                    ids = {b["name"]: b["index"] for b in bones}
                    driver = np.array([-.021,.04,.055])
                    wheel = np.array([-.01,.047,.061])
                    target = old[ids["steeringwheel"],3,:3]+wheel
                    angle = .06
                    c, s = np.cos(angle), np.sin(angle)
                    turn = np.array([[1.,0,0],[0,c,s],[0,-s,c]])
                    rotation = old[ids["steeringwheel"],:3,:3] @ turn
                    details = dict(track=1.7,wheelbase=2.8,cabin=[[-.8,-1.4,-.5],[.8,1.4,1.]],warnings=[])
                    offsets = dict(left=driver.tolist())
                    mounts = fit(bones,{},details,offsets,target,True)
                    expected = {"seat_back_lf","brake_mover","gas_mover","steer_parent"}
                    if "mod_seat_dside_f_attach" in ids:
                        expected.add("mod_seat_dside_f_attach")
                    self.assertEqual(set(mounts),expected)
                    apply(f,bones,dict(offsets=offsets,limits={},steering=target,rotation=rotation,mounts=mounts))
                    current = frames(f,bones)
                    delta = current[:,3,:3] - old[:,3,:3]
                    for name in expected - {"steer_parent"} | {"seat_base_lf","seat_dside_f"}:
                        np.testing.assert_allclose(delta[ids[name]],driver,atol=1.e-6)
                    for name in ("steer_parent","steeringcolumn","steeringwheel"):
                        np.testing.assert_allclose(delta[ids[name]],wheel,atol=1.e-6)
                    np.testing.assert_allclose(current[ids["steeringwheel"],:3,:3],rotation,atol=1.e-6)
                    # Playing either stock animation must not cancel the
                    # correction. The bind matrices it replaces stay original.
                    for name in ("seat_base_lf_mover","seat_recline_lf_mover",
                                 "seat_pside_f","wheel_lf","wheel_rf","wheel_lr","wheel_rr"):
                        np.testing.assert_array_equal(current[ids[name]],old[ids[name]])
                    _,report = sync(f,bones,grid)
                    if not suffix:
                        self.assertLess(report["maxAnchorOutsideMetres"], .00003)
