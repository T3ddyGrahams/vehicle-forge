"""Preserve electrical and mechanical independence on imported main-beam lenses."""
import copy
from dataclasses import replace
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from deformation_lattice import RIGID
import headlamp_lenses as lens
import light_circuits as lc
import test_light_circuits as fixtures


def point(name, logical, variant):
    p = fixtures.lamp(name,lc.MAIN_BEAM_KIND,logical=logical)
    raw = bytearray(p.record)
    struct.pack_into("<I",raw,16,variant)
    struct.pack_into("<4f",raw,32,0.,0.,0.,1.)
    return replace(p,record=bytes(raw),variant=variant)


def lamps():
    current,peer,switches,positions,owners = [],[],{},{},{}
    for side,letter in enumerate("lr"):
        low,high = "headlight_"+letter,"headlight_hi_"+letter
        for order,target in enumerate((low,high)):
            function = "beam_"+str(order)+letter
            current.append(point(target,function,10+order))
            peer.append(point(low,function,10+order))
            positions[target] = [-.6 if not side else .6,1.9,.4]
        key = str(side)+":0:0"
        switches[key] = dict(joint=low,requested=low,role="low",channel=1+side,
                             mode="switch",singleLens=True,slot=5)
        owners[low],owners[high] = key,"joint:"+high
    return tuple(current),tuple(peer),switches,positions,owners


class SharedOptics(unittest.TestCase):
    def setUp(self):
        sample = fixtures.PrivateChain()
        sample.setUp()
        self.chain,self.index,self.row = sample,sample.idx,sample.row
        current,peer,self.switches,self.positions,self.owners = lamps()
        self.index.sets.update({12:current,16:peer})
        keys = tuple(v.logical for v in current)
        self.index.controls.update({21:(lc._SHARED,keys),22:(7,keys),23:(11,keys[::2])})

    def plan(self,config=None):
        with patch.object(lc,"catalogue",return_value=self.index):
            return lc.profile("unit",[],self.switches,self.positions,self.owners,config or {})

    def test_primary_lens_without_generated_front_or_daytime_pair(self):
        spec = self.chain.spec = self.plan()
        self.assertEqual((spec["revision"],spec["baseRevision"],spec["sharedLensSet"]),(9,1,16))
        self.assertEqual(spec["active"],[])
        check = self.chain.clone()
        lc.verify(self.chain.data,self.chain.blocks,[check])
        self.assertEqual(check[4],(1012,14))
        self.assertEqual(check[6],self.row.rules)
        expected = self.index.sets[16]
        result = check[5][1012][1]
        self.assertEqual(result,tuple(v.record for v in expected))
        for before,after in zip(self.index.sets[12],result):
            self.assertEqual(before.record[:4]+before.record[8:],after[:4]+after[8:])

    def test_independent_daytime_and_shared_lens_preserve_both_effects(self):
        fixtures.daytime_optics(self.index)
        tags = tuple(p.logical for p in self.index.sets[14])
        self.index.controls[22] = (0x3edd8f5c,self.index.controls[22][1]+tags)
        self.index.controls[23] = (0xc6a2c4f2,self.index.controls[23][1]+tags)
        fixtures.steady_daytime(self.index)
        bones = []
        for i,side in enumerate("lr"):
            name = "drlight_"+side+"f"
            bones.append(dict(name=name))
            self.positions[name] = self.positions["headlight_"+side]
            self.owners[name] = side
            self.switches[side] = dict(joint=name,requested=name,channel=14+i,
                                       role="daytime",mode="switch",neutralDaytime=True)
        with patch.object(lc,"catalogue",return_value=self.index):
            self.chain.spec = lc.profile("unit",bones,self.switches,self.positions,self.owners,{})
        self.assertEqual(self.chain.spec["baseRevision"],8)
        check = self.chain.clone()
        lc.verify(self.chain.data,self.chain.blocks,[check])
        self.assertEqual(check[4],(1012,1014))
        for source,target in zip(self.index.sets[14],check[5][1014][1]):
            self.assertEqual(source.record[:16]+source.record[20:],target[:16]+target[20:])
            self.assertEqual(struct.unpack_from("<I",target,16)[0],lc._WHITE_DRL)

    def test_explicit_and_unilateral_sources_are_preserved(self):
        for config in (dict(import_mode="manual"),dict(lighting={"changes":{"a":1}}),
                       dict(headlamp_aim={"x":1}),dict(light_positions={"x":1}),
                       dict(inactive_lamp_edits={"x":1})):
            self.assertIsNone(self.plan(config))
        for adjustment in (dict(mode="unlit"),dict(channel=2),dict(singleLens=False),
                           dict(channel=None),dict(sharedSwitch=True),dict(requested="other")):
            with patch.dict(self.switches["0:0:0"],adjustment):
                self.assertIsNone(self.plan())
        with patch.dict(self.owners,{"headlight_hi_l":"independent"}):
            self.assertIsNone(self.plan())
        with patch.dict(self.switches,{"another":{"mode":"switch","joint":"headlight_l"}}):
            self.assertIsNone(self.plan())
        for data in ([0.,0.,0.],[-.6,1.9,.39],[float("nan"),1.,1.]):
            with patch.dict(self.positions,{"headlight_hi_l":data}):
                self.assertIsNone(self.plan())
        for entry in self.switches.values():
            entry["channel"] = None
        self.assertEqual(self.plan()["revision"],9)

    def test_distinct_ambiguous_moved_or_unrelated_optics_stay_unchanged(self):
        peer = self.index.sets[16]
        off = bytearray(peer[0].record)
        struct.pack_into("<4f",off,32,.5,.5,.5,.5)
        for replacement in ({15:peer},{16:peer[1:]},{16:peer+peer[:1]},
                            {16:(replace(peer[0],record=bytes(off)),)+peer[1:]},
                            {16:(replace(peer[0],record=peer[0].record[:-1]+b"x"),)+peer[1:]},
                            {12:self.index.sets[12]+peer[:1]},
                            {12:peer}):
            with patch.dict(self.index.sets,replacement):
                self.assertIsNone(self.plan())
        self.index.sets[12] += (point("extra","beam_0l",10),)
        self.assertIsNotNone(self.plan())
        self.assertIsNone(lens.optics(self.index,self.row,bones=[{"name":"extra"}]))

    def test_wrong_controller_and_missing_replay_proof_rejected(self):
        profile = self.plan()
        command,tags = self.index.controls[22]
        for rule in ((lc._SIDE["r"],tags),(command,tags[:-1]),(command,tags+tags[:1]),
                     (lc._SHARED,tags)):
            with patch.dict(self.index.controls,{22:rule}):
                self.assertIsNone(self.plan())
        for bad in (dict(sharedLensSet=False),dict(baseRevision=9),dict(baseRevision=1.),
                    dict(revision=9.),dict(revision=8),dict(sharedLensSet=-3)):
            with self.assertRaises(ValueError):
                lc.validate(dict(profile,**bad))
        self.chain.spec = dict(profile,sharedLensSet=89)
        with self.assertRaises(ValueError):
            self.chain.clone()


