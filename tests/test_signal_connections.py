"""Visible source lamps are not one-to-one with native projector origins."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from light_assignments import manual_bindings
from signal_lamps import requirements, socket, surfaces, surface_name
from vehicle_lighting import bindings, joint_name


def section(channel):
    points = np.array([[-.03,.8,2], [.03,.8,2], [0.,.9,2],
                       [-.1,.8,2], [-.08,.8,2], [-.09,.9,2],
                       [.08,.8,2], [.1,.8,2], [.09,.9,2]], dtype="<f4")
    doc = dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
               nodes=[dict(mesh=0)],scenes=[dict(nodes=[0])],
               meshes=[dict(primitives=[dict(attributes=dict(POSITION=0),material=0,
                                             extras=dict(gta5LightChannel=channel))])],
               accessors=[dict(count=len(points),type="VEC3",componentType=5126,bufferView=0)],
               bufferViews=[dict(buffer=0,byteLength=points.nbytes)])
    return doc,points.tobytes()


def layout(*rows):
    return [dict(name=name,index=i,parent=parent,pivot=[0.,0.,0.])
            for i,(name,parent) in enumerate(rows)]


class SignalConnections(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(name="strip",role="light",notes=[])]
        self.materials=[dict(emissiveFactor=[1.,0.,0.])]
        self.doc,_=section(9)
        self.doc["nodes"].append(dict(mesh=0))
        self.doc["scenes"][0]["nodes"].append(1)
        self.bones=layout(("chassis",None),("brakelight_l",0),("boot",0))
        self.rig=SimpleNamespace(selected={},joints={"trunk":"boot"})
        self.lamps={f"{i}:0:0":dict(material=0,yaw=180.,role="brake",side="left",
                                    label="Brake LED",confidence="high") for i in range(2)}
        self.regions={k:[0,1,2] for k in self.lamps}
        self.manual={}
        self.opts={}

    def plan(self, *, damage=None, leds=None):
        data=dict(lamps=self.lamps,all_emitters=self.lamps,regions=self.regions,manual=self.manual)
        reqs=requirements(self.doc,self.opts,self.rows,data,{})
        anchors=bindings(self.lamps,self.rows,self.bones,self.regions)
        owners,report=surfaces(self.doc,self.opts,dict(automotive=self.rows,materials=self.materials),
                               self.lamps,self.regions,anchors,{},self.manual,{},self.bones,self.rig,damage,leds=leds)
        return reqs,anchors,owners,report

    def test_separate_glb_chips_share_a_controller_without_ambiguously_moving_it(self):
        del self.doc["extras"]
        reqs,anchors,owners,report=self.plan()
        self.assertEqual(len(reqs),2)
        self.assertEqual(anchors,{})
        self.assertEqual(set(report),set(self.lamps))
        self.assertEqual(len({record["slot"] for record in report.values()}),1)
        self.assertEqual(owners,{(i,0):dict.fromkeys(range(3),"brakelight_l") for i in range(2)})

    def test_ambiguous_housings_overrides_and_authored_light_are_not_promoted(self):
        del self.doc["extras"]
        for lamp in self.lamps.values():
            lamp["label"]="Brake Lamp Housing"
        self.assertFalse(self.plan()[-1])
        for lamp in self.lamps.values():
            lamp["label"]="Brake Lamp"
        self.opts["material_overrides"]={"strip":"light"}
        self.assertFalse(self.plan()[-1])
        self.opts.clear()
        self.rows[0]["authoredEmission"]=True
        self.assertFalse(self.plan()[-1])

    def test_two_manual_switches_are_not_two_projector_requests(self):
        del self.doc["extras"]
        for i,key in enumerate(self.lamps):
            self.lamps[key].update(manual=True,explicit=True)
            self.manual[key]=((i,0),0,[0,1,2],dict(role="brake",mask="Native switch"))
        reqs,anchors,owners,report=self.plan()
        self.assertEqual(len(reqs),2)
        self.assertEqual(anchors,{})
        self.assertEqual(len(owners),2)
        self.assertTrue(all(v["joint"]=="brakelight_l" for v in report.values()))
        self.rig.selected[(1,0)]="trunk"
        with self.assertRaisesRegex(ValueError,"compatible native"):
            self.plan()

    def test_cover_keeps_its_own_moving_panel_and_projector_anchor_is_unchanged(self):
        self.rows[0]["role"]="glass"
        self.lamps.pop("0:0:0")
        self.rig.selected[(1,0)]="trunk"
        self.bones.append(dict(index=3,name="brakelight_l_glass",parent=1))
        reqs,anchors,owners,report=self.plan()
        self.assertEqual(anchors,{(1,0):dict.fromkeys(range(3),"brakelight_l_glass")})
        self.assertEqual((reqs,owners,report),([],{},{}))
        self.rig.selected.clear()
        self.assertEqual(self.plan()[2],anchors)
        self.assertFalse(self.plan(damage=SimpleNamespace(regions={0:0,1:0,2:1}))[2])

    def test_centre_reverse_uses_gta_circuit_without_inventing_a_projector(self):
        lamp=dict(role="reverse",side="center",yaw=180.)
        self.assertIsNone(joint_name(lamp))
        for channel,side in ((12,"l"),(13,"r")):
            prim=dict(extras=dict(gta5LightChannel=channel))
            self.assertEqual(surface_name(lamp,prim,True),"reversinglight_"+side)
            self.assertIsNone(surface_name(lamp,prim,False))
            self.assertIsNone(surface_name(dict(lamp,explicit=True),prim,True))
        self.assertIsNone(surface_name(lamp,dict(extras=dict(gta5LightChannel=12.)),True))

    def test_auxiliary_stop_requires_a_paired_same_panel_and_same_function(self):
        points={"brakelight_m1":[.45,-2.,.4],"brakelight_m2":[-.45,-2.,.4]}
        self.assertEqual(socket("brakelight_m",None,points,{}),"brakelight_m1")
        self.assertIsNone(socket("taillight_m",None,points,{}))
        self.assertIsNone(socket("brakelight_m","boot",points,{}))
        self.assertIsNone(socket("brakelight_m",None,points,{"brakelight_m2":"boot"}))
        self.assertIsNone(socket("brakelight_m",None,dict(points,brakelight_m2=[-.7,-2.,.4]),{}))
        points["brakelight_m"]=[0.,-2.,.6]
        self.assertEqual(socket("brakelight_m",None,points,{}),"brakelight_m")
        # A fixed centre must not hide a matching auxiliary pair on the lid.
        moving={"brakelight_m1":"boot","brakelight_m2":"boot"}
        self.assertEqual(socket("brakelight_m","boot",points,moving),"brakelight_m1")
        points["brakelight_m1"][0]=float("nan")
        self.assertIsNone(socket("brakelight_m","boot",points,moving))

    def test_only_automatic_centre_stop_segments_follow_the_common_channel(self):
        for channel,manual,expected in ((11,{},1),(9,{},3),(11,{"0:0:3":True},2)):
            doc,data=section(channel)
            lamps,regions={},{}
            edits={f"0:0:{i}":((0,0),0,list(range(i,i+3)),dict(role="brake"))
                   for i in range(0,9,3)}
            manual_bindings(doc,data,dict(orientation=[0,0,0,1]),edits,lamps,regions,explicit=manual)
            self.assertEqual(len(lamps),expected)
            self.assertEqual(sorted(v for ids in regions.values() for v in ids),list(range(9)))
            if channel==11:
                self.assertEqual(joint_name(lamps["0:0:0"]),"brakelight_m")
                self.assertEqual(len(regions["0:0:0"]),6 if manual else 9)
            if manual:
                self.assertTrue(lamps["0:0:3"]["explicit"])
                self.assertEqual(joint_name(lamps["0:0:3"]),"brakelight_l")

    def test_permuted_stop_channel_needs_joint_and_geometry_evidence(self):
        for name,channel,middle,total in (("brakelight_m",10,0.,1),("BRAKELIGHT_M__vf_7",9,0.,1),
                                          ("brakelight_r",10,0.,3),("brakelight_m",4,0.,3),
                                          ("brakelight_m",10,.06,2)):
            with self.subTest(name=name,channel=channel,midline=middle):
                doc,data=section(channel)
                doc["nodes"][0]["name"]=name
                lamps,regions={},{}
                edits={f"0:0:{i}":((0,0),0,list(range(i,i+3)),dict(role="brake")) for i in range(0,9,3)}
                manual_bindings(doc,data,dict(orientation=[0,0,0,1]),edits,lamps,regions,middle,explicit={})
                self.assertEqual(len(lamps),total)
                if total==1:
                    self.assertEqual(joint_name(lamps["0:0:0"]),"brakelight_m")
                    self.assertEqual(sorted(regions["0:0:0"]),list(range(9)))

    def test_fixed_source_centre_rejects_moving_centre_but_preserves_the_lid(self):
        from copy import deepcopy
        self.doc["nodes"].append(dict(mesh=0))
        for i,channel in enumerate((11,9,10)):
            self.doc["meshes"].append(deepcopy(self.doc["meshes"][0]))
            self.doc["nodes"][i]["mesh"]=i+1
            self.doc["meshes"][-1]["primitives"][0]["extras"]["gta5LightChannel"]=channel
        self.lamps["2:0:0"]=dict(self.lamps["1:0:0"],side="right")
        self.regions["2:0:0"]=[0,1,2]
        self.lamps["0:0:0"].update(side="center")
        self.bones=layout(("chassis",None),("brakelight_l",0),("brakelight_r",0),
                          ("boot",0),("brakelight_m",3))
        self.bones[1]["pivot"]=[-.4,-2.,.5]
        self.bones[2]["pivot"]=[.4,-2.,.5]
        self.opts["donor"]="unit"
        damage=SimpleNamespace(regions={0:0,1:0,2:0,3:1,4:1})

        def centre():
            return self.plan(damage=damage)[-1]["0:0:0"]
        with patch("light_circuits.independent_stop_pair",return_value=True):
            self.assertEqual(centre()["joint"],"brakelight_l")
            self.assertTrue(centre()["sharedSwitch"])
            with patch.dict(self.rig.selected,{(0,0):"trunk"}):
                self.assertEqual(centre()["joint"],"brakelight_m")
            with patch.dict(self.opts,import_mode="manual"):
                self.assertEqual(centre()["mode"],"unlit")
            with patch.dict(self.doc["meshes"][1]["primitives"][0]["extras"],gta5LightChannel=9):
                self.assertEqual(centre()["mode"],"unlit")
            edit = dict(role="daytime",mask="Source emission")
            front = "3:0:0"
            with patch.dict(self.opts,lighting=dict(changes={front:edit})), patch.dict(
                    self.manual,{front:((3,0),1,[0,1,2],edit)}):
                self.assertEqual(centre()["mode"],"unlit")  # no front evidence
                leds = {front:(1,"left",[0,1,2])}
                result = self.plan(damage=damage,leds=leds)[-1]["0:0:0"]
                self.assertTrue(result["sharedSwitch"])
                self.assertEqual(result["joint"],"brakelight_l")
            self.bones[4]["parent"]=0
            self.assertEqual(centre()["joint"],"brakelight_m")

    def test_fixed_centre_shares_only_a_verified_fixed_pair_and_has_no_projector(self):
        from emitter_layout import _surface_owners
        self.doc["nodes"].append(dict(mesh=0))
        self.lamps["2:0:0"]=dict(self.lamps["1:0:0"],side="right")
        self.regions["2:0:0"]=[0,1,2]
        self.lamps["0:0:0"].update(side="center")
        self.bones=layout(("chassis",None),("brakelight_l",0),("brakelight_r",0),("boot",0))
        self.bones[1]["pivot"]=[-.4,-2.,.5]
        self.bones[2]["pivot"]=[.4,-2.,.5]
        self.opts["donor"]="unit"
        damage=SimpleNamespace(regions={0:0,1:0,2:0,3:1})

        def centre():
            return self.plan(damage=damage)[-1]["0:0:0"]
        with patch("light_circuits.independent_stop_pair",return_value=False):
            self.assertEqual(centre()["mode"],"unlit")
        with patch("light_circuits.independent_stop_pair",return_value=True):
            _,_,owners,report=self.plan(damage=damage)
            self.assertEqual(owners[0,0],dict.fromkeys(range(3),"brakelight_l"))
            self.assertTrue(report["0:0:0"]["sharedSwitch"])
            beams={}
            _surface_owners(beams,self.lamps,report,self.opts)
            self.assertEqual(beams,dict(brakelight_l="1:0:0",brakelight_r="2:0:0"))
            damage.regions[2]=1
            self.assertEqual(centre()["mode"],"unlit")
            damage.regions[2]=0
            self.rig.selected[(0,0)]="trunk"
            self.assertEqual(centre()["mode"],"unlit")
            self.rig.selected.clear()
            self.bones[2]["pivot"][0]=.8
            self.assertEqual(centre()["mode"],"unlit")
            self.bones[2]["pivot"][0]=.4
            self.lamps.pop("2:0:0")
            self.assertEqual(centre()["mode"],"unlit")

    def test_only_a_complete_switch_can_claim_its_verified_child_lens(self):
        # Both filtered primitives retain their distinct original IDs.
        self.doc["nodes"][1]["mesh"]=1
        self.doc["meshes"][0]["_source_primitives"]=[7]
        self.doc["meshes"].append(dict(_source_primitives=[3],primitives=[
            dict(material=1,attributes=dict(POSITION=1))]))
        self.doc["accessors"]=[dict(count=3),dict(count=6)]
        self.rows.append(dict(role="glass",shader="fa9cc069"))
        self.materials.append({})
        self.lamps.pop("1:0:0")
        self.rig.pane_lenses={(1,3):(0,7)}
        self.rig.selected={(1,3):"trunk",(0,7):"trunk"}
        self.bones=layout(("chassis",None),("boot",0),("brakelight_l",1),("brakelight_l_glass",2))
        damage=SimpleNamespace(regions={0:0,1:1,2:1,3:1})
        _,anchors,owners,report=self.plan(damage=damage)
        self.assertNotIn((1,0),anchors)
        self.assertEqual(owners[1,0],dict.fromkeys(range(6),"brakelight_l_glass"))
        self.assertEqual(report["0:0:0"]["lensJoint"],"brakelight_l_glass")
        self.assertNotIn((1,0),self.plan(damage=SimpleNamespace(regions={0:0,1:1,2:1}))[2])
        self.doc["accessors"][0]["count"]=6
        self.assertNotIn((1,0),self.plan(damage=damage)[2])
        self.doc["accessors"][0]["count"]=3
        self.bones[3]["parent"]=1
        self.assertNotIn((1,0),self.plan(damage=damage)[2])
        self.bones[3]["parent"]=2
        self.rig.selected.pop((1,3))
        self.assertNotIn((1,0),self.plan(damage=damage)[2])
