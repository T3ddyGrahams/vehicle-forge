"""Generate only complete, unoccupied front signal pairs on validated fixed optics."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
from deformation_lattice import RIGID
import emitter_layout
import front_contacts as front
import light_circuits as lc
import mirror_contacts as contacts
from plate_attachments import lookup
from signal_lamps import surfaces
from test_light_circuits import independent_front, lamp
from test_mirror_contacts import fragment, read


def oriented(name,kind=lc._SIGNAL):
    point = lamp(name,kind)
    raw = bytearray(point.record)
    struct.pack_into("<4f",raw,32,.5,.5,-.5,.5)
    return replace(point,record=bytes(raw))


def combined():
    index,row,_ = independent_front()
    signals = tuple(oriented("indicator_"+side+"f1") for side in "lr")
    beams = tuple(oriented("headlight_"+side,0x2c9f9d6292f4c1ac) for side in "lr")
    index.sets[12] = index.sets[12][1::2]+beams
    # Extra points in a source set must never enter the fitted assembly.
    index.sets[17] = signals+(oriented("indicator_lm"),oriented("indicator_rm"))
    index.headers[17] = bytes(24)
    for i,pt in enumerate(signals):
        cmd,targets = index.controls[21+i]
        index.controls[21+i] = cmd,(pt.logical,)+targets[1:]
        head,links = index.turn_rules[21+i]
        item,step = links[0]
        index.turn_rules[21+i] = head,((struct.pack("<I",pt.logical)+item[4:],step),)+links[1:]
    return index,row


class ReassignedFront(unittest.TestCase):
    def setUp(self):
        self.index,self.row = combined()
        self.rig = Rig()
        self.bones = []
        self.groups = {}
        self.cfg = dict(donor="unit")
        self.regions,self.lamps = {},{}
        self.doc = dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
                        meshes=[],nodes=[],accessors=[dict(count=3)],materials=[{}])
        self.rows = [dict(role="light",name="chip",notes=[])]
        self.plan_keys = {}
        self.extra = [(),(),()]

        def bone(name,parent):
            i = len(self.bones)
            self.bones.append(dict(index=i,name=name,parent=parent,bind_matrix=np.eye(4).ravel().tolist(),
                                   pivot=[0.,0.,0.]))
            return i

        bone("chassis",None)
        for i,side in enumerate(("left","right")):
            s = side[0]
            box = "headlightcase_"+s+"f"
            case = bone(box,0)
            self.groups[box] = dict(parent="chassis",children=[43+i])
            bone("drlight_"+s+"f",case)
            high = bone("headlight_hi_"+s,case)
            bone("headlight_"+s+"_glass",high)
            bone("headlight_"+s,case)
            for role,ch,d in (("indicator",5,-1.7),("low",1,-1.8),("daytime",14,-2.),("review",0,-1.82)):
                n = len(self.doc["nodes"])
                key = f"{n}:0:0"
                self.plan_keys[role,s] = key
                self.lamps[key] = dict(material=0,yaw=0.,side=side,role=role,confidence="high",
                                       position=[(-1 if not i else 1)*.7,.3,d],secondaryRunning=not ch)
                self.regions[key] = [0,1,2]
                self.doc["nodes"].append(dict(mesh=n))
                prim = dict(material=0,attributes=dict(POSITION=0),extras={"gta5LightChannel":ch+i} if ch else {})
                self.doc["meshes"].append(dict(primitives=[prim]))
        grid = SimpleNamespace(bones=np.zeros((len(self.bones),24),int),blocks=np.empty((0,11),int))
        for b in self.bones:
            grid.bones[b["index"],:5] = [512,b["parent"] or 0,65535,65535,65535]
        self.damage = SimpleNamespace(grid=grid,regions={i:RIGID+i for i in range(len(self.bones))},
                                      fixed_without_base={},windows=set(),roof_contacts=set())

    def solve(self):
        records = [(fragment(self.bones,rows),dict(drawable=dict(skeleton=self.bones))) for rows in self.extra]
        self.sections = {}
        app = dict(automotive=list(self.rows),materials=[{}])
        with patch.object(contacts,"_references",return_value=records),\
                patch("complex_drawable.scene_instances",return_value=np.eye(4)),\
                patch("panels.read_groups",return_value=self.groups),\
                patch("vehicle_glass.read_windows",return_value={}),\
                patch.object(lc,"catalogue",return_value=self.index):
            self.owners,switches = surfaces(self.doc,self.cfg,app,self.lamps,self.regions,{}, {}, {}, {},
                                           self.bones,self.rig,self.damage,sections=self.sections)
        return switches

    def verified(self):
        switches = self.solve()
        self.assertEqual(len(switches),8)
        self.assertEqual(set(self.sections),set(switches))
        self.assertEqual({v["contact"]:v["joint"] for v in switches.values() if v.get("contact")},front.CONTACTS)
        with patch.object(emitter_layout,"imported",return_value={}):
            layout = emitter_layout.layout(self.doc,self.cfg,self.lamps,self.regions,{},self.bones,np.eye(4),
                                           ([-1,0,-2],[1,1,2]),emitters=self.lamps,switches=switches)
        positions,owners,_ = emitter_layout.compile_layout(layout,self.cfg,np.eye(4))
        for side in "lr":
            day = self.plan_keys["daytime",side]
            strip = self.plan_keys["review",side]
            self.assertTrue(switches[strip]["sharedSwitch"])
            self.assertEqual(switches[day]["joint"],switches[strip]["joint"])
            self.assertEqual(owners["drlight_"+side+"f"],day)
            self.assertNotIn(strip,owners.values())
        f = fragment(self.bones)
        count,original = read(f)
        old_size = len(f.v)
        contacts.apply(f,self.bones,switches,positions,owners)
        self.assertEqual(read(f)[0],count+4)
        after = read(f)[1]
        for k,i in original:
            if k!=contacts.EMPTY:
                self.assertEqual(lookup(after,k),i)
        with patch.object(lc,"catalogue",return_value=self.index):
            prof = lc.profile("unit",self.bones,switches,positions,owners,self.cfg)
        self.assertEqual(prof["revision"],7)
        self.assertTrue(prof["separateIndicators"])
        self.assertEqual(prof["frontSet"],17)
        sk = f.ptr(f.draw+24)
        self.assertGreaterEqual(f.ptr(sk+72),old_size)
        desc = f.ptr(sk+40)
        electrical = []
        for b in self.bones:
            at = desc+80*b["index"]
            start = f.ptr(at+48)
            n = bytes(f.v[start:start+48]).split(b"\0")[0].decode("ascii")
            electrical.append((n,b["parent"],lc.u("H",f.v,at+74)))
        restored = lc.check_contacts(prof,electrical,f.v,sk,lambda p,n:f.ptr(p))
        self.assertEqual([b["name"] for b in self.bones],[b[0] for b in restored])
        return prof

    def test_unambiguous_high_confidence_untagged_sources(self):
        # No game channel metadata. Require the existing semantic pass
        # and a complete automatic light assembly before adding a contact.
        self.doc["asset"] = {}
        self.doc["extras"] = {}
        for mesh in self.doc["meshes"]:
            mesh["primitives"][0].pop("extras")
        for side in "lr":
            del self.lamps[self.plan_keys["review",side]]
        switches = self.solve()
        self.assertEqual(len(switches),6)
        self.assertEqual({v["contact"] for v in switches.values() if v.get("contact")},set(front.CONTACTS))
        self.assertTrue(all(v["channel"] is None for v in switches.values()))
        self.lamps[self.plan_keys["daytime","r"]]["label"] = "housing"
        self.assertFalse(any("contact" in v for v in self.solve().values()))

    def test_move_each_source_once_and_share_only_the_daytime_switch(self):
        self.verified()
        pair = lc.front_pair(self.index,self.row)[1]
        self.assertEqual(len(pair),2)
        rules = lc._separate_rules(self.index,self.row,pair)
        self.assertEqual(len(rules),2)
        for key,(head,links) in rules.items():
            original = self.index.turn_rules[key]
            self.assertEqual((head,links),(original[0],original[1][:-1]))
            self.assertEqual(original[1][-1][1],lc._COMBINED)

    def test_unavailable_or_ambiguous_electrical_source(self):
        for defect in ("already bound","one side","duplicate","shared path","logical","offset",
                       "axis","mixed family","unknown pulse","multiple pairs","missing power"):
            with self.subTest(defect=defect):
                idx,row = combined()
                left,right,*_ = idx.sets[17]
                if defect=="already bound": idx.sets[12]+=(right,)
                if defect=="one side": idx.sets[17]=(left,)
                if defect=="duplicate": idx.sets[17]+=(right,)
                if defect=="shared path": idx.controls[21]=(lc._SIDE["r"],idx.controls[21][1])
                if defect=="logical": idx.sets[17]=(left,replace(right,logical=left.logical))
                if defect=="offset": idx.sets[17]=(left,replace(right,offset=(.001,0.,0.)))
                if defect=="axis": idx.sets[17]=(left,lamp("indicator_rf1"))
                if defect=="mixed family": idx.sets[17]+=(lamp("other",lc._DAYTIME),)
                if defect=="unknown pulse": del idx.turn_rules[22]
                if defect=="multiple pairs":
                    idx.headers[18] = bytes([1])*24
                    idx.sets[18] = idx.sets[17]
                if defect=="missing power": idx.controls[24]=(idx.controls[24][0],())
                self.assertIsNone(lc.front_pair(idx,row))

    def test_keep_manual_asymmetric_or_occupied_surfaces(self):
        key = self.plan_keys["indicator","l"]
        for changes in (dict(import_mode="manual"),dict(light_positions={key:[0,0,0]}),
                        dict(lighting=dict(changes={key:{}})),
                        dict(material_overrides={"chip":{}}),dict(retain_donor_windows=True)):
            with self.subTest(edit=changes),patch.dict(self.cfg,changes):
                self.assertFalse(any("contact" in v for v in self.solve().values()))
        self.extra[1] = [(contacts._keys("indicator_rf1")[0],1)]
        self.assertFalse(any("contact" in v for v in self.solve().values()))
        self.extra[1] = ()
        for changes in (dict(explicit=True),dict(confidence="low"),dict(side="right"),
                        dict(position=[-.7,.3,1.]),dict(position=[-.7,.3,-.4])):
            with self.subTest(source=changes),patch.dict(self.lamps[key],changes):
                self.assertFalse(any("contact" in v for v in self.solve().values()))
        with patch.dict(self.regions,{key:[0,1]}):
            self.assertFalse(any("contact" in v for v in self.solve().values()))
        with patch.dict(self.rig.positions,{"headlight_r_glass":np.zeros(3)}):
            self.assertFalse(any("contact" in v for v in self.solve().values()))
        with patch.dict(self.bones[4],parent=1):
            self.assertFalse(any("contact" in v for v in self.solve().values()))
        self.damage.windows.add((45,"headlight_l_glass"))
        self.assertFalse(any("contact" in v for v in self.solve().values()))

    def test_profile_validation_and_original_circuits(self):
        prof = self.verified()
        for bad in (dict(frontSet=0),dict(frontSet=True),dict(revision=6),dict(separateIndicators=False),
                    dict(added={"indicator_lf1":"headlight_l_glass"}),dict(active=["drlight_lf"])):
            with self.subTest(change=bad),self.assertRaises(ValueError):
                lc.validate(dict(prof,**bad))
        with self.assertRaises(ValueError):
            lc._changes(self.index,self.row,dict(prof,frontSet=12))
        old = independent_front()
        stock = deepcopy(old[0])
        with patch.object(lc,"catalogue",return_value=old[0]):
            original = lc.profile("unit",*old[2])
        self.assertEqual(original["revision"],5)
        self.assertIsNone(lc.front_pair(old[0],old[1]))
        self.assertEqual(old[0],stock)