class SharedGeometry(unittest.TestCase):
    def setUp(self):
        info = [("chassis",None),("housing_l",0),("headlight_l",1),("headlight_hi_l",1),
                ("housing_r",0),("headlight_r",4),("headlight_hi_r",4)]
        self.layout = [(k,p,0) for k,p in info]
        self.world = np.tile(np.eye(4),(len(info),1,1))
        self.table = {i:dict(name=k,index=i,parent=p,bind_matrix=list(self.world[i].flat))
                      for i,(k,p) in enumerate(info)}
        grid = SimpleNamespace(bones=np.zeros((len(info),24),np.uint16))
        grid.bones[:,1] = [p or 0 for k,p in info]
        regions = {i:RIGID+i for i in range(len(info))}
        self.damage = SimpleNamespace(grid=grid,regions=regions,owners=regions.copy())
        self.rig = SimpleNamespace(joints={},selected={})
        self.doc = {"nodes":[{"mesh":0},{"mesh":0}],"accessors":[{"count":3}],
                    "meshes":[{"primitives":[{"attributes":{"POSITION":0}}]}]}
        _,_,self.switches,_,_ = lamps()
        self.lamps,self.owners,self.regions,self.slots = {},{},{},{}
        for i,side in enumerate(("left","right")):
            key = str(i)+":0:0"
            self.lamps[key] = dict(role="low",confidence="high",side=side)
            self.owners[(i,0)] = dict.fromkeys(range(3),"headlight_"+side[0])
            self.slots[(i,0)] = dict.fromkeys(range(3),5)
            self.regions[key] = [0,1,2]

    def fitted(self):
        return lens.candidates(self.doc,self.lamps,self.regions,self.rig,self.damage,
                               self.owners,self.switches,self.table,{},self.slots,
                               cfg={"orientation":[0,0,0,1]})

    def test_explicit_reachable_joint_wins_even_at_inferred_point(self):
        for node in (dict(name="headlight_hi_r",translation=[.5,.4,-1.9]),
                     dict(name="Headlight_HI_R__vf_82",extras=dict(sourceJoint=12,pivot=[.5,.4,-1.9]))):
            self.doc["nodes"][1].update(node)
            self.doc["scenes"] = [{"nodes":[0]},{"nodes":[1]}]
            self.assertTrue(self.fitted())
            self.doc["scene"] = 1
            self.assertFalse(self.fitted())
            self.doc["scene"] = 0
            self.doc["nodes"][1] = {"mesh":0}

    def test_only_usable_active_spot_protects_the_explicit_source(self):
        ext = "KHR_lights_punctual"
        self.doc["extensionsUsed"] = [ext]
        self.doc["scenes"] = [{"nodes":[0]}]
        self.doc["nodes"][0]["children"] = [1]
        self.assertTrue(self.fitted())
        spot = dict(type="spot")
        self.doc["extensions"] = {ext:{"lights":[spot]}}
        self.assertTrue(self.fitted())
        self.doc["nodes"][1]["extensions"] = {ext:{"light":0}}
        self.assertFalse(self.fitted())
        for update in (dict(type="point"),dict(type="directional"),dict(spot=dict(outerConeAngle=0.)),
                       dict(intensity=0),dict(range=-1.),dict(color=[0.,0.,0.]),dict(color=[1.,2.,3.])):
            with self.subTest(update=update), patch.dict(spot,update):
                self.assertTrue(self.fitted())
        self.doc["nodes"][1]["extensions"][ext]["light"] = 1
        self.assertTrue(self.fitted())
        self.doc["nodes"][1]["extensions"][ext]["light"] = 0
        self.doc["nodes"][0]["children"] = []
        self.assertTrue(self.fitted())

    def test_opposite_spot_is_not_a_front_high_beam(self):
        ext="KHR_lights_punctual"
        self.doc["scenes"]=[dict(nodes=[0,1,2])]
        self.doc["extensions"]={ext:dict(lights=[dict(type="spot")])}
        other=dict(translation=[0.,.7,1.8],rotation=[0.,1.,0.,0.],extensions={ext:dict(light=0)})
        self.doc["nodes"].append(other)
        self.assertTrue(self.fitted())
        # A rear spot casting forward can still compete with the main beam.
        other.pop("rotation")
        self.assertFalse(self.fitted())
        other.update(name="headlight_hi_r",rotation=[0.,1.,0.,0.])
        self.assertFalse(self.fitted())

    def test_one_complete_fixed_source_per_side(self):
        self.assertEqual(self.fitted(),["0:0:0","1:0:0"])
        for data in (dict(role="high"),dict(confidence="medium"),dict(explicit=True)):
            with patch.dict(self.lamps["0:0:0"],data):
                self.assertFalse(self.fitted())
        for mapping,change in ((self.regions,{"1:0:0":[0,1]}),(self.slots[(1,0)],{1:8}),
                               (self.owners[(0,0)],{0:"other"}),(self.lamps,{"extra":{"role":"high"}})):
            with patch.dict(mapping,change):
                self.assertFalse(self.fitted())
        self.rig.panes = {(1,0):True}
        self.assertFalse(self.fitted())

    def test_each_level_requires_the_same_pose_and_deformation_frame(self):
        lens.verify(self.layout,self.world,self.damage,[2,5])
        for joints in ([2],[5],[2,3,5]):
            with self.assertRaises(ValueError):
                lens.verify(self.layout,self.world,self.damage,joints)
        world = self.world.copy()
        world[3,3,0] = .01
        with self.assertRaises(ValueError):
            lens.verify(self.layout,world,self.damage,[2,5])
        for field in (1,5,8,19):
            damage = copy.deepcopy(self.damage)
            damage.grid.bones[6,field] += 1
            with self.assertRaises(ValueError):
                lens.verify(self.layout,self.world,damage,[2,5])
        self.damage.owners[2] = 4
        with self.assertRaises(ValueError):
            lens.verify(self.layout,self.world,self.damage,[2,5])
