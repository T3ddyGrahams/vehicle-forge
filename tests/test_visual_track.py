"""Visual track fit preserves the body, suspension and original wheel thickness."""
from copy import deepcopy
import unittest

import numpy as np

from complex_drawable import DRAWABLE_TIERS, parts, scene_instances
from vehicle_scene import IDENTITY
from wheel_assembly import CORNERS, visual_mounts
from wheel_fit import axial_fit, resolve


def scene():
    doc = dict(nodes=[], meshes=[], materials=[], scenes=[dict(nodes=[])],
               bufferViews=[], accessors=[])
    blob = bytearray()
    for i,(r,w) in enumerate(((.35,.27),(.26,.22),(.19,.035),(.215,.096))):
        points = np.array([[-w/2,-r,0],[-w/2,0,r],[-w/2,r,0],
                           [w/2,r,0],[w/2,0,-r],[w/2,-r,0]],dtype="<f4")
        doc["bufferViews"].append(dict(buffer=0,byteOffset=len(blob),byteLength=points.nbytes))
        blob.extend(points.tobytes())
        doc["accessors"].append(dict(bufferView=i,componentType=5126,count=6,type="VEC3"))
        doc["meshes"].append(dict(primitives=[dict(attributes={"POSITION":i},material=i)]))
        doc["materials"].append({})
    cfg = dict(orientation=[0,0,0,1],wheels={},wheel_source="imported",uniform_fit=True)
    ref = dict(wheel_mounts=[],drawable=dict(skeleton=[]))
    bones = ref["drawable"]["skeleton"]
    for c in sorted(CORNERS):
        front = c[1]=="f"
        side = 1 if c[0]=="r" else -1
        z = -1.3 if front else 1.3
        name = "wheel_"+c
        j = len(doc["nodes"])
        cfg["wheels"][c] = dict(node=name,point=[0,0,0])
        doc["scenes"][0]["nodes"].append(j)
        doc["nodes"].append(dict(name=name,children=list(range(j+1,j+5)),
                                 translation=[side*(.86 if front else .78),0,z]))
        for i,role in enumerate(("tyre","rim","Brake_Disc","caliper")):
            doc["nodes"].append(dict(name=role,mesh=i))
        ref["wheel_mounts"].append(dict(bone=name,centre=[.8*side,-z,0]))
        k = len(bones)
        # Right caliper is attached to camber. Left has an authored stationary
        # carrier with its own offset already accounted for by inverse binding.
        for prefix in ("camber","wheel","hub","spacer_wheel","caliper"):
            matrix = np.eye(4)
            if not front:
                cs,sn=np.cos(.03),np.sin(.03)
                matrix[0,:3],matrix[2,:3]=[cs,0,sn],[-sn,0,cs]
            matrix[3,:3]=[side*(.78 if prefix=="caliper" else .8),-z,0]
            parent = k+2 if prefix=="caliper" and side>0 else k
            bones.append(dict(name=prefix+"_"+c,index=len(bones),parent=parent,
                              bind_matrix=matrix.ravel().tolist()))
    return doc,blob,cfg,ref


class TrackFit(unittest.TestCase):
    def test_move_each_visual_family_once_along_its_rolling_axis_in_every_tier(self):
        doc,blob,cfg,ref = scene()
        before = deepcopy(ref)
        assembly = resolve(doc,blob,cfg,"independent",ref)
        preview = resolve(doc,blob,cfg,"independent",ref,source_preview=True)
        self.assertEqual(preview.axial_offsets,assembly.axial_offsets)
        self.assertEqual(set(assembly.axial_offsets),CORNERS)
        bones = ref["drawable"]["skeleton"]
        targets = visual_mounts(ref,assembly)
        for c,delta in assembly.axial_offsets.items():
            joint = next(b for b in bones if b["name"]==assembly.render_joints[c])
            axis = np.asarray(joint["bind_matrix"]).reshape(4,4)[0,:3]
            np.testing.assert_allclose(np.cross(axis,delta),0,atol=1.e-10)
            self.assertAlmostEqual(targets["wheel_"+c][0],assembly.diagnostics[c]["center"][0])
        self.assertEqual(scene_instances(doc,cfg,ref,placement_only=True,assembly=assembly), IDENTITY)
        for _,grid in DRAWABLE_TIERS:
            emitted = list(parts(doc,blob,cfg,ref,grid,assembly=assembly))
            self.assertEqual(len(emitted),16)
            for points,_,_,_,joint,slot in emitted:
                name = bones[joint]["name"]
                c = name[-2:]
                self.assertEqual(name,(("caliper_" if c[0]=="l" else "camber_")+c
                                      if slot==3 else assembly.render_joints[c]))
                xyz = np.asarray(points)
                mid = (xyz.min(axis=0)+xyz.max(axis=0))*.5
                np.testing.assert_allclose(mid,targets["wheel_"+c],atol=1.e-7)
                self.assertAlmostEqual(np.ptp(xyz[:,0]),(.27,.22,.035,.096)[slot])
        self.assertEqual(ref,before)
        self.assertFalse(list(parts(doc,blob,dict(cfg,wheel_source="native"),ref,0)))

    def test_skip_missing_evidence_and_unreasonable_offsets_as_an_axle_pair(self):
        doc,blob,cfg,ref = scene()
        fitted = resolve(doc,blob,cfg,"independent",ref)
        original = fitted._replace(axial_offsets=None)
        mixed = original._replace(components=("tyres","rims","calipers"))
        self.assertIs(axial_fit(mixed,IDENTITY,ref),mixed)
        for failure in ("off_axis","overhang","mismatch","no_bind","incomplete"):
            with self.subTest(failure):
                test = deepcopy(ref)
                inputs = deepcopy(original)
                mount = next(v for v in test["wheel_mounts"] if v["bone"]=="wheel_rf")
                if failure=="off_axis":mount["centre"][2]+=.2
                if failure=="overhang":mount["centre"][0]=.6
                if failure=="mismatch":mount["centre"][0]=.88
                if failure=="no_bind":
                    joint=next(b for b in test["drawable"]["skeleton"] if b["name"]=="spacer_wheel_rf")
                    del joint["bind_matrix"]
                if failure=="incomplete":
                    inputs.diagnostics["rf"]["families"]["tyres"]["bounds"][1][1]=.1
                self.assertEqual(set(axial_fit(inputs,IDENTITY,test).axial_offsets),{"lr","rr"})
