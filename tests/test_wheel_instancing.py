"""Source wheels must survive into the common geometry, fit and ownership plan."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from complex_drawable import scene_nodes
from fit_scene import auto_fit, upgrade_automatic_hubs
from glb_geometry import GeometryDocument, read_geometry_source, rows
from light_assignments import fingerprint
from test_recovery import scene
from test_wheel_preview import vehicle
from wheel_assembly import classify, plan
from wheel_instancing import materialize


def config(doc,data):
    return auto_fit(doc,data,dict(wheel_source="native",orientation=[0,0,0,1]))


def instance(doc,data):
    doc=GeometryDocument(deepcopy(doc))
    doc.setdefault("materials",[{} for _ in range(4)])
    before=fingerprint(doc,data)
    result=materialize(doc,data)
    if before!=fingerprint(doc,result):
        raise AssertionError("Reconstruction broke source lighting identity")
    return doc,result


class WheelInstances(unittest.TestCase):
    def test_staggered_dimensions_bind_shared_components_and_keep_native_choice(self):
        for units in (.001,1,1000):
            source,data=vehicle(units)
            doc,b=instance(source,data)
            self.assertEqual(doc._recovered_wheels,{"lr":"lf","rr":"rf"})
            self.assertIs(data,b)
            self.assertEqual(len(doc["accessors"]),len(source["accessors"]))
            self.assertNotIn("children",source["nodes"][6])
            cfg=config(doc,b)
            self.assertFalse(cfg["anchor_only"])
            resolved=plan(doc,b,dict(cfg,wheel_source="imported"))
            self.assertEqual(resolved.components,("brakediscs","calipers","tyres"))
            for k,entry in resolved.diagnostics.items():
                families=entry["families"]
                self.assertAlmostEqual(families["tyres"]["width"]/units,.295 if k[1]=="r" else .22,places=5)
                self.assertAlmostEqual(families["brakediscs"]["width"]/units,.024,places=5)
                self.assertEqual(len(entry["primitives"]),3)
            visible=[n for n,_,corner in scene_nodes(doc,dict(cfg,wheel_source="native"))[0] if not corner]
            self.assertEqual(visible,[1])

    def test_mirrored_singleton_preserves_handedness_without_double_reflection(self):
        for boxes in (False,True):
            source,data=vehicle(boxes=boxes)
            del source["nodes"][4]["mesh"]
            source["nodes"][4]["scale"]=[-1,1,1]
            doc,b=instance(source,data)
            self.assertEqual(doc._recovered_wheels,{"rf":"lf","lr":"lf","rr":"lf"})
            resolved=plan(doc,b,dict(config(doc,b),wheel_source="imported"))
            for k,entry in resolved.diagnostics.items():
                for p in entry["primitives"]:
                    if p["owner"]=="wheel":
                        self.assertFalse(p["mirrored"])
            # Edits to the resolved document or blob must still invalidate the digest.
            token=fingerprint(doc,b)
            self.assertNotEqual(token,fingerprint(doc,bytes(b)+bytes(1)))
            doc["nodes"][1]["name"]="renamed"
            self.assertNotEqual(token,fingerprint(doc,b))

    def test_no_replacement_of_authored_geometry_or_contradictory_sockets(self):
        for case in ("all","wrong position","wrong diameter","extra axle","duplicate","no wheels"):
            d,b=vehicle()
            if case=="all":
                for n in (6,8):d["nodes"][n]["mesh"]=1
            if case=="wrong position":d["nodes"][7]["translation"][2]+=.4
            if case=="wrong diameter":d["nodes"][6]["extras"]["discDimensions"]=[.23,1,.2]
            if case in ("extra axle","duplicate"):
                d["nodes"][0]["children"].append(len(d["nodes"]))
                d["nodes"].append(dict(name="wheel_lm1" if case=="extra axle" else "hub_rr"))
            if case=="no wheels":
                for n in (2,4):del d["nodes"][n]["mesh"]
            doc,data=instance(d,b)
            self.assertFalse(hasattr(doc,"_recovered_wheels"),case)
            self.assertIs(data,b)

    def test_real_rotor_takes_precedence_over_reused_rotor(self):
        d,b=vehicle()
        d["nodes"][9]["mesh"]=3
        doc,b=instance(d,b)
        resolved=plan(doc,b,dict(config(doc,b),wheel_source="imported"))
        self.assertEqual(sum(p["families"]==["brakediscs"] for p in resolved.diagnostics["rr"]["primitives"]),1)

    def test_old_automatic_project_can_select_imported_without_rebuilding_source(self):
        d,b=vehicle()
        d["materials"]=[{} for _ in range(4)]
        old=dict(config(d,b),wheel_source="native")
        self.assertEqual(set(old["anchor_only"]),{"lr","rr"})
        doc,b=instance(d,b)
        for manual in (True,False):
            edited=deepcopy(old)
            if manual:edited["import_mode"]="manual"
            else:edited["wheels"]["lr"]["point"][0]+=.01
            saved=deepcopy(edited)
            self.assertFalse(upgrade_automatic_hubs(doc,b,edited))
            self.assertEqual(edited,saved)
        self.assertTrue(upgrade_automatic_hubs(doc,b,old))
        self.assertFalse(old["anchor_only"])
        self.assertEqual(old["wheel_source"],"native")
        self.assertFalse(upgrade_automatic_hubs(doc,b,old))

    def test_deep_centre_lock_requires_thin_concentric_band_inside_a_caliper(self):
        t=np.linspace(0,2*np.pi,36,endpoint=False)
        xyz=np.array([(x,r*np.sin(a),r*np.cos(a))
                      for r,x in ((.18,-.045),(.18,-.021),(.04,-.16)) for a in t])
        self.assertEqual(classify("wheel",xyz,.34),{"rims"})
        self.assertEqual(classify("wheel",xyz,.34,calipers=[(-.08,.02,.1,.22)]),{"brakediscs"})
        self.assertEqual(classify("wheel",xyz,.34,calipers=[(-.08,.02,.1,.17)]),{"rims"})

    def test_disjoint_tires_keep_both_uv_sets_normals_and_colour_bytes(self):
        d,b=scene(4,1,True)
        d["asset"]={"version":"2.0"}
        p=d["meshes"][-1]["primitives"][0]
        count=d["accessors"][p["attributes"]["POSITION"]]["count"]
        data=bytearray(b)
        for name,kind,ct,arity in (("TEXCOORD_0","VEC2",5126,2),("TEXCOORD_1","VEC2",5126,2),
                                  ("COLOR_0","VEC4",5121,4),("NORMAL","VEC3",5126,3)):
            a=np.arange(count*arity).astype("<f4" if ct==5126 else "u1")
            p["attributes"][name]=len(d["accessors"])
            d["accessors"].append(dict(componentType=ct,bufferView=len(d["bufferViews"]),
                                       type=kind,normalized=ct!=5126,count=count))
            d["bufferViews"].append(dict(buffer=0,byteOffset=len(data),byteLength=a.nbytes))
            data.extend(a.tobytes())
        d["buffers"]=[dict(uri="wheel.bin",byteLength=len(data))]
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/"model.gltf"
            src.write_text(json.dumps(d))
            src.with_name("wheel.bin").write_bytes(data)
            doc,blob=read_geometry_source(src)
            self.assertEqual(src.with_name("wheel.bin").read_bytes(),data)
        old=dict(config(d,data),wheel_source="native")
        self.assertTrue(upgrade_automatic_hubs(doc,blob,old))
        cfg=config(doc,blob)
        self.assertEqual(len(set(w["node"] for w in cfg["wheels"].values())),4)
        self.assertFalse(cfg["anchor_only"])
        plan(doc,blob,dict(cfg,wheel_source="imported"))
        for attr,key in p["attributes"].items():
            a=d["accessors"][key]
            def values(source,stream,i):
                return rows(source,stream,i,a["type"],(a["componentType"],),normalized=a.get("normalized",False))
            found=[]
            for n in doc["nodes"]:
                if "sourceWheelNode" not in n.get("extras",{}):
                    continue
                prim=doc["meshes"][n["mesh"]]["primitives"][0]
                found.extend(values(doc,blob,prim["attributes"][attr]))
            self.assertCountEqual(values(d,data,key),found)

    def test_cross_corner_triangle_refuses_to_cut_merged_source(self):
        d,b=scene(4,1,True)
        ij=np.arange(d["accessors"][-1]["count"],dtype="<u4")
        ij[0],ij[-1]=ij[-1],ij[0]
        d["meshes"][-1]["primitives"][0]["indices"]=len(d["accessors"])
        d["accessors"].append(dict(bufferView=len(d["bufferViews"]),count=len(ij),componentType=5125,type="SCALAR"))
        d["bufferViews"].append(dict(buffer=0,byteOffset=len(b),byteLength=ij.nbytes))
        result,_=instance(d,bytes(b)+ij.tobytes())
        self.assertFalse(hasattr(result,"_recovered_wheels"))
