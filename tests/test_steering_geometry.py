"""Regression coverage for steering geometry and the native rigid pivot."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from complex_drawable import DRAWABLE_TIERS, parts
from seat_group import (steering_orientation, steering_position, steering_primitives,
                        steering_target, translate)
from steering_geometry import fit_ring
from vehicle_scene import IDENTITY


def source():
    # A circular grip with densely modelled controls behind its centre.
    t=np.linspace(0,2*np.pi,64,endpoint=False)
    ring=np.column_stack((.18*np.cos(t),.18*np.sin(t),np.zeros_like(t)))
    buttons=np.column_stack((.035*np.cos(t),.04*np.sin(t),.09+.025*np.cos(t)))
    pts=np.vstack((ring,buttons)).astype("<f4")
    faces=np.array([(0,i,i+1) for i in range(1,len(pts)-1)],dtype="<u2").ravel()
    prim=dict(attributes=dict(POSITION=0),indices=1,material=0)
    doc=dict(nodes=[dict(name="Steering wheel",children=[1,2],translation=[.3,.1,-.2]),
                    dict(name="rim",mesh=0,scale=[-1.,1.,1.]),
                    dict(name="Steering wheel column",mesh=0),
                    dict(name="dashboard",mesh=0)],
             scenes=[dict(nodes=[0,3])],
             accessors=[dict(componentType=5126,count=len(pts),type="VEC3",bufferView=0),
                        dict(componentType=5123,count=len(faces),type="SCALAR",bufferView=1)],
             bufferViews=[dict(buffer=0,byteLength=pts.nbytes),
                          dict(buffer=0,byteOffset=pts.nbytes,byteLength=faces.nbytes)],
             meshes=[dict(primitives=[prim],_source_primitives=[3])],materials=[{}])
    cfg=dict(wheels={},orientation=[0,0,0,1])
    return doc,pts.tobytes()+faces.tobytes(),cfg


class SteeringGeometryTests(unittest.TestCase):
    def test_hierarchy_and_mirror_use_grip_not_control_bounds(self):
        doc,blob,cfg=source()
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        np.testing.assert_allclose(steering_target(doc,blob,cfg),[.3,.1,-.2],atol=2e-6)

    def test_tag_survives_rename_and_rejects_bad_source_pivot(self):
        doc,blob,cfg=source()
        doc["nodes"][0]["name"]="active cabin"
        doc["nodes"][1]["extras"]=dict(sourceJoint=20285,pivot=[0.,0.,.09])
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        doc["nodes"][1]["extras"]["pivot"]=[.4,0.,0.]
        self.assertFalse(steering_primitives(doc,blob,cfg))

    def test_primitive_metadata_isolates_wheel_inside_dashboard_node(self):
        doc,blob,cfg=source()
        doc["scenes"][0]["nodes"]=[3]
        mesh=doc["meshes"][0]
        self.assertFalse(steering_primitives(doc,blob,cfg))
        mesh["primitives"].append(dict(mesh["primitives"][0],extras=dict(component="steering_wheel")))
        mesh["_source_primitives"].append(7)
        self.assertEqual(steering_primitives(doc,blob,cfg),{(3,7)})

    def test_reject_ambiguous_or_road_wheels(self):
        doc,blob,cfg=source()
        doc["nodes"][3]["name"]="steer-wheel"
        self.assertFalse(steering_primitives(doc,blob,cfg))
        cfg["wheels"]={"lf":dict(node="steer-wheel",point=[0.,0.,0.])}
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        self.assertIsNone(fit_ring(np.arange(36).reshape(12,3)))

    def anchored(self):
        doc,blob,cfg=source()
        doc["nodes"][0]["translation"]=[-.36,.52,-.4]
        for c,x,z in (("lf",-.8,-1.3),("rf",.8,-1.3),("lr",-.8,1.3),("rr",.8,1.3)):
            cfg["wheels"][c]=dict(node=c,point=[x,0.,z])
            doc["scenes"][0]["nodes"].append(len(doc["nodes"]))
            doc["nodes"].append(dict(name=c))
        return doc,blob,cfg

    def test_require_one_real_grip_among_flattened_named_parts(self):
        doc,blob,cfg=self.anchored()
        other=doc["nodes"][3]
        other.update(name="interior_steering_wheel",translation=[0.,.5,-.4])
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        other["translation"][0]=.35
        self.assertFalse(steering_primitives(doc,blob,cfg))
        other["name"]="Steering_wheel_holder"
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        other.update(name="steering-wheel",scale=[.25]*3)
        self.assertEqual(steering_primitives(doc,blob,cfg),{(1,3)})
        doc["nodes"][0]["translation"][0]=.36
        np.testing.assert_allclose(steering_target(doc,blob,cfg),[.36,.52,-.4],atol=2e-6)

    def test_cabin_frame_rejects_bad_mounts_and_false_grip_poses(self):
        from steering_geometry import cabin_frame,in_reach
        doc,blob,cfg=self.anchored()
        points={k:spec["point"] for k,spec in cfg["wheels"].items()}
        frame=cabin_frame(points)
        self.assertIsNone(cabin_frame(dict(points,rr=points["lr"])))
        self.assertIsNone(cabin_frame(dict(points,rf=points["rr"])))
        self.assertFalse(in_reach(([.36,.52,-.4],[1,0,0],.18),frame))
        self.assertFalse(in_reach(([.36,.52,1.4],[0,0,1],.18),frame))
        self.assertTrue(in_reach(([.36,.52,-.4],[0,0,1],.18),frame))

    def test_scaled_source_axis_and_rotating_vertex_stay_in_plane(self):
        doc,blob,cfg=source()
        angle=.36
        doc["nodes"][0]["rotation"]=[np.sin(angle/2),0,0,np.cos(angle/2)]
        placement=np.diag([1.2,.9,1.3,1.])
        placement[:3,3]=[.02,-.05,-.03]
        ref=dict(drawable=dict(skeleton=[dict(name="steeringwheel",bind_matrix=np.eye(4))]))
        with patch("complex_drawable.scene_instances",return_value=placement):
            center=steering_position(doc,blob,cfg,ref)
            frame=np.asarray(steering_orientation(doc,blob,cfg,ref))
        np.testing.assert_allclose(center,[.38,.29,.04],atol=2e-6)
        expected=np.array([0,np.cos(angle)/1.3,np.sin(angle)/.9])
        np.testing.assert_allclose(frame[1],expected/np.linalg.norm(expected),atol=2e-6)
        np.testing.assert_allclose(frame@frame.T,np.eye(3),atol=2e-6)
        self.assertAlmostEqual(np.linalg.det(frame),1.)
        initial=np.asarray(center)+.15*frame[0]
        for spin in (-1.2,0.,1.2):
            c,s=np.cos(spin),np.sin(spin)
            turn=np.array([[c,0,s],[0,1,0],[-s,0,c]])
            q=(initial-center)@frame.T@turn@frame+center
            self.assertAlmostEqual((q-center)@frame[1],0.)
            self.assertAlmostEqual(np.linalg.norm(q-center),.15)
            self.assertAlmostEqual((q-center)@frame[2],.15*s)

    def test_correct_fitted_grip_as_one_rigid_group_in_the_native_plane(self):
        from steering_geometry import circular_fit
        a=np.array([.0,.6,.8])
        x=np.array([1.,0.,0.])
        y=np.cross(a,x)
        centre=np.array([-.31,.72,-.3])
        t=np.linspace(0,2*np.pi,80,endpoint=False)
        ring=centre+.18*(x*np.cos(t[:,None])+y*np.sin(t[:,None]))
        for scales in ([1.,1.,1.],[.91,.91,1.31],[1.22,.93,.87]):
            base=np.diag([*scales,1.])
            base[:3,3]=[.03,-.04,.02]
            corrected=circular_fit(base,centre,a)@base
            pivot=base[:3,:3]@centre+base[:3,3]
            np.testing.assert_allclose(corrected[:3,:3]@centre+corrected[:3,3],pivot,atol=1.e-12)
            transformed=ring@corrected[:3,:3].T+corrected[:3,3]-pivot
            np.testing.assert_allclose(np.linalg.norm(transformed,axis=1),.18*scales[0],atol=1.e-12)
            np.testing.assert_allclose(transformed@np.linalg.solve(base[:3,:3].T,a),0.,atol=1.e-12)
            self.assertGreater(np.linalg.det(corrected),0)
        with self.assertRaisesRegex(ValueError,"normal"):
            circular_fit(base,centre,np.zeros(3))

    def test_native_binding_survives_disabled_seat_translation_and_each_lod(self):
        doc,blob,cfg=source()
        cfg["apply_seat_anchors"]=False
        instances=[(i,IDENTITY,None) for i in (1,2,3)]
        ref=dict(wheel_mounts=[],drawable=dict(skeleton=[
            dict(name="chassis",index=0),dict(name="steeringwheel",index=177)]))
        with patch("complex_drawable.scene_instances",return_value=instances):
            for source_mode in ("imported","native"):
                cfg["wheel_source"]=source_mode
                for _,grid in DRAWABLE_TIERS:
                    sections=list(parts(doc,blob,cfg,ref,grid,assembly=SimpleNamespace(bindings={}),trace=True))
                    steering=[s for s in sections if s[4]==177]
                    self.assertEqual([s[2]["_origin"][0][:2] for s in steering],[(1,3)])
                    self.assertEqual(len(steering[0][0]),128)
                    self.assertTrue(all(s[4]==0 for s in sections if s not in steering))

    def test_limits_are_individual_and_manual_default_is_unchanged(self):
        bones=[dict(name="steeringwheel",pivot=[0,0,0])]
        target=[.45,0.,0.]
        for limit in (None,{"left":.50},{"steeringwheel":float("inf")}):
            with self.assertRaises(ValueError):
                translate(b"",bones,{},False,steering=target,automatic_limit=limit)
        with patch("reference_fragment.FragmentView",return_value=SimpleNamespace(v=b"sample")), \
             patch("joint_pose.translate") as transfer:
            translate(b"",bones,{},False,steering=target,automatic_limit={"steeringwheel":.5})
            np.testing.assert_allclose(transfer.call_args.args[2]["steeringwheel"],target)


class OccupantPipelineTests(unittest.TestCase):
    def setUp(self):
        self.doc,self.blob,self.cfg=source()
        self.skeleton=[dict(name="steeringwheel",pivot=[.3,.2,.1],bind_matrix=np.eye(4)),
                       dict(name="seat_dside_f",pivot=[-.3,0.,0.]),
                       dict(name="seat_pside_f",pivot=[.3,0.,0.])]
        self.ref=dict(drawable=dict(skeleton=self.skeleton))

    def resolve(self):
        from occupant_pipeline import prepare
        seats=dict(left=dict(position=[-.31,.21,.03]),right=dict(position=[.32,.22,.04]))
        report=dict(warnings=[],limits=dict(left=.4,right=.45,steering=.5))
        with patch("complex_drawable.scene_instances",return_value=np.eye(4)), \
             patch("occupant_fit.automatic_seats",return_value=(seats,report)):
            return prepare(self.doc,self.blob,self.cfg,self.ref)

    def test_default_and_seat_opt_out_keep_independent_steering(self):
        from occupant_pipeline import apply
        plan=self.resolve()
        np.testing.assert_allclose(plan["offsets"]["left"],[-.01,-.03,.21])
        np.testing.assert_allclose(plan["offsets"]["right"],[.02,-.04,.22])
        self.assertEqual(plan["limits"],dict(left=.4,right=.45,steeringwheel=.5))
        self.cfg["apply_seat_anchors"]=False
        opt=self.resolve()
        self.assertEqual(opt["seats"],{})
        self.assertEqual(opt["offsets"],{})
        self.assertEqual(opt["primitives"],[[1,3]])
        np.testing.assert_allclose(opt["steering"],[.3,.2,.1],atol=2e-6)
        np.testing.assert_allclose(opt["rotation"],plan["rotation"])
        fragment=SimpleNamespace(v=b"input")
        with patch("seat_group.translate",return_value=b"applied") as write:
            apply(fragment,self.skeleton,opt)
            write.assert_called_once_with(b"input",self.skeleton,{},False,steering=opt["steering"],
                                          steering_rotation=opt["rotation"],automatic_limit=opt["limits"])
            self.assertEqual(fragment.v,bytearray(b"applied"))

    def test_absent_or_unsafe_steering_preserves_seats_and_warns(self):
        self.assertFalse(steering_primitives({},b"",{}))
        for missing in ("source","donor","out of range"):
            with self.subTest(missing=missing):
                if missing=="source":
                    self.doc["nodes"][0]["name"]="unidentified"
                else:
                    self.doc["nodes"][0]["name"]="steeringwheel"
                    self.skeleton[0]["name"]="other" if missing=="donor" else "steeringwheel"
                    self.skeleton[0]["pivot"]=[.3,2.,.1]
                plan=self.resolve()
                self.assertIsNone(plan["steering"])
                self.assertIsNone(plan["rotation"])
                self.assertEqual(plan["primitives"],[])
                self.assertEqual(set(plan["offsets"]),{"left","right"})
                self.assertTrue(any("steering" in w.lower() for w in plan["diagnostics"]["warnings"]))

    def test_every_lod_must_preserve_source_ownership(self):
        from occupant_pipeline import verify_owners
        wheel=dict(node=1,primitive=3,joint="steeringwheel")
        dash=dict(node=3,primitive=3,joint="chassis")
        levels={0:[wheel,dash],1:[wheel,wheel,dash,dict(joint="wheel_lf")]}
        verify_owners(levels,[[1,3]])
        for sections in ([dash],[dict(wheel,joint="chassis")],[wheel,dict(dash,joint="steeringwheel")]):
            levels[1]=sections
            with self.assertRaisesRegex(ValueError,"level 1"):
                verify_owners(levels,[[1,3]])
