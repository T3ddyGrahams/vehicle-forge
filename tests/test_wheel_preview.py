"""Shared source wheels live only in Studio's display list."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

import numpy as np

from viewport import scene, View, preview_config


def vehicle(scale=1., boxes=True):
    data = bytearray()
    doc = dict(nodes=[dict(name="frame",scale=[scale]*3,children=[])],
               scenes=[dict(nodes=[0])], meshes=[],accessors=[],bufferViews=[])

    def mesh(*surfaces):
        primitives = []
        for slot, verts in surfaces:
            key = len(doc["accessors"])
            primitives.append(dict(material=slot,attributes=dict(POSITION=key)))
            doc["accessors"].append(dict(bufferView=key,componentType=5126,count=len(verts),type="VEC3"))
            doc["bufferViews"].append(dict(buffer=0,byteOffset=len(data),byteLength=12*len(verts)))
            data.extend(np.asarray(verts,dtype="<f4").tobytes())
        doc["meshes"].append(dict(primitives=primitives))
        return len(doc["meshes"])-1

    def ring(r,w):
        t = np.linspace(0,2*np.pi,25)
        left,right = [np.column_stack((np.full(len(t),x),r*np.sin(t),r*np.cos(t))) for x in (-w/2,w/2)]
        return np.stack((left[:-1],right[:-1],left[1:],left[1:],right[:-1],right[1:]),axis=1).reshape(-1,3)

    def add(**node):
        doc["nodes"][0]["children"].append(len(doc["nodes"]))
        doc["nodes"].append(node)

    body = mesh((0,[[-.96,.2,-2.14],[.96,.2,2.14],[0,1.35,0]]))
    add(name="body",mesh=body)
    tire, rotor = (1,ring(.32,.22)), (2,ring(.18,.024))
    wheel = mesh(tire,rotor)
    fixed = mesh((3,[[0,.1,.1],[.02,.12,.12],[0,-.07,.15]]))
    mesh(rotor)
    for k in ("lf","rf","lr","rr"):
        front = k[1]=="f"
        point = [(-1 if k[0]=="l" else 1)*(.78 if front else .75),.32,-1.2 if front else 1.3]
        extra = dict(discDimensions=[.22 if front else .295,.64,.64]) if boxes else {}
        add(name="wheel_"+k,translation=point[:],extras=extra,**({"mesh":wheel} if front else {}))
        add(name="hub_"+k,translation=point[:],mesh=fixed)
    return doc,bytes(data)


class WheelPreview(unittest.TestCase):
    def test_lighting_and_main_source_views_keep_shared_wheels_without_changing_donor_mode(self):
        doc, data = vehicle()
        cfg = dict(wheel_source="native", wheels={n: dict(node="wheel_"+n) for n in ("lf","rf","lr","rr")})
        original = deepcopy(cfg)
        shown, _ = scene(doc, data, preview_config(cfg, 0), 0)
        self.assertEqual(shown.wheel_instances, {"lr":"lf","rr":"rf"})
        for tier in (1, 2, 3):
            self.assertIs(preview_config(cfg, tier), cfg)
        self.assertEqual(cfg, original)

    def test_staggered_wheels_preserve_keys_brakes_and_source(self):
        for scale in (.001,1,1000):
            doc,data = vehicle(scale)
            cfg = dict(wheel_source="imported",anchor_only=["lr","rr"])
            before = deepcopy((doc,cfg))
            keys,frame = [],[]
            parts,dims = scene(doc,data,cfg,0,keys=keys,frame=frame)
            self.assertEqual(parts.wheel_instances,{"lr":"lf","rr":"rf"})
            self.assertEqual(len(parts),13)
            self.assertEqual([len(x) for x in (keys,parts.source,parts.wheels)],[len(parts)]*3)
            self.assertEqual(sum(m==3 for _,m,*_ in parts),4)
            for k,src in (("lr",2),("rr",4)):
                i, = [j for j,corner in enumerate(parts.wheels) if corner==k and parts[j][1]==1]
                self.assertEqual(keys[i],(src,0))
                self.assertEqual(keys[i+1],(src,1))
                points = (parts[i][2]*max(dims)/3.1+np.mean(frame,axis=0))/scale
                np.testing.assert_allclose(np.ptp(points,axis=0),[.295,.64,.64],atol=1.e-6)
                np.testing.assert_allclose(points.mean(0),[-.75 if k=="lr" else .75,.32,1.3],atol=1.e-6)
                self.assertAlmostEqual(np.ptp(parts[i+1][2][:,0])*max(dims)/3.1/scale,.024,places=5)
                view = SimpleNamespace(parts=parts,part_keys=keys,selection={("anchor",k)})
                self.assertTrue(View.part_selected(view,i))
                self.assertFalse(View.part_selected(view,keys.index((src,0))))
            self.assertEqual((doc,cfg),before)

    def test_thumbnail_and_missing_box_use_confirmed_hubs(self):
        doc,data = vehicle(boxes=False)
        parts,_ = scene(doc,data,{},0)
        self.assertEqual(parts.wheel_instances,{"lr":"lf","rr":"rf"})

    def test_authored_wheel_wins_and_opposite_sibling_keeps_winding(self):
        doc,data = vehicle()
        doc["nodes"][6]["mesh"] = 1
        keys = []
        parts,_ = scene(doc,data,{},0,keys=keys)
        self.assertEqual(parts.wheel_instances,{"rr":"lr"})
        self.assertEqual(keys[-2],(6,0))
        np.testing.assert_array_equal(parts[-2][-1][:3],[0,1,2])
        self.assertGreater(np.linalg.det(parts.source[-2][1]),0)
        doc["nodes"][8]["mesh"] = 1
        self.assertFalse(scene(doc,data,{},0)[0].wheel_instances)

    def test_single_drawable_serves_four_measured_sockets(self):
        doc,data = vehicle()
        del doc["nodes"][4]["mesh"]
        parts,_ = scene(doc,data,{},0)
        self.assertEqual(parts.wheel_instances,{"rf":"lf","lr":"lf","rr":"lf"})
        self.assertEqual(sum(m==1 for _,m,*_ in parts),4)
        self.assertEqual(sum(m==3 for _,m,*_ in parts),4)

    def test_merged_rear_tires_are_not_duplicated(self):
        from viewport import array
        doc,data = vehicle()
        points = array(doc,data,1)
        rear = np.concatenate([points+doc["nodes"][i]["translation"] for i in [6,8]])
        key = len(doc["accessors"])
        doc["nodes"][0]["children"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(mesh=len(doc["meshes"])))
        doc["meshes"].append(dict(primitives=[dict(attributes={"POSITION":key})]))
        doc["accessors"].append(dict(bufferView=key,componentType=5126,count=len(rear),type="VEC3"))
        doc["bufferViews"].append(dict(buffer=0,byteOffset=len(data),byteLength=12*len(rear)))
        data += rear.astype("<f4").tobytes()
        self.assertFalse(scene(doc,data,{},0)[0].wheel_instances)

    def test_separate_rear_rotor_stays_single(self):
        doc,data = vehicle()
        doc["nodes"][9]["mesh"] = 3
        parts,_ = scene(doc,data,{},0)
        self.assertEqual(sum(m==2 for _,m,*_ in parts),4)
        self.assertEqual(sum(m==1 for _,m,*_ in parts),4)

    def test_no_guessing_from_bad_or_duplicate_mounts(self):
        for bad in ("offset","duplicate","dimensions","no_mesh"):
            doc,data = vehicle()
            nodes = doc["nodes"]
            if bad=="offset":nodes[9]["translation"][0] += .4
            if bad=="duplicate":
                nodes[0]["children"].append(len(nodes))
                nodes.append(deepcopy(nodes[9]))
            if bad=="dimensions":nodes[8]["extras"]["discDimensions"] = [0,.5,.5]
            if bad=="no_mesh":
                for i in [2,4]:nodes[i]["mesh"] = 2
            self.assertFalse(scene(doc,data,{},0)[0].wheel_instances,bad)

    def test_existing_separate_geometry_and_native_filter(self):
        doc,data = vehicle()
        for i in (6,8):
            doc["nodes"][0]["children"].append(len(doc["nodes"]))
            doc["nodes"].append(dict(mesh=1,translation=doc["nodes"][i]["translation"]))
        self.assertFalse(scene(doc,data,{},0)[0].wheel_instances)
        doc,data = vehicle()
        cfg = dict(wheel_source="native",wheels={k:dict(node="wheel_"+k) for k in ("lf","rf","lr","rr")})
        self.assertFalse(scene(doc,data,cfg,0)[0].wheel_instances)
