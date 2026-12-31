"""Shared occupant math and real inspector gestures, with no game dependency."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from seat_layout import pose, resolve
from seat_pose import Body, Rim, seated
from seat_clearance import inspect, _intersection
from project_sections import Page


class PoseTests(unittest.TestCase):
    def test_geometry_tracks_non_uniform_native_fit(self):
        def simulate(units):
            rim=Rim(units*np.array([-.38,.392,-.45]), np.array([0.,.32,.93]),.173)
            return seated(units*np.array([-.38,0.,0.]),0.,units,Body(),driver=True,rim=rim)
        u=np.array([.6,.01,2.4])
        first=simulate(u)
        second=simulate(np.ones(3))
        for key in first.joints:
            np.testing.assert_allclose(first.joints[key]/u,second.joints[key],atol=1.e-7)
        for side in "LR":
            np.testing.assert_allclose(first.joints["SKEL_"+side+"_Grip"],first.contact[side])
        np.testing.assert_allclose(first.eye/u,second.eye)
        self.assertAlmostEqual(first.reach["foot"],0.)

    def test_no_stretch_when_steering_centre_is_too_far(self):
        for height in (1.4,1.75,2.1):
            rim=Rim(np.array([.04,.5,-2.]),np.array([0.,0.,1.]),.2)
            result=seated(np.zeros(3),0.,1.,Body(height=height),driver=True,rim=rim)
            def distance(a,b):
                return np.linalg.norm(result.joints["SKEL_R_"+a]-result.joints["SKEL_R_"+b])
            self.assertGreater(result.reach["R"],.8)
            self.assertAlmostEqual(distance("UpperArm","Forearm"),height/1.75*.298)
            self.assertAlmostEqual(distance("Forearm","Hand"),height/1.75*.261)
            self.assertAlmostEqual(distance("Thigh","Calf"),height/1.75*.416)
            self.assertAlmostEqual(distance("Calf","Foot"),height/1.75*.421)

    def test_markers_change_sides_without_model_rules(self):
        markers={"seat_dside_r":[.4,.05,1],"seat_pside_r":[-.37,.06,1.],
                 "seat_dside_f":[.39,0.,0.]}
        info={"bounds":[[-1.,-.6,-2.],[1.,1.,2.]],"seat_markers":markers}
        cfg={"steering_target":[.36,.41,-.5],"seat_preview":{"right":{"position":[.39,0.,0.]}}}
        with patch("seat_group.steering_component",return_value=None):
            layout=resolve({},None,cfg,info,np.ones(3))
        self.assertEqual(layout.driver,"right")
        self.assertEqual(layout.labels()["right"],"Driver")
        self.assertLess(layout.locations["rear_left"][0],0.)
        self.assertGreater(layout.locations["rear_right"][0],0.)
        self.assertIsNone(pose(layout,"left",cfg,1.,Body()))
        self.assertTrue(pose(layout,"right",cfg,1.,Body()).driver)
        self.assertFalse(pose(layout,"rear_right",cfg,1.,Body()).driver)

    def test_complete_capture_owns_body_and_partial_trace_is_labelled(self):
        base=seated(np.zeros(3),0.,1.,Body())
        known=seated(np.zeros(3),12.,1.,Body(height=2.),reference=base.joints,origin="Recorded pose")
        self.assertEqual(known.origin,"Recorded pose")
        for key in base.joints:np.testing.assert_allclose(base.joints[key],known.joints[key])
        partial=seated(np.zeros(3),0.,1.,Body(),reference={"SKEL_Pelvis":np.zeros(3)},origin="Recorded pose")
        self.assertEqual(partial.origin,"Estimated")
        self.assertIn("SKEL_Neck_1",partial.joints)

    def test_foot_choice_moves_only_the_active_leg(self):
        def foot(pedal):
            return seated(np.zeros(3),0.,1.,Body(pedal=pedal),driver=True).joints
        a,b=foot("accelerator"),foot("brake")
        self.assertGreater(a["SKEL_R_Toe0"][0],b["SKEL_R_Toe0"][0])
        for k in ("SKEL_L_Foot","SKEL_Head","SKEL_L_Hand","SKEL_R_Grip"):
            np.testing.assert_allclose(a[k],b[k])

    def test_explicit_rear_adjustment_needs_a_matching_mount_and_preserves_input(self):
        from seat_layout import checked_rear
        from occupant_fit import AXES
        from types import SimpleNamespace
        cfg={"cabin":{"mode":"auto","brake":[.4,.2,.3]}}
        layout=SimpleNamespace(locations={"rear_left":[-.4,.13,.8]},roles={"rear_left":"rear_right"})
        def accept(doc,data,updated,ref):
            return {"mounts":{"seat_pside_r":updated["cabin"]["rear_right"]}}
        placement=np.diag([1.2,.9,1.05,1.])
        placement[:3,3]=[-.02,.16,.03]
        def save():
            return checked_rear(layout,"rear_left",cfg,{},b"",{},placement)
        with patch("occupant_pipeline.prepare",return_value={"mounts":{}}):
            with self.assertRaises(ValueError):save()
        with patch("occupant_pipeline.prepare",side_effect=accept):
            changed=save()
            np.testing.assert_allclose(changed["cabin"]["rear_right"],AXES@[-.5,.277,.87])
        self.assertNotIn("rear_right",cfg["cabin"])
        self.assertEqual(changed["cabin"]["brake"],cfg["cabin"]["brake"])

    def test_sloped_door_needs_a_body_header_and_sill_on_the_same_side(self):
        from seat_clearance import door_group
        doc={"nodes":[{"name":"aperture", "children":[1]}, {"name":"door glass"},{}]}
        doors=door_group(doc,[(1,0),(2,0),(2,1)],"left",{"articulation":{"parts":{"door_left":"aperture"}}})
        self.assertEqual(doors,{0})
        base=seated(np.array([-.35,0.,0.]),0.,1.,Body())
        def part(v):return (0,0,np.array(v),None,np.array([0,1,2,2,3,0]))
        door=part([[-.65,.71,-.1],[-.65,.71,.1],[-.93,-.33,.1],[-.93,-.33,-.1]])
        header=part([[-.64,.72,-.3],[-.64,.72,.3],[-.52,.72,.3],[-.52,.72,-.3]])
        sill=part([[-.96,-.3,-.4],[-.96,-.3,.4],[-.84,-.3,.4],[-.84,-.3,-.4]])
        def read(parts,side="left"):
            return inspect(parts,np.zeros(3),np.eye(3),np.ones(3),base,side,doors)
        for group in ([door],[door,sill],[door,header]):
            self.assertNotIn("Opening",read(group))
        full=[door,sill,header]
        check=read(full)
        self.assertAlmostEqual(check["Opening"].gap,1.02)
        self.assertAlmostEqual(check["Entry"].gap,.72-base.crown[1])
        self.assertNotIn("Entry",read(full,"right"))

    def test_headroom_intersects_real_triangles_in_both_windings(self):
        units=np.array([.025,.98,1.02])
        mid=np.array([.2,.1,.7])
        basis=np.array([[0.,0.,2.],[0.,2.,0.],[-2.,0.,0.]])
        q=seated(np.zeros(3),0.,units,Body())
        self.assertFalse(inspect([],mid,basis,units,q,"left"))
        for height in (-.01,.071):
            tri=q.crown+units*np.array([[-.2,height,-.2],[0.,height,.2],[.2,height,-.2]])
            for ix in ((0,1,2),(2,1,0)):
                world=(tri-mid)@basis
                result=inspect([(0,0,world,None,np.array(ix))],mid,basis,units,q,"left")
                self.assertAlmostEqual(result["Headroom"].gap,height,places=6)
        self.assertTrue(np.isinf(_intersection(np.zeros((1,3,3)),np.zeros(3),0,1)))


class SeatEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        import main
        with patch("main.runners.detect"):
            self.host=main.Studio()
        self.host.setAttribute(Qt.WA_DontShowOnScreen)
        for func in ("offline_passenger.load","offline_passenger.load_driver"):
            context=patch(func,return_value=None)
            context.start()
            self.addCleanup(context.stop)
        for func in ("occupant_pose.current","occupant_pose.cached"):
            context=patch(func,side_effect=ValueError("No matching capture"))
            context.start()
            self.addCleanup(context.stop)
        self.host.open(Path(__file__).resolve().parents[1]/"examples/kiri86/kiri86.vehicle")
        self.cfg=self.host.p["config"]
        self.cfg["seat_preview"]={name:dict(position=[x,.45,0.],yaw=0,confidence="Automatic joint")
                                  for name,x in (("left",-.37),("right",.37))}
        self.host.load_seats()
        self.host.navigate(Page.INTERIOR)
        self.v=self.host.view
        self.panel=self.host.seats_panel

    def tearDown(self):
        self.host.hide()
        self.host.deleteLater()
        self.app.processEvents()

    def test_projection_and_proportions_are_temporary(self):
        v,s=self.v,self.panel
        original=deepcopy(self.cfg)
        self.assertEqual(len(v.cabin_figures),1)
        s.tab.setCurrentIndex(1)
        s.values["height"].field.setValue(192)
        s.seat.setCurrentIndex(1)
        self.assertEqual(len(v.cabin_figures),2)
        self.assertEqual(s.values["height"].field.value(),175)
        s.visible.click()
        self.assertEqual(len(v.cabin_figures),1)
        s.style.setCurrentIndex(2)
        self.assertFalse(v.cabin_figures)
        self.assertGreater(len(v.cabin_lines),0)
        s.camera.setCurrentIndex(2)
        self.assertEqual(v.cabin_camera.mode,"eye")
        self.assertEqual(self.cfg,original)
        self.host.navigate(Page.OVERVIEW)
        self.assertIsNone(v.cabin_camera)
        self.assertFalse(v.cabin_figures)
        self.assertTrue(v.cabin_handles)

    def test_handles_and_project_change_clear_the_correct_state(self):
        v,s=self.v,self.panel
        s.handles.click()
        self.assertTrue(v.cabin_handles)
        self.assertLessEqual(set(v._active_targets()),{"left","right","steering"})
        self.assertIn("left",v._active_targets())
        self.assertIn("lf",v.targets)
        s.trials["rear_left"]=np.ones(3)
        s.clear_document()
        self.assertIsNone(s.selected)
        self.assertIsNone(s.ref)
        self.assertIsNone(s.frame)
        self.assertFalse(s.trials)
        self.assertIs(v._active_targets(),v.targets)
        self.assertFalse(s.models)

    def test_seat_motion_is_one_undo_and_keeps_source_confidence(self):
        v,s=self.v,self.panel
        before=deepcopy(self.cfg["seat_preview"])
        key=s.side
        count=len(self.host.edits)
        ctl=s.axes[2]
        ctl.slider.setSliderDown(True)
        for val in (5,10,20):ctl.field.setValue(val)
        ctl.slider.setSliderDown(False)
        self.assertEqual(len(self.host.edits),count+1)
        self.assertAlmostEqual(v.read_value()[2],-.02*v.seat_units[2])
        self.assertEqual(self.cfg["seat_preview"][key]["confidence"],"Manual")
        v.history(False)
        self.assertEqual(self.cfg["seat_preview"],before)
        v.history(True)
        self.assertAlmostEqual(v.read_value()[2],-.02*v.seat_units[2])
        v.history(False)
        self.assertEqual(ctl.field.value(),0)
        self.assertEqual(self.cfg["seat_preview"],before)
