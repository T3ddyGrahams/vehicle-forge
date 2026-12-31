"""A source plate, a fitted obstructing frame and a switched brake must coincide."""
from copy import deepcopy
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
import plate_carrier as carrier


class PlateCarrier(unittest.TestCase):
    def setUp(self):
        self.binary = bytearray()
        self.doc = dict(nodes=[dict(mesh=0)],scenes=[dict(nodes=[0])],accessors=[],bufferViews=[],
                        meshes=[dict(primitives=[],_source_primitives=[3,6,9])],materials=[],
                        textures=[dict(source=0)],images=[dict(uri="plate.png")])
        self.config = dict(orientation=[0,0,0,1],wheels={})
        self.frame = np.diag([-1.,-1.,1.,1.])
        self.frame[3,:3] = [0,-2.05,.2]
        self.frames = [self.frame.copy() for _ in range(3)]
        self.plan = SimpleNamespace(rig=Rig(),detected={},slots={(0,9):{0:7,1:7,2:7}},
            surfaces={(0,9):{0:"lamp",1:"lamp",2:"lamp"}},
            switches={"0:2:0":dict(role="brake",mode="switch",slot=7,joint="lamp")})
        self.tiers = {tier:dict(levels={"0":[dict(node=0,primitive=k,joint=j,triangles=1,decision=7)
            for k,j in [(3,"chassis"),(6,"chassis"),(9,"lamp")]]}) for tier in ("High","Medium","Base")}
        # glTF is Y-up. The fitted rear surface is at native Y=-2.
        face = [(-.24,.15,2.),(.24,.15,2.),(.24,.26,2.),(-.24,.26,2.)]
        self.primitive(face,[0,1,2,0,2,3],image=True)
        self.primitive(face,[0,2,1,0,3,2])
        self.primitive([(-.03,.122,2.),(.03,.122,2.),(0.,.128,2.)],[0,1,2])

    def accessor(self,values,kind):
        integer = kind=="SCALAR"
        data = np.asarray(values,dtype="<u2" if integer else "<f4").tobytes()
        slot = len(self.doc["accessors"])
        self.doc["bufferViews"].append(dict(buffer=0,byteOffset=len(self.binary),byteLength=len(data)))
        self.doc["accessors"].append(dict(type=kind,componentType=5123 if integer else 5126,
                                         bufferView=slot,count=len(values)))
        self.binary.extend(data)
        return slot

    def primitive(self,points,indices,image=False):
        material = {}
        attrs = dict(POSITION=self.accessor(points,"VEC3"))
        if image:
            material["pbrMetallicRoughness"] = dict(baseColorTexture=dict(index=0))
            attrs["TEXCOORD_0"] = self.accessor([(0,0),(1,0),(1,1),(0,1)],"VEC2")
        self.doc["meshes"][0]["primitives"].append(dict(material=len(self.doc["materials"]),
            attributes=attrs,indices=self.accessor(indices,"SCALAR")))
        self.doc["materials"].append(material)

    def proof(self):
        return carrier.evidence(self.doc,self.binary,self.config,self.plan,np.eye(4),self.frames,self.tiers)

    def test_geometry_without_names_and_original_indices(self):
        before = deepcopy(self.doc)
        found = self.proof()
        self.assertEqual(found["faces"],[(0,3),(0,6)])
        self.assertEqual(found["brake"],(0,9))
        self.assertEqual(self.doc,before)
        self.doc["materials"][0]["name"] = "arbitrary"
        self.assertEqual(self.proof(),found)

    def test_generic_face_needs_a_printed_texture_and_usable_uv(self):
        attrs=self.doc["meshes"][0]["primitives"][0]["attributes"]
        self.doc["textures"][0]["source"]=3
        self.assertIsNone(self.proof())
        self.doc["textures"][0]["source"]=0
        attrs["TEXCOORD_0"]=self.accessor([(0,0)]*4,"VEC2")
        self.assertIsNone(self.proof())
        del attrs["TEXCOORD_0"]
        self.assertIsNone(self.proof())

    def test_unpaired_rectangle_has_no_ownership(self):
        self.doc["materials"][1]["pbrMetallicRoughness"] = dict(baseColorTexture=dict(index=0))
        self.assertIsNone(self.proof())
        self.doc["materials"][0]["extras"] = dict(sourceShader="vehicle_licenseplate")
        self.assertEqual(self.proof()["faces"],[(0,3)])

    def test_hidden_unlit_or_partly_switched_triangles_are_not_proof(self):
        self.plan.rig.hidden.add(0)
        self.assertIsNone(self.proof())
        self.plan.rig.hidden.clear()
        self.plan.switches["0:2:0"]["mode"]="unlit"
        self.assertIsNone(self.proof())
        self.plan.switches["0:2:0"]["mode"]="switch"
        self.plan.slots[0,9][1]=8
        self.assertIsNone(self.proof())

    def test_material_or_joint_reuse_elsewhere_is_not_proof(self):
        switch=self.plan.switches.pop("0:2:0")
        self.plan.switches["0:1:0"]=switch
        self.assertIsNone(self.proof())
        self.plan.switches["0:2:0"]=switch
        self.assertIsNotNone(self.proof())
        self.plan.switches["0:2:1"]=dict(switch,role="tail")
        self.assertIsNone(self.proof())

    def test_only_a_complete_outward_facing_brake_section_counts(self):
        row=self.tiers["Base"]["levels"]["0"][-1]
        row["decision"]=8
        self.assertIsNone(self.proof())
        row["decision"]=7
        row["triangles"]=2
        self.assertIsNone(self.proof())
        row["triangles"]=1
        self.doc["meshes"][0]["primitives"][-1]["indices"]=self.accessor([0,2,1],"SCALAR")
        self.assertIsNone(self.proof())

    def test_lod_loss_or_motion_preserves_native_choice(self):
        self.tiers["Medium"]["levels"]["1"] = deepcopy(self.tiers["Medium"]["levels"]["0"])
        self.tiers["Medium"]["levels"]["1"][0]["joint"] = "boot"
        self.assertIsNone(self.proof())
        del self.tiers["Medium"]["levels"]["1"]
        self.frames[2][3,2]+=.01
        self.assertIsNone(self.proof())
        self.frames[2]=None
        self.assertIsNone(self.proof())

    def test_user_choices_and_manual_lamps_win(self):
        for key,value in (("import_mode","manual"),("light_positions",{"joint:platelight":[0,0,0]}),
                ("material_edits",{"0":{}}),("material_edits",{"2":{"emission":2}}),
                ("lighting",{"changes":{"0:2:0":{}}}),("retain_donor_windows",True)):
            with self.subTest(key=key):
                self.config[key]=value
                self.assertIsNone(self.proof())
                del self.config[key]
        self.plan.detected["manual"]={"0:2:0":True}
        self.assertIsNone(self.proof())

    def test_remote_or_misaligned_frame_is_not_a_collision(self):
        for axis,value in ((0,.2),(1,-1.98),(1,-2.4),(2,.22)):
            with self.subTest(axis=axis):
                self.frames=[self.frame.copy() for _ in range(3)]
                for f in self.frames:
                    f[3,axis]=value
                self.assertIsNone(self.proof())

    def test_only_one_stationary_rear_mount(self):
        bones=[dict(name="chassis",index=0,parent=None),dict(name="plate_r",index=1,parent=0)]
        with patch("physics_pose.frames",return_value=[None,self.frame]):
            np.testing.assert_array_equal(carrier.rear_frame(None,bones),self.frame)
            self.assertIsNone(carrier.rear_frame(None,bones+[dict(name="plate_f",index=2,parent=0)]))
            self.assertIsNone(carrier.rear_frame(None,bones+[dict(name="platelight",index=2,parent=1)]))
            bones[0]["name"]="boot"
            self.assertIsNone(carrier.rear_frame(None,bones))

    def test_moving_ancestor_and_moving_switch_do_not_establish_a_collision(self):
        joints=[("chassis",65535,0),("bumper_r",0,0),("plate_r",1,0),("boot",0,0),("lamp",0,0)]
        self.assertEqual(carrier.rear_mount(joints,{"lamp"}),2)
        self.assertIsNone(carrier.rear_mount(joints,{"missing"}))
        self.assertIsNone(carrier.rear_mount(joints[:-1]+[("lamp",3,0)],{"lamp"}))
        self.assertIsNone(carrier.rear_mount(joints[:1]+[("bumper_r",3,0)]+joints[2:]))

    def test_legacy_and_invalid_package_revisions(self):
        row={"nativeArticulation":{"version":1},"nativeLampLayout":{"revision":1,"joints":{}}}
        self.assertFalse(carrier.requested(row))
        self.assertTrue(carrier.requested(dict(row,sourcePlateRevision=1)))
        for v in (None,0,True,1.0,2,"1"):
            with self.assertRaises(ValueError):
                carrier.requested(dict(row,sourcePlateRevision=v))
        for change in (dict(nativeLampLayout={"revision":True}),dict(nativeArticulation={"version":True}),
                       dict(retainDonorWindows=True),dict(nativeLampLayout={"revision":1})):
            with self.assertRaises(ValueError):
                carrier.requested(dict(row,sourcePlateRevision=1,**change))
        with self.assertRaises(ValueError):
            carrier.requested(dict(sourcePlateRevision=1))

    def test_missing_or_unresolved_catalogue_has_no_default_override(self):
        self.assertIsNone(carrier.selection(None,"unknown"))
        with patch("plate_carrier.title_data.stamp",return_value=("archive",1)), patch(
                "plate_carrier._load",side_effect=ValueError("ambiguous")):
            self.assertIsNone(carrier.selection("archive","unknown"))

    def test_only_private_slots_change_and_duplicate_positions_survive(self):
        head = bytearray(240)
        struct.pack_into("<I",head,8,7)
        data = carrier.Carrier(frozenset({17,32}),41,bytes(head),bytes(64),b"choices",frozenset({7}))
        values=[1,17,5,32,1]
        self.assertEqual(data.replace(values),[1,41,5,41,1])
        self.assertEqual(values,[1,17,5,32,1])
        links={11:22}
        saved=[]
        def add(i,payload):
            saved.append((i,bytes(payload)))
            return len(saved)
        self.assertEqual(data.private(links,lambda old:111,add,add),111)
        self.assertEqual(links,{11:22,7:111})
        self.assertEqual([i for i,_ in saved],[79,104,57])
        self.assertEqual(struct.unpack_from("<Q",saved[1][1],16)[0],1)
        self.assertEqual(struct.unpack_from("<Q",saved[2][1],56)[0],2)
        with self.assertRaisesRegex(ValueError,"collision"):
            data.private({},lambda old:7,add,add)
        self.assertEqual(len(saved),3)
