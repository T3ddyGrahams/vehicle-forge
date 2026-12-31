"""Preserve original wheel carriers, avoid generic assumptions for measured bodies."""
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

import numpy as np
from donor_deformation import _single_owner, rigid_samples
from donor_probe import stock_tiers
from native_preflight import check_wheel_sections
from physics_pose import _spring_parent
from vehicle_fit import fit_leaf_scales
from wheel_assembly import CORNERS, brake_carriers
from wheel_kinematics import verify_kinematics


class NativeMounts(unittest.TestCase):
    def test_native_four_lane_sections_only_admit_proven_rigid_wheel_vertices(self):
        f=SimpleNamespace(v=bytearray(320),p=bytearray(256))
        for channel,slot,width,codec,fmt,pos in ((16,6,4,0x26,28,128),(20,8,8,0x4a,12,152)):
            struct.pack_into("<I",f.p,4*slot,(pos//2<<8)|codec)
            struct.pack_into("<I",f.v,4*channel,pos)
            f.v[208+channel]=width
            f.v[260+channel]=fmt
        f.p[128:136]=bytes((255,0,0,0,254,1,0,0))
        values=np.array([0x812d,0x8010],"<u8")
        ids=np.array([[301,0,0,0],[16,18,0,0]],"<u2")
        def read():
            return _single_owner(f,0,0,len(f.p),2,ids,values,{301})
        self.assertEqual(read().tolist(),[True,False])
        f.p[128:130]=bytes([252,3])
        with self.assertRaisesRegex(ValueError,"rigid owner"):
            read()
        f.p[128:130]=bytes([255,0])
        values[0]=0x8010
        with self.assertRaisesRegex(ValueError,"membership"):
            read()
        f.v[260+16]=0
        with self.assertRaisesRegex(ValueError,"weight stream"):
            read()

    def test_reject_mechanical_descendants_under_a_brake_socket(self):
        from vehicle_fit import brake_auxiliary
        names=["chassis","brakedisc_rf","tempbrakedisc_rf","other"]
        self.assertEqual(brake_auxiliary(names,[None,0,1,0],1),2)
        for parents in ([None,0,1,1],[None,0,1,2],[None,0,0,1]):
            with self.assertRaisesRegex(ValueError,"leaf"):
                brake_auxiliary(names,parents,1)

    def test_brake_carrier_requires_a_stationary_steered_frame(self):
        skeleton=[]
        for c in sorted(CORNERS):
            base=len(skeleton)
            for i,role in enumerate(("camber","wheel","hub","caliper")):
                if c=="lr" and role=="caliper":
                    continue
                parent=None if not i else base
                if c=="rf" and role=="caliper":
                    parent=base+2
                skeleton.append(dict(name=role+"_"+c,index=base+i,parent=parent))
        fixed=brake_carriers(skeleton)
        self.assertEqual(fixed,dict(lf="caliper_lf",rf="camber_rf",lr="camber_lr",rr="caliper_rr"))
        expected={"wheel_"+c for c in CORNERS}|set(fixed.values())
        check_wheel_sections(expected,"imported",["rims","calipers"],carriers=fixed)
        with self.assertRaisesRegex(ValueError,"caliper sections"):
            check_wheel_sections(expected|{"caliper_rf"},"imported",["rims","calipers"],carriers=fixed)
        with self.assertRaisesRegex(ValueError,"stationary brake carrier"):
            brake_carriers([b for b in skeleton if b["name"]!="camber_rf"])

    def test_independent_springs_can_be_attached_to_the_grandparent(self):
        blocks=np.zeros((4,9),dtype="<u2")
        blocks[:,7]=(65535,0,1,0)
        grid=SimpleNamespace(blocks=blocks,owner=np.array([0,1,2,3]))
        links=np.zeros((2,4),"<u2")
        self.assertEqual(_spring_parent(grid,2,links),0)
        links[:,0]=1
        self.assertEqual(_spring_parent(grid,2,links),1)
        for indices in ((1,0),(2,2),(3,3),(4,4)):
            with self.assertRaises(ValueError):
                links[:,0]=indices
                _spring_parent(grid,2,links)
        links[:,0]=0
        blocks[1,7]=2
        with self.assertRaisesRegex(ValueError,"ancestor"):
            _spring_parent(grid,2,links)

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"),"locally prepared donor streams required")
    def test_measured_socket_check_rejects_moved_hubs_and_scaled_imported_brakes(self):
        packs=Path(os.environ["FORGE_TEST_PACKS"])
        for k in ("buccaneer","cypher","neon","riata","bandito","comet7","outlaw"):
            with self.subTest(donor=k):
                _,f,ref=next(stock_tiers(packs,k))
                lookup={j["name"]:j["index"] for j in ref["drawable"]["skeleton"]}
                owners={lookup["wheel_"+c] for c in CORNERS}
                rows=rigid_samples(f,0,weighted_wheels=owners)
                self.assertLessEqual(owners,{int(k) for ids,_,_ in rows for k in np.unique(ids)})
                verify_kinematics(f,ref,None,imported_components={"rims","tyres"})
                f.v=bytearray(fit_leaf_scales(f.v,{"brakedisc_lf":.82,"brakedisc_rf":.74}))
                verify_kinematics(f,ref,None,imported_components={"rims","tyres"})
                with self.assertRaisesRegex(ValueError,"modified native"):
                    verify_kinematics(f,ref,None,imported_components={"rims","tyres","brakediscs"})
                ref["drawable"]["skeleton"][lookup["hub_rf"]]["bind_matrix"][13]+=.002
                with self.assertRaisesRegex(ValueError,"modified native"):
                    verify_kinematics(f,ref,None,imported_components={"rims","tyres"})
