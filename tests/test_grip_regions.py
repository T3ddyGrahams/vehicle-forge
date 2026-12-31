"""An unlabeled rigid steering island must not rotate an entire interior."""
import copy
import unittest
from unittest.mock import patch

import numpy as np

from complex_drawable import DRAWABLE_TIERS, parts
from glb_geometry import GeometryDocument
import grip_regions
import occupant_pipeline
from seat_group import steering_primitives, steering_target
from vehicle_scene import IDENTITY


def cabin(*,side=-1, duplicate=False):
    # The grip, a flat instrument dial and a distant piece of the dashboard
    # tessellated by one exporter into a single primitive. Same material.
    t=np.arange(32)*2*np.pi/32
    ring=np.column_stack((.18*np.cos(t),.18*np.sin(t),np.zeros_like(t)))
    centre=np.array([.37*side,.49,-.41])
    pts=[*(ring+centre),centre+[0,0,-.045]]
    faces=[(i,(i+1)%32,32) for i in range(32)]
    if duplicate:
        pts.extend(np.array(pts)*[-1,1,1])
        faces.extend([tuple(n+33 for n in f) for f in faces])
    i=len(pts)
    pts.extend([[-.8,.7,-.9],[.8,.7,-.9],[.8,.25,-.9],[-.8,.25,-.9]])
    faces.extend([(i,i+1,i+2),(i,i+2,i+3)])
    i=len(pts)
    pts.extend(list(ring*.25+centre+[0,0,-.4])+[centre+[0,0,-.4]])
    faces.extend([(a+i,(a+1)%32+i,i+32) for a in range(32)])
    vertices, ix=np.asarray(pts,"<f4"),np.asarray(faces,"<u2")
    prim=dict(attributes=dict(POSITION=0),indices=1,material=0)
    doc=GeometryDocument(nodes=[dict(mesh=0)],scenes=[dict(nodes=[0])],
        accessors=[dict(componentType=5126,count=len(pts),type="VEC3",bufferView=0),
                   dict(componentType=5123,count=ix.size,type="SCALAR",bufferView=1)],
        bufferViews=[dict(buffer=0,byteLength=vertices.nbytes),
                     dict(buffer=0,byteOffset=vertices.nbytes,byteLength=ix.nbytes)],
        meshes=[dict(primitives=[prim],_source_primitives=[3])],materials=[{}])
    cfg=dict(wheels={},orientation=[0,0,0,1],wheel_source="native")
    for corner,x,z in (("lf",-.8,-1.3),("rf",.8,-1.3),("lr",-.8,1.3),("rr",.8,1.3)):
        cfg["wheels"][corner]=dict(node=corner,point=[x,0.,z])
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(name=corner))
    return doc,memoryview(vertices.tobytes()+ix.tobytes()),cfg


class GripRegions(unittest.TestCase):
    def test_isolate_connected_loop_on_each_side_in_original_source_ids(self):
        for side in (-1,1):
            doc,b,cfg=cabin(side=side)
            owners=steering_primitives(doc,b,cfg)
            self.assertEqual(owners,{(0,3)})
            self.assertEqual(owners.regions,{(0,3):frozenset(range(33))})
            np.testing.assert_allclose(steering_target(doc,b,cfg),[.37*side,.49,-.41],atol=1.e-6)
            plan=dict(primitives=[[0,3]],steeringRegions=owners.report())
            self.assertEqual(grip_regions.selected(doc,b,cfg,plan).counts,{(0,3):32})
            self.assertFalse(grip_regions.selected(doc,b,cfg,dict(primitives=[])))

    def test_refuse_competing_grips_malformed_authority_and_disabled_fitting(self):
        self.assertFalse(steering_primitives(*cabin(duplicate=True)))
        doc,b,cfg=cabin()
        self.assertFalse(steering_primitives(doc,b,dict(cfg,import_mode="manual")))
        self.assertFalse(steering_primitives(doc,b,dict(cfg,wheels={})))
        doc["nodes"][0].update(extras=dict(sourceJoint=20285,pivot=[2.,0.,0.]))
        self.assertFalse(steering_primitives(doc,b,cfg))

    def test_cache_scoped_to_immutable_source_and_transform(self):
        doc,b,cfg=cabin()
        with patch("grip_regions._find",wraps=grip_regions._find) as locate:
            self.assertTrue(steering_primitives(doc,b,cfg))
            self.assertIsNotNone(steering_target(doc,b,cfg))
            self.assertEqual(locate.call_count,1)
            self.assertFalse(hasattr(copy.deepcopy(doc),"_steering"))
            self.assertNotIn("_steering",doc)
            doc["nodes"][0]["translation"]=[0.,0.,1.5]
            self.assertFalse(steering_primitives(doc,b,cfg))
            self.assertEqual(locate.call_count,2)

    def test_every_level_preserves_mixed_ownership_and_native_transform(self):
        doc,b,cfg=cabin()
        ref=dict(wheel_mounts=[],drawable=dict(skeleton=[
            dict(name="chassis",index=0),dict(name="steeringwheel",index=177)]))
        owners=steering_primitives(doc,b,cfg)
        correction=np.eye(4)
        correction[:3,3]=[.03,.04,.05]
        with patch("complex_drawable.scene_instances",return_value=[(0,IDENTITY,None)]), \
                patch("steering_geometry.grip_fit",return_value=correction):
            levels={}
            for name,grid in DRAWABLE_TIERS:
                sections=list(parts(doc,b,cfg,ref,grid,trace=True,steering=owners))
                wheel,=[s for s in sections if s[4]==177]
                fixed,=[s for s in sections if s[4]==0]
                self.assertEqual(len(wheel[3]),96)
                self.assertEqual(wheel[2]["_origin"][0],(0,3,0))
                np.testing.assert_allclose(wheel[0][0],[-.16,.36,.53],atol=1.e-6)
                np.testing.assert_allclose(fixed[0][0],[-.8,.9,.7],atol=1.e-6)
                levels[name]=[dict(node=0,primitive=3,joint="steeringwheel" if r[4] else "chassis",
                                   triangles=len(r[3])//3) for r in sections]
        occupant_pipeline.verify_owners(levels,owners)
        for row in levels[""]:
            if row["joint"]=="steeringwheel":
                row["triangles"]-=1
        with self.assertRaisesRegex(ValueError,"steering triangle"):
            occupant_pipeline.verify_owners(levels,owners)
