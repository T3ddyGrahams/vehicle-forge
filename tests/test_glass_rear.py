"""Restore a rear Base map only on an independently verified fixed contact."""
from copy import deepcopy
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
import quarter_glass as q
from glass_fracture import pack


def record(child):
    raw = bytearray(np.eye(4,dtype="<f4").tobytes()+bytes(48))
    field = pack(np.array([[0,40,0],[0,255,0],[0,40,0]]))
    struct.pack_into("<4sH",raw,64,b"CWGV",child)
    struct.pack_into("<3H",raw,72,3,3,len(field))
    struct.pack_into("<HH",raw,96,0,2)
    return bytes(raw)+field


def bones():
    return [dict(index=0,name="chassis",parent=None),
            dict(index=1,name="bodyshell",parent=0),
            dict(index=2,name="windscreen_r",parent=1)]


def damage():
    return SimpleNamespace(regions={0:0,1:0,2:0},grid=SimpleNamespace(blocks=np.zeros((1,7))),
                           windows={(1,"windscreen")})


class RearEvidence(unittest.TestCase):
    def setUp(self):
        self.bones = bones()
        self.ref = dict(drawable=dict(skeleton=self.bones))
        self.damage = damage()
        self.group = dict(parent="chassis",children=[0],group=1)
        self.tiers = [(s, SimpleNamespace(draw=100, v=i, ptr=lambda _:0), self.ref)
                      for i,s in enumerate(("", "_mid", "_hi"))]
        self.raw = [{1:record(1)}, {1:record(1),0:record(0)}, {1:record(1),0:record(0)}]
        self.points = [np.zeros((4,3)) for _ in self.tiers]

    def slot(self):
        def read_groups(fragment, skeleton):
            return None,None,[0],[0],{"windscreen_r":self.group}
        with patch.object(q,"table_references",return_value=(q.vg.GLASS_FIELD,)), \
             patch.object(q.phys,"_physical_parts",side_effect=read_groups), \
             patch.object(q.vg,"read_windows",side_effect=self.raw.__getitem__), \
             patch("glass_roof.outer_indices",return_value=np.zeros((2,3))), \
             patch.object(q,"word",return_value=4), \
             patch.object(q.phys,"_mesh",side_effect=self.points), \
             patch.object(q,"samples",return_value={2:"skin"}), \
             patch.object(q,"high_directions",return_value={2:np.array([0.,-1.,0.])}):
            return q._rear_slot(self.tiers,self.damage)

    def test_existing_contact_restores_its_own_missing_map(self):
        socket = self.slot()
        self.assertEqual(socket.child,0)
        self.assertIsNone(socket.anchor)
        raw,links,skins = q.templates(self.raw[0],{1:"windscreen"},{},{"windscreen_r":2},
                                      (socket,),base=True)
        self.assertEqual(links[0],"windscreen_r")
        self.assertEqual(raw[0],self.raw[1][0])
        self.assertNotIn(0,self.raw[0])
        self.assertEqual(skins[2],"skin")

    def test_an_unused_joint_or_shared_damage_grid_is_insufficient(self):
        self.assertEqual(q._rear_owner(self.bones,self.damage),2)
        del self.damage.regions[2]
        self.assertIsNone(self.slot())
        self.damage.regions[2] = 0
        self.group["children"] = [0,1]
        self.assertIsNone(self.slot())

    def test_moving_parent_or_dependent_joint_is_excluded(self):
        self.group["parent"] = "boot"
        self.assertIsNone(self.slot())
        self.group["parent"] = "chassis"
        self.bones[1]["name"] = "convertible_roof"
        self.assertIsNone(self.slot())
        self.bones[1]["name"] = "bodyshell"
        self.bones.append(dict(index=3,name="attachment",parent=2))
        self.assertIsNone(self.slot())

    def test_disagreeing_collision_or_missing_map_cannot_be_borrowed(self):
        self.points[-1][0,0] += .02
        self.assertIsNone(self.slot())
        self.points[-1][0,0] = 0
        del self.raw[1][0]
        self.assertIsNone(self.slot())
        self.raw[1][0] = record(0)
        self.raw[0][0] = record(0)
        self.assertIsNone(self.slot())
        self.raw[0].clear()
        self.assertIsNone(self.slot())

    def test_sentinel_is_never_an_independent_window(self):
        bad = bytearray(self.raw[2][0])
        struct.pack_into("<3H",bad,72,1,1,0)
        self.raw[2][0] = bytes(bad)
        self.assertIsNone(self.slot())

    def test_unsupported_configs_never_request_new_references(self):
        rig = Rig(targets={"chassis":np.zeros((2,3))},contact_panes={"windscreen":np.zeros((4,3))})
        for config in ({"retain_donor_windows":True},{"articulation":{"collision":"original"}},
                       {"articulation":{"mode":"manual"}},{"articulation":{"parts":{"trunk":"boot"}}}):
            self.assertIs(q._rear({},None,config,self.ref,None,rig,self.damage,
                                  lambda:self.fail("unexpected read")),rig)

    def test_obstructed_or_out_of_cell_glass_is_ineligible(self):
        slot = self.slot()
        with patch("pane_support._skins",return_value=np.zeros((4,3))), \
             patch("pane_support._error",return_value=np.full(4,.003)):
            with self.assertRaisesRegex(ValueError,"damage cell"):
                q._rear_contact(slot,None,None,self.damage,None,[0],[0],{"windscreen_r":2},{})
        with patch("pane_support._skins",return_value=np.zeros((4,3))), \
             patch("pane_support._error",return_value=np.zeros(4)), \
             patch("glass_roof.triangles",return_value=np.zeros((1,3,3))), \
             patch.object(q,"_hits",return_value=.6):
            self.assertEqual(q._rear_contact(slot,None,None,self.damage,None,[0,1],[0,1],
                                             {"windscreen_r":2},{0:None,1:None}),.6)

    def test_another_panes_movement_cannot_change(self):
        old = Rig(positions={"window_lf":np.array([1.,0.,0.])})
        new = deepcopy(old)
        new.panes[0,0]="windscreen_r"
        new.details["windscreen_r"]=dict(anchor="windscreen_r")
        for table in (new.positions,new.targets,new.contact_panes):
            table["windscreen_r"]=np.zeros(3)
        self.assertTrue(q._rear_only(old,new))
        new.positions["window_lf"][1]=1.
        self.assertFalse(q._rear_only(old,new))
