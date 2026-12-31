"""Exact mirror repeater evidence across UV seams and shared trim primitives."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
from complex_drawable import parts
from light_assignments import analyze_emitters
from panel_lod import PanelDetail
from signal_lamps import requirements, surfaces
from signal_pairs import recover
from vehicle_lighting import bindings
from vehicle_scene import IDENTITY


def fixture(reverse=False):
    """One labelled door signal. Its opposite sits inside a mixed static mesh."""
    blob = bytearray()
    doc = dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
               nodes=[dict(name="chassis",children=[1,4,6]),
                      dict(name="door_left",children=[2,3]),
                      dict(name="turn indicator",mesh=0),dict(name="lens_a",mesh=1),
                      dict(name="door_right",children=[5]),dict(name="lens_b",mesh=2),
                      dict(name="mixed trim",mesh=3)],scenes=[dict(nodes=[0])],
               materials=[dict(name="indicator",emissiveTexture=dict(index=0),
                               emissiveFactor=[1.,.5,.1]),dict(name="cover"),dict(name="trim")],
               meshes=[],accessors=[],bufferViews=[])
    if reverse:
        doc["nodes"][1]["name"],doc["nodes"][4]["name"]="door_right","door_left"

    def accessor(values,shape):
        index = len(doc["accessors"])
        scalar = shape=="SCALAR"
        values = np.asarray(values,dtype="<u4" if scalar else "<f4")
        doc["accessors"].append(dict(type=shape,componentType=5125 if scalar else 5126,
                                      bufferView=index,count=len(values)))
        doc["bufferViews"].append(dict(buffer=0,byteLength=values.nbytes,byteOffset=len(blob)))
        blob.extend(values.tobytes())
        return index

    def add(pts,uv,tri,mat,extra=None):
        attrs = dict(POSITION=accessor(pts,"VEC3"),TEXCOORD_0=accessor(uv,"VEC2"))
        prim = dict(attributes=attrs,indices=accessor(tri.ravel(),"SCALAR"),material=mat,extras=extra or {})
        doc["meshes"].append(dict(primitives=[prim],_source_primitives=[mat+3]))

    sign = 1 if reverse else -1
    pts = np.array([[sign,y,z] for y in (.50,.52) for z in (-.45,-.4,-.35)])
    uv = np.array([[u,v] for v in (.3,.6) for u in (.2,.4,.6)])
    faces = np.array([[0,1,3],[1,4,3],[1,2,4],[2,5,4]])
    # Split the pilot at a seam. The opposite retains a single shared edge.
    add(pts[faces.ravel()],uv[faces.ravel()],np.arange(12),0,dict(gta5LightChannel=6 if reverse else 5))
    add(pts,uv,faces,1)
    target = pts*[-1,1,1]
    add(target,uv,faces[:,::-1],1)
    extras = np.array([[0.,0.,-2.],[0.,1.,2.],[.05,.5,0.]])
    add(np.vstack([extras,target]),np.vstack([np.zeros((3,2)),uv]),
        np.vstack([[0,1,2],faces[:,::-1]+3]),2)
    rows = [dict(name="indicator",role="light",shader="5a693bbe",emission=[1.,.5,.1],notes=[]),
            dict(name="cover",role="glass",shader="fa9cc069",emission=[0.,0.,0.],notes=[]),
            dict(name="trim",role="matte",shader="412da645",emission=[0.,0.,0.],notes=[])]
    config = dict(orientation=[0,0,0,1],wheels={})
    return doc,blob,config,rows


def view(doc,blob,index):
    spec = doc["accessors"][index]
    offset = doc["bufferViews"][index]["byteOffset"]
    count = spec["count"]
    components = {"SCALAR":1,"VEC2":2,"VEC3":3}[spec["type"]]
    return np.frombuffer(blob,"<u4" if components==1 else "<f4",count*components,offset).reshape(count,-1)


def scene():
    names = [("chassis",None),("door_dside_f",0),("door_pside_f",0),("indicator_lm",1),
             ("indicator_rm",2),("indicator_lm_glass",3),("indicator_rm_glass",4)]
    bones = [dict(name=n,index=i,parent=p,pivot=[0.,0.,0.]) for i,(n,p) in enumerate(names)]
    rig = Rig(selected={(2,3):"door_left",(3,4):"door_left",(5,4):"door_right"},
              joints={"door_left":"door_dside_f","door_right":"door_pside_f"})
    damage = SimpleNamespace(regions={0:0,1:1,2:2,3:1,4:2,5:1,6:2})
    return bones,rig,damage


class ReflectedIndicators(unittest.TestCase):
    def setUp(self):
        self.doc,self.blob,self.cfg,self.rows=fixture()
        self.plan=analyze_emitters(None,self.doc,self.blob,self.cfg,self.rows)
        self.bones,self.rig,self.damage=scene()

    def detect(self,manual=None):
        return recover(self.doc,self.blob,self.cfg,self.rows,self.plan["lamps"],self.plan["regions"],
                       manual or {},self.plan["bounds"])

    def assign(self):
        data = self.plan
        anchors = bindings(data["lamps"],self.rows,self.bones,data["regions"])
        slots = {}
        app = dict(automotive=list(self.rows),materials=list(self.doc["materials"]))
        owners,report = surfaces(self.doc,self.cfg,app,data["all_emitters"],data["regions"],anchors,
                                data["rear"],data["manual"],slots,self.bones,self.rig,self.damage)
        return owners,report,app,slots,anchors

    def test_exact_reflection_keeps_atlas_source_ids_and_single_projector(self):
        before = deepcopy(self.doc),bytes(self.blob)
        owners,report,app,slots,anchors = self.assign()
        self.assertEqual((self.doc,bytes(self.blob)),before)
        self.assertEqual(set(self.plan["lamps"]),{"2:0:0"})
        self.assertEqual(set(self.plan["all_emitters"]),{"2:0:0","6:0:3"})
        self.assertNotIn((6,0),anchors)
        self.assertEqual(owners[6,0],dict.fromkeys(range(3,9),"indicator_rm"))
        self.assertEqual(set(slots[6,0]),set(range(3,9)))
        self.assertEqual(report["6:0:3"]["pairedFrom"],"2:0:0")
        self.assertIsNone(report["6:0:3"]["channel"])
        slot=report["2:0:0"]["slot"]
        self.assertEqual(report["6:0:3"]["slot"],slot)
        self.assertEqual(app["materials"][slot]["emissiveTexture"],{"index":0})
        self.assertFalse(app["automotive"][slot]["solidSignal"])
        self.assertEqual(app["materials"][2],self.doc["materials"][2])
        panels = {"door_left":{(2,3),(3,4)},"door_right":{(5,4)}}
        wanted = requirements(self.doc,self.cfg,self.rows,self.plan,panels)
        self.assertEqual([(r["part"],r["name"]) for r in wanted],
                         [("door_left","indicator_lm"),("door_right","indicator_rm")])
        panels.clear()
        self.assertEqual(len(requirements(self.doc,self.cfg,self.rows,self.plan,panels)),1)

    def test_right_labelled_source_can_prove_the_left_counterpart(self):
        doc,blob,cfg,rows=fixture(reverse=True)
        data=analyze_emitters(None,doc,blob,cfg,rows)
        self.assertEqual(data["all_emitters"]["6:0:3"]["side"],"left")
        self.assertEqual(data["regions"]["6:0:3"],list(range(3,9)))
        self.assertNotIn("6:0:3",data["lamps"])

    def test_missing_door_controller_retains_trim_on_its_physical_door(self):
        # Same name on the body is not an actuator for the mirror.
        self.bones[4]["parent"]=0
        owners,report,app,slots,_=self.assign()
        self.assertEqual(owners[6,0],dict.fromkeys(range(3,9),"door_pside_f"))
        self.assertNotIn((6,0),slots)
        self.assertEqual(report["6:0:3"]["mode"],"unlit")
        self.assertEqual(report["6:0:3"]["slot"],2)
        self.assertNotIn("emissiveTexture",app["materials"][2])
        del self.damage.regions[2]
        self.assertNotIn((6,0),self.assign()[0])

    def test_never_take_a_pane_a_moving_part_or_an_unconfirmed_hinge(self):
        self.rig.panes[(6,5)]="window_rf"
        self.assertNotIn((6,0),self.assign()[0])
        self.rig.panes.clear()
        self.rig.selected[6,5]="trunk"
        self.assertNotIn((6,0),self.assign()[0])
        del self.rig.selected[6,5]
        self.rig.selected[5,4]="door_left"
        self.assertNotIn((6,0),self.assign()[0])

    def test_manual_edits_on_either_piece_or_cover_prevent_recovery(self):
        for i in (2,3,5,6):
            with self.subTest(node=i):
                self.assertIsNone(self.detect({"edit":((i,0),0,[0],dict(role="ignore"))}))
        for label in ("indicator","trim","cover"):
            self.cfg["material_overrides"]={label:"gloss"}
            self.assertIsNone(self.detect())
        self.cfg["material_overrides"]={}
        self.cfg["articulation"]={"mode":"manual"}
        self.assertIsNone(self.detect())
        del self.cfg["articulation"]
        self.rows[0]["authoredEmission"]=True
        self.assertIsNone(self.detect())

    def test_incomplete_ambiguous_or_differently_wound_triangles_are_not_reused(self):
        p=self.doc["meshes"][3]["primitives"][0]
        tri=view(self.doc,self.blob,p["indices"]).reshape(-1,3)
        saved=tri.copy()
        for change in ("shared","winding","duplicate","missing"):
            with self.subTest(change=change):
                tri[:]=saved
                if change=="shared":
                    tri[0,0]=3
                if change=="winding":
                    tri[1]=tri[1,::-1]
                if change=="duplicate":
                    tri[1]=tri[2]
                if change=="missing":
                    tri[2]=[0,1,2]
                self.assertIsNone(self.detect())
        tri[:]=saved
        self.assertIsNotNone(self.detect())
        self.doc["nodes"].append(dict(name="second matching trim",mesh=3))
        self.doc["nodes"][0]["children"].append(7)
        self.assertIsNone(self.detect())

    def test_different_lens_emission_atlas_and_source_id_fail_closed(self):
        trim=self.doc["meshes"][3]["primitives"][0]
        for i,key in ((3,"TEXCOORD_0"),(3,"POSITION"),(2,"POSITION")):
            with self.subTest(mesh=i,attribute=key):
                prim=self.doc["meshes"][i]["primitives"][0]
                values=view(self.doc,self.blob,prim["attributes"][key])
                value=values[-1,0]
                values[-1,0]+=1e-3
                self.assertIsNone(self.detect())
                values[-1,0]=value
        trim["extras"]["gta5LightChannel"]=3
        self.assertIsNone(self.detect())
        del trim["extras"]["gta5LightChannel"]
        self.doc["materials"][0]["emissiveTexture"]["texCoord"]=1
        self.assertIsNone(self.detect())
        del self.doc["materials"][0]["emissiveTexture"]["texCoord"]
        self.doc["materials"][2]["pbrMetallicRoughness"]=dict(
            baseColorTexture=dict(index=1,extensions=dict(KHR_texture_transform=dict(offset=[.5,0.]))))
        self.assertIsNone(self.detect())
        del self.doc["materials"][2]["pbrMetallicRoughness"]
        self.assertIsNotNone(self.detect())
        del self.doc["extras"]["sourceModel"]
        self.assertIsNone(self.detect())

    def test_cutout_or_blended_trim_keeps_its_original_alpha_mask(self):
        # Even with identical UVs, a masked material can still classify as
        # matte. The raw blend contract must take precedence over its role.
        trim=self.doc["materials"][2]
        trim["alphaCutoff"]=.52
        for mode in ("MASK","BLEND"):
            with self.subTest(mode=mode):
                trim["alphaMode"]=mode
                self.assertIsNone(self.detect())
        trim["alphaMode"]="OPAQUE"
        self.assertIsNotNone(self.detect())

    def test_mixed_opaque_trim_keeps_the_whole_light_and_still_reduces(self):
        y,x=np.mgrid[:33,:33]
        pts=np.column_stack([x.ravel(),y.ravel(),np.zeros(x.size)])*.01
        ids=(33*y+x)[:-1,:-1].ravel()
        faces=np.vstack([np.column_stack((ids,ids+1,ids+34)),np.column_stack((ids,ids+34,ids+33))])
        points=np.vstack([pts,[[.8,.2,.3],[.81,.2,.3],[.8,.21,.3]]])
        normals=np.tile([0.,0.,1.],(len(points),1))
        lamp_ids=list(range(len(pts),len(points)))
        ix=faces.ravel().tolist()+lamp_ids
        doc=dict(nodes=[dict(mesh=0)],materials=[{}],meshes=[dict(primitives=[dict(material=0)])])
        ref=dict(wheel_mounts=[],drawable=dict(skeleton=self.bones))
        detail=PanelDetail(frozenset({0}),self.damage)
        stream=points,normals,None,{"TEXCOORD_0":points[:,:2].tolist()},ix
        with patch("complex_drawable.scene_instances",return_value=[(0,IDENTITY,None)]), \
                patch("complex_drawable.primitive_streams",return_value=stream):
            for grid in (0.,.025,.08):
                seen=[]
                got=list(parts(doc,b"",{"wheel_source":"native"},ref,grid,
                               {(0,0):dict.fromkeys(lamp_ids,"indicator_rm")},
                               {(0,0):dict.fromkeys(lamp_ids,1)},steering=set(),detail=detail,
                               rig=Rig(),index_sink=lambda n,i,v:seen.extend(v)))
                self.assertEqual(len(got),2)
                light,=[v for v in got if v[4]==4]
                self.assertEqual(light[-1],1)
                self.assertEqual(light[3],[0,1,2])
                self.assertEqual(light[2]["TEXCOORD_0"],points[-3:,:2].tolist())
                self.assertEqual([v for v in seen if v>=len(pts)],lamp_ids)
                if grid:
                    self.assertLess(len(seen),len(ix))
                else:
                    self.assertEqual(len(seen),len(ix))
