import os
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace

import numpy as np

from emitter_layout import imported
from signal_lamps import surfaces, vertex_streams
from vehicle_lighting import joint_name


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.doc = {"nodes":[{"mesh":0},{"mesh":0}],
                    "asset":{"generator":"Vehicle Forge"},"extras":{"sourceModel":"a"},
                    "meshes":[dict(primitives=[dict(extras={"gta5LightChannel":9})])]}
        self.layout = [dict(name=n,index=i,parent=p) for i,(n,p) in
                       enumerate((("chassis",65535),("boot",0),("boot_mesh",1),("brakelight_l",0)))]
        self.lamps = {f"{i}:0:0":dict(material=0,yaw=180.,role="brake",side="left") for i in range(2)}
        self.regions = dict.fromkeys(self.lamps,[0,1,2])
        self.anchors = {(0,0):dict.fromkeys(range(3),"brakelight_l")}
        self.rows = [dict(name="signal",role="light",notes=[],shader="5a693bbe")]
        self.mat = [dict(emissiveFactor=[1,0,0],emissiveTexture=dict(index=0))]
        self.manual = {}
        self.slots = {}

    def plan(self, rig=None, *, sections=None):
        return surfaces(self.doc,{},dict(automotive=self.rows,materials=self.mat),
                        self.lamps,self.regions,self.anchors,{},self.manual,self.slots,self.layout,rig,sections=sections)

    def test_multiple_source_chips_one_projection_and_no_donor_overwrite(self):
        owners,report = self.plan()
        self.assertEqual(owners[(0,0)],owners[(1,0)])
        self.assertEqual(len(report),2)
        self.assertEqual(len(self.rows),2)
        self.assertEqual(self.rows[1]["shader"],"29648098")
        self.assertEqual(self.slots[(0,0)],self.slots[(1,0)])
        self.assertEqual(self.mat[0]["emissiveFactor"],[1,0,0])
        self.assertEqual(len(self.anchors),1)

    def test_hatch_insert_in_shared_primitive_resolves_its_own_switch(self):
        self.doc["meshes"][0]["_source_primitives"] = [5]
        self.lamps["0:0:1"] = self.lamps["0:0:0"].copy()
        self.regions["0:0:1"] = [3,4,5]
        self.anchors[0,0] = dict.fromkeys(range(6),"brakelight_l")
        rig = SimpleNamespace(selected={},joints={"trunk":"boot_mesh"},
                              fixed_glass={(0,5):dict.fromkeys([3,4,5],"boot_mesh")})
        owners,report = self.plan(rig)
        self.assertEqual(owners[0,0],dict.fromkeys(range(3),"brakelight_l"))
        self.assertEqual(report["0:0:1"]["mode"],"unlit")
        for x in (-.6,.6):
            i = len(self.layout)
            self.layout.append(dict(name="brakelight_m"+str(i-3),index=i,parent=1,pivot=(x,-2.,.7)))
        owners,report = self.plan(rig)
        self.assertEqual(report["0:0:1"]["joint"],"brakelight_m1")
        self.assertEqual(owners[0,0][3],"brakelight_m1")
        self.assertEqual(owners[0,0][0],"brakelight_l")

    def test_one_cluster_contains_both_rear_indicator_owners_in_either_vertex_order(self):
        for inner,outer in (([0,1,2],[3,4,5]),([3,4,5],[0,1,2])):
            with self.subTest(inner=inner):
                self.doc["meshes"][0]["_source_primitives"] = [5]
                self.doc["meshes"][0]["primitives"][0]["extras"]["gta5LightChannel"] = 7
                self.lamps = {"0:0:0":dict(material=0,yaw=180.,role="indicator",side="left")}
                self.regions = {"0:0:0":list(range(6))}
                self.layout = self.layout[:3]+[dict(name="indicator_lr",index=3,parent=0)]
                self.anchors[0,0] = dict.fromkeys(range(6),"indicator_lr")
                rig = SimpleNamespace(selected={},joints={"trunk":"boot_mesh"},
                                      fixed_glass={(0,5):dict.fromkeys(inner,"boot_mesh")})
                sections = {}
                owners,report = self.plan(rig, sections=sections)
                self.assertEqual(set(sections),set(report))
                self.assertEqual(sections["0:0:0"][1],outer)
                extra, = sections.keys()-self.lamps.keys()
                self.assertEqual(sections[extra][1],inner)
                self.assertEqual(owners[0,0],dict.fromkeys(outer,"indicator_lr"))
                self.assertEqual(report["0:0:0"]["joint"],"indicator_lr")
                self.assertEqual(sorted(r["mode"] for r in report.values()),["switch","unlit"])
                self.assertEqual(set(self.regions),{"0:0:0"})
                self.assertEqual(self.regions["0:0:0"],list(range(6)))
                self.assertEqual(len(self.anchors[0,0]),6)
                self.layout.append(dict(name="indicator_lr1",index=4,parent=1))
                owners,report = self.plan(rig)
                self.assertEqual(owners[0,0],{**dict.fromkeys(outer,"indicator_lr"),
                                               **dict.fromkeys(inner,"indicator_lr1")})

    def test_boot_cannot_leave_lens_on_chassis(self):
        rig=SimpleNamespace(selected={(1,0):"trunk"},joints={"trunk":"boot_mesh"})
        owners,report = self.plan(rig)
        self.assertNotIn((1,0),owners)
        self.assertEqual(report["1:0:0"]["mode"],"unlit")
        self.assertEqual(self.rows[-1]["shader"],"412da645")
        self.assertNotIn("emissiveTexture",self.mat[-1])

    def test_authored_colours_and_reflectors_are_not_overridden(self):
        self.rows[0]["authoredEmission"]=True
        self.assertFalse(self.plan()[1])
        self.rows[0].update(role="gloss",authoredEmission=False)
        self.assertFalse(self.plan()[1])
        self.manual["0:0:0"]=((0,0),0,[0,1,2],dict(role="brake",mask="Solid"))
        self.assertFalse(self.plan()[1])
        self.manual["0:0:0"][3]["mask"]="Native switch"
        self.assertEqual(set(self.plan()[1]),{"0:0:0"})
        self.assertTrue(self.rows[-1]["solidSignal"])
        self.layout.pop()
        with self.assertRaisesRegex(ValueError,"compatible native"):
            self.plan()

    def test_nested_mirror_does_not_replace_front_indicator(self):
        doc={"scenes":[{"nodes":[0]}],
             "nodes":[dict(name="door_dside_f",children=[1]),dict(children=[2]),
                      dict(name="indicator_lf",translation=[-.91,.6,-.6])]}
        bounds = np.array([[-1,-1,-2],[1,1,2]])
        cfg=dict(orientation=[0,0,0,1])
        self.assertEqual(imported(doc,cfg,bounds),{})
        doc["nodes"].append(dict(name="indicator_lf__vf_12",translation=[-.73,.3,-1.89]))
        doc["scenes"][0]["nodes"].append(3)
        np.testing.assert_allclose(imported(doc,cfg,bounds)["indicator_lf"],[-.73,.3,-1.89])
        for kind,side,expected in (("side","left","indicator_lm"), ("daytime","right","drlight_rf"),
                                   ("brake","center","brakelight_m"), ("tail","center","taillight_m")):
            self.assertEqual(joint_name(dict(role=kind,side=side)),expected)

    def test_verified_auxiliary_pair_follows_lid_and_keeps_body_pair(self):
        layout=self.layout
        layout.extend([dict(name="brakelight_m1",index=4,parent=1,pivot=[.45,-1.7,.32]),
                       dict(name="brakelight_m2",index=5,parent=2,pivot=[-.45,-1.7,.32])])
        rig=SimpleNamespace(selected={(1,0):"trunk"},joints={"trunk":"boot_mesh"})
        owners,report=self.plan(rig)
        self.assertEqual(set(owners[(0,0)].values()),{"brakelight_l"})
        self.assertEqual(set(owners[(1,0)].values()),{"brakelight_m2"})
        self.assertEqual(report["1:0:0"]["requested"],"brakelight_l")
        self.assertEqual(report["1:0:0"]["joint"],"brakelight_m2")
        self.assertEqual(len(self.anchors),1)
        self.assertNotIn((1,0),self.anchors)
        # A joint without authenticated deformation samples cannot be used.
        damage=SimpleNamespace(regions={0:0,1:1,2:1,3:0,4:1})
        _,records=surfaces(self.doc,{},dict(automotive=self.rows,materials=self.mat),
                           self.lamps,self.regions,self.anchors,{},self.manual,{},layout,rig,damage)
        self.assertIsNone(records["1:0:0"]["joint"])

    def test_secondary_switch_demands_opposite_matching_mounts_and_unique_function(self):
        from signal_lamps import socket
        p={"taillight_l":[-.7,-2.,.4],"taillight_m":[.34,-2.,.4],"taillight_m1":[-.34,-2.,.4]}
        m={"taillight_m":"trunk","taillight_m1":"trunk"}
        self.assertEqual(socket("taillight_l",None,p,m),"taillight_l")
        self.assertEqual(socket("taillight_l","trunk",p,m),"taillight_m1")
        self.assertIsNone(socket("reversinglight_l","trunk",p,m))
        self.assertIsNone(socket("taillight_l","trunk",p,{"taillight_m1":"trunk"}))
        for bad in ([0.,-2.,.4],[.6,-2.,.4],[-.34,-2.,.4],[.34,-1.,.4]):
            self.assertIsNone(socket("taillight_l","trunk",dict(p,taillight_m=bad),m))
        p["indicator_lr1"]=[-.4,-2.,.4]
        m["indicator_lr1"]="trunk"
        self.assertIsNone(socket("indicator_lm","trunk",p,m))
        self.assertEqual(socket("indicator_lr","trunk",p,m),"indicator_lr1")
        p["indicator_lr2"]=p["indicator_lr1"]
        m["indicator_lr2"]="trunk"
        self.assertIsNone(socket("indicator_lr","trunk",p,m))

    def test_door_skin_and_mirror_have_the_same_motion_root(self):
        from signal_lamps import _moving_owner
        layout=[dict(name=n,index=i,parent=p) for i,(n,p) in enumerate((
            ("chassis",65535),("door_dside_f",0),("door_dside_f_mesh",1),
            ("mirror_l",1),("indicator_lm",3),("door_pside_f",0)))]
        table={k:b for b in layout for k in (b["index"],b["name"])}
        self.assertEqual(_moving_owner("indicator_lm",table),_moving_owner("door_dside_f_mesh",table))
        self.assertNotEqual(_moving_owner("indicator_lm",table),_moving_owner("door_pside_f",table))

    def test_only_compatible_unorm_streams(self):
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            vertex_streams({},True,3)

    def test_native_vertex_layout_in_packed_buffers(self):
        from complex_drawable import DrawableWriter
        from reference_fragment import PHYSICAL, ReferenceFragment
        root=os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not root:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR for native lamp declarations")
        for tier in ("_hi","_mid"):
            f = ReferenceFragment(Path(root)/("phoenix"+tier+".zft"))
            writer=DrawableWriter(f,0)
            writer.high_detail=tier=="_hi"
            geom,_=writer.geometry([(0,0,0),(1,0,0),(0,1,0)],[(0,0,1)]*3,{},[0,1,2],281,0x29648098)
            vb=f.ptr(geom+8)
            start=struct.unpack_from("<Q",f.v,vb+24)[0]-PHYSICAL
            decl=f.ptr(vb+64)
            streams=struct.unpack_from("<20I",f.p,start)
            self.assertEqual({i for i,v in enumerate(streams) if v},{0,1,2,3,4,8,12,17})
            self.assertEqual(struct.unpack_from("<Q",f.v,decl+312)[0],(3<<10)|153)
            for slot,colour in ((1,0xffffffff if writer.high_detail else 0xff00ffff),(12,255)):
                offset=start+2*(streams[slot]>>8)
                self.assertEqual(struct.unpack_from("<3I",f.p,offset),(colour,)*3)
