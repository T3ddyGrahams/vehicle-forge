"""An integrated mirror must not become the thickness of a door."""
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
import door_contact as dc


class DoorSection(unittest.TestCase):
    def setUp(self):
        self.skin = np.array([[-.9,-.6,.15],[-.7,-.5,.15],[-.91,.56,.25],
                              [-.68,.54,.69],[-.85,-.54,.8]])
        self.mirror = np.array([[-1.16,.41,.83],[-1.15,.42,.90]])
        self.frame = np.array([[-.58,-.52,1.22],[-.62,.24,1.19]])
        self.points = np.concatenate((self.skin,self.mirror,self.frame))
        self.sheet = np.array([[-.81,-.55,.8],[-.59,.48,1.2]])
        self.contact = np.array([[-.9,-.5,.13],[-.67,.61,.88]])
        self.framed = np.array([[-.9,-.5,.13],[-.60,.61,1.23]])

    def test_inferred_door_respects_regulator_and_native_frame(self):
        for direction in (1,-1):
            reflection = [direction,1,1]
            for native,expected in [(self.contact, [[-.91,-.6,.15],[-.68,.56,.88]]),
                                    (self.framed, [[-.91,-.6,.15],[-.58,.56,1.22]])]:
                def reflect(x):
                    x = np.asarray(x)*reflection
                    return np.array([x.min(0),x.max(0)])
                result = dc.lower_shell(self.points*reflection,reflect(self.sheet),
                                        reflect(native),reflect(self.sheet))
                np.testing.assert_allclose(result, reflect(expected))

    def test_no_assumption_from_a_handle_or_misaligned_pane(self):
        for pts,glass in ((self.mirror,self.sheet),(self.points,self.sheet+[0,0,1.1]),
                          (self.points,self.sheet-[0,0,1.1]),
                          (self.points,np.tile(self.sheet[0],(2,1))),
                          (np.concatenate((self.skin[:2],self.frame)),self.sheet)):
            self.assertIsNone(dc.lower_shell(pts,glass,self.contact,self.sheet))

    def test_limit_only_the_free_edge_relative_to_the_final_hinge(self):
        old = np.array([-.8,.57,.46])
        new = np.array([-.85,.62,.44])
        visual = self.contact.copy()
        visual[0,1] -= .16
        expected = visual.copy()
        expected[0,1] = -.45
        for sign in (-1,1):
            reflect = np.array([1.,sign,1.])
            def bounds(x):
                pair = x*reflect
                return np.array([pair.min(0), pair.max(0)])
            result = dc.limit_sweep(bounds(visual),bounds(self.contact),old*reflect,new*reflect)
            np.testing.assert_allclose(result,bounds(expected))
        # A shorter skin or an ambiguous centre-mounted hinge stays intact.
        shorter = self.contact.copy()
        shorter[0,1] += .2
        np.testing.assert_array_equal(dc.limit_sweep(shorter,self.contact,old,new),shorter)
        centre = self.contact.mean(0)
        np.testing.assert_array_equal(dc.limit_sweep(visual,self.contact,centre,new),visual)

    def test_only_the_corresponding_moving_pane_may_limit_the_fallback(self):
        visual = np.array([self.points.min(0),self.points.max(0)])
        door = "door_dside_f"
        child = "window_lf"
        for parent,mover,expect in [(door,True,True),(door,False,False),("chassis",True,False)]:
            rig = Rig(targets={door:visual.copy(),child:self.sheet.copy()},
                      positions={door:[-.8,.57,.4]},
                      details={"door_left":{"joint":door,"anchor":door},
                               child:{"anchor":child+"_mover" if mover else child}},
                      contact_panes={child:self.sheet.copy()})
            groups = {door:{"children":[0]},child:{"children":[1],"parent":parent}}
            data = (None,None,[None,None],[0,20],groups)
            class Fragment:
                v = {16:4,36:4}
            with patch("physics_pose._physical_parts",return_value=data), \
                 patch("physics_pose._box",side_effect=[self.contact,self.sheet]), \
                 patch("physics_pose._world_box",side_effect=lambda box,frame:box):
                dc.fit(Fragment(),[{"name":door,"pivot":[-.8,.55,.4]}],rig,{"door_left":self.points})
            self.assertEqual("collision" in rig.details["door_left"],expect)
            self.assertAlmostEqual(rig.targets[door][0,0],-.91 if expect else -1.16)
            np.testing.assert_array_equal(rig.targets[child],self.sheet)
            np.testing.assert_array_equal(rig.contact_panes[child],self.sheet)
