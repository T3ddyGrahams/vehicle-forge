"""Keep donor trucks' additional sockets without manufacturing or losing any wheel."""
import struct
import unittest

from late_vehicle_package import hash32
from startup_component import wheel_records
from wheel_fit import dimensions
from wheel_topology import from_skeleton, from_table, PRIMARY


def payload(names):
    return b"".join(struct.pack("<I4f8x",hash32("wheel_"+c),.2,.3,.2,.24) for c in names)


class WheelSockets(unittest.TestCase):
    def test_native_axle_order_and_twins_are_exact(self):
        for corners in (("lf","rf","lr","lr_inr","rr","rr_inr"),
                        ("lf","rf","lm1","rm1","lr","rr"),
                        ("lf","rf","lm1","rm1","lm2","rm2","lr","rr"),
                        ("lf","rf","lm1","lm1_inr","rm1","rm1_inr","lr","lr_inr","rr","rr_inr")):
            data=payload(corners)
            self.assertEqual(wheel_records(data),data)
            self.assertEqual(tuple(dimensions(data)),corners)
            self.assertEqual(from_table(data),corners)
            bones=[{"name":"wheel_"+c} for c in corners+("turn_lf","turn_rf")]
            self.assertEqual(from_skeleton(bones),corners)

    def test_additional_source_assemblies_keep_all_axles_and_the_primary_fit(self):
        from complex_drawable import scene_nodes, scene_instances
        from wheel_topology import source_extra, source_assembly
        points = dict(lf=(-1,0,-2),rf=(1,0,-2),lr=(-1,0,2),rr=(1,0,2),
                      lm1=(-1,0,1.1),rm1=(1,0,1.1))
        nodes = [dict(name="wheel_"+k,mesh=i,translation=list(pos))
                 for i,(k,pos) in enumerate(points.items())]
        nodes += [dict(name="hub_lm1",mesh=6), dict(name="brake_caliper_rm1",mesh=7),
                  dict(name="rubber",mesh=8),dict(name="wheel_trim",mesh=9)]
        nodes[4]["children"]=[8]
        doc = dict(nodes=nodes,scenes=[dict(nodes=[0,1,2,3,4,5,6,7,9])])
        cfg = dict(orientation=[0,0,0,1],wheels={k:dict(node="wheel_"+k,point=[0,0,0])
                   for k in points if k in PRIMARY},wheel_source="native")
        mounts = [dict(bone="wheel_"+k,centre=(x,-z,y)) for k,(x,y,z) in points.items()]
        ref = dict(wheel_mounts=mounts[:4],extra_wheel_mounts=mounts[4:])
        items,anchors=scene_nodes(doc,cfg)
        self.assertEqual(set(anchors),points.keys())
        self.assertEqual([i for i,_,c in items if not c],[9])
        self.assertEqual([i for i,_,c in items if c=="lm1"],[4,8,6])
        self.assertEqual(source_extra("Wheel.LM2__vf_12"),"lm2")
        self.assertEqual(source_assembly("rim_lr_inr"),"lr_inr")
        self.assertIsNone(source_extra("weight_wheel_lm1"))
        self.assertIsNone(source_assembly("mirror_lm1"))
        self.assertIsNone(source_extra("wheel_lr"))
        matrix=scene_instances(doc,cfg,ref,placement_only=True)
        self.assertEqual([m[3] for m in matrix[:3]],[0.,0.,0.])
        with self.assertRaisesRegex(ValueError,"matching native"):
            scene_instances(doc,cfg,dict(wheel_mounts=mounts[:4]))
        with self.assertRaisesRegex(ValueError,"Donor Wheels"):
            scene_instances(doc,dict(cfg,wheel_source="imported"),ref)
        nodes[5]["name"]="wheel_lm1__vf_5"
        with self.assertRaisesRegex(ValueError,"Ambiguous additional"):
            scene_nodes(doc,cfg)

    def test_no_blind_extra_mounts(self):
        for extras in (("lf",), ("lm1",), ("lm2","rm2"), ("lf_inr","rf_out"),
                       ("lm1_inr","rm1_inr"), ("lr_out","lr_inr","rr_out","rr_inr")):
            with self.subTest(extra=extras),self.assertRaises(ValueError):
                wheel_records(payload(tuple(PRIMARY)+extras))
        for incomplete in (("lf","lr","rr"), ("lf","rf"), ("lf","rf","lm1","rm1")):
            with self.assertRaises(ValueError):
                wheel_records(payload(incomplete))

    def test_no_partial_imported_replacement_on_additional_axles(self):
        from wheel_fit import resolve
        bones=[dict(name="wheel_"+c) for c in sorted(PRIMARY | {"lr_inr","rr_inr"})]
        with self.assertRaisesRegex(ValueError,"Donor Wheels"):
            resolve({},None,{},"example",dict(drawable=dict(skeleton=bones)))
