"""Cross-export group hints must be justified by the measured surfaces."""
import unittest
from unittest.mock import patch

import numpy as np

import articulation as art
from component_hints import confirm, door_glass, exported


def plane(lo, hi):
    return np.asarray([lo,hi],float)


class ExportGroups(unittest.TestCase):
    def setUp(self):
        self.body=plane([-1,-2.5,0],[1,2.5,1.5])
        self.left=plane([-.99,-.4,.22],[-.60,.91,1.4])
        self.right=self.left.copy()
        self.right[:,0]=-self.left[::-1,0]
        self.parts={"door_left":{(1,0):(0,self.left)},"door_right":{(3,0):(2,self.right)}}

    def test_only_complete_motion_groups(self):
        for name,expected in (("assembly:Door_L_91","door_left"),
                              ("Door_front_right_animation_42","door_right"),
                              ("repaint_DoorRearL_Anim.002","door_left_rear"),
                              ("ext_trunk_lid","trunk"),("Int.Trunk.Lid.003","trunk"),
                              ("base_hood.075","hood")):
            self.assertEqual(exported(name),expected)
        for name in ("Door_L_Limiter","hood_ornament","door_rl_plate","trunk_lid_lights",
                     "trim_door_left_label","rollingdoor_l","steering_wheel_01"):
            self.assertIsNone(exported(name))

    def test_incomplete_pairs_body_groups_and_small_trim_rejected(self):
        self.assertEqual(set(confirm(self.parts,self.body,{})),set(self.parts))
        for bad in (self.left,self.body,self.right*.1,self.right+[0,-.8,0]):
            other=dict(self.parts,door_right={(3,0):(2,bad)})
            self.assertEqual(confirm(other,self.body,{}),{})
        self.assertEqual(confirm(self.parts,self.body,{"door_left":{}}),{})
        self.assertEqual(confirm({"hood":{(9,0):(9,self.body)}},self.body,{}),{})
        cover=plane([-.8,-2.45,.65],[.8,-1.7,1.15])
        self.assertIn("trunk",confirm({"trunk":{(10,0):(10,cover)}},self.body,{}))

    def test_surface_labels_inherit_the_lid_and_do_not_animate_the_cargo_floor(self):
        cfg={"orientation":[0,0,0,1]}
        nodes=[{"name":"Body","children":[1,4,7]},
               {"name":"External_Trunk","children":[2]},
               {"name":"Outer_Trunk_Lid","translation":[0,1,1.7],"children":[3]},
               {"name":"Trim#Gloss_Hood","mesh":0},
               {"name":"Internal_Trunk","children":[5]},
               {"name":"Inner_Trunk_Lid","translation":[0,1,1.7],"children":[6]},
               {"name":"Skin#Leather","mesh":1},
               {"name":"Area_Trunk#Fabric_Trunk","children":[8]},
               {"name":"Base#Door_Rear_L","mesh":2}]
        doc={"nodes":nodes,"scenes":[{"nodes":[0]}]}
        def parse(controls):
            return art._source_nodes(doc,cfg,np.eye(4).tolist(),controls)
        owners,_,matrices,hints=parse({})
        self.assertNotIn(7,owners)
        self.assertNotIn(8,owners)
        self.assertNotIn(8,hints)
        self.assertEqual(exported("door_left#3"),"door_left")
        roots={owners[i][0][1] for i in (3,6)}
        self.assertEqual(roots,{2,5})
        cover=plane([-.8,-2.45,.65],[.8,-1.62,1.15])
        centre=art.panel_pivot(doc,matrices,roots,cover)
        np.testing.assert_allclose(centre,[0,-1.7,1])
        self.assertEqual(art._hinge("trunk",cover,centre,np.zeros(3))[1],"Source hinge")
        # Manual bindings still take precedence over name and origin evidence.
        owners,_,_,_=parse({"parts":{"trunk":"External_Trunk"}})
        self.assertEqual(owners[3][0],("trunk",1))
        owners,_,_,_=parse({"mode":"manual","parts":{"trunk":nodes[7]["name"]}})
        self.assertEqual(owners[8][0],("trunk",7))
        self.assertNotIn(3,owners)

    def test_shared_origins_scale_with_the_model_and_disagreeing_ones_stay_unresolved(self):
        for factor in (.01,1,100):
            doc={"nodes":[{"extras":{"pivot":[0,0,0]}},{"extras":{"pivot":[0,0,0]}}]}
            m=np.eye(4)
            m[:3,3]=np.array([.8,.78,.62])*factor
            other=m.copy()
            other[2,3]+=1e-6*factor
            pose=art.panel_pivot(doc,{0:m,1:other},{0,1},self.left*factor)
            np.testing.assert_allclose(pose,np.array([.8,-.62,.78])*factor,atol=1e-6*factor)
            other[1,3]+=.12*factor
            self.assertIsNone(art.panel_pivot(doc,{0:m,1:other},{0,1},self.left*factor))
            doc["nodes"][1]["extras"]["pivot"]=[0,float("nan"),1]
            self.assertIsNone(art.panel_pivot(doc,{0:m,1:m},{0,1},self.left*factor))

    def sheets(self):
        a=plane([-.87,-.35,.86],[-.69,.67,1.34])
        b=a.copy()
        b[:,0]=-a[::-1,0]
        mirror=plane([-.99,.73,.83],[-.9,.85,.98])
        self.parts["door_left"].update({(1,1):(0,a),(1,2):(0,mirror)})
        self.parts["door_right"][(3,1)]=(2,b)
        return {(1,1):a,(1,2):mirror,(3,1):b,(4,0):b+[.003,0,0]}

    def test_skins_follow_the_regulator_and_the_mirror_stays_on_the_door(self):
        glass=self.sheets()
        nodes={}
        door_glass(self.parts,glass,self.body,{}, {}, nodes)
        self.assertEqual(set(self.parts["window_lf"]),{(1,1)})
        self.assertEqual(set(self.parts["window_rf"]),{(3,1),(4,0)})
        self.assertEqual(set(self.parts["door_left"]),{(1,0),(1,2)})
        self.assertEqual(nodes[4][1],("door_right",2))

    def test_no_inference_over_overrides_or_disconnected_sheets(self):
        glass=self.sheets()
        for controls,explicit in (({"mode":"manual"},{}),({"parts":{"window_lf":""}},{}),
                                  ({"pivots":{"door_left":[0,0,0]}},{}),({}, {(1,0):"door_left"})):
            door_glass(self.parts,glass,self.body,controls,explicit,{})
            self.assertEqual(len(self.parts),2)
        glass[(3,1)]=glass[(3,1)]+[0,-.27,0]
        door_glass(self.parts,glass,self.body,{}, {}, {})
        self.assertEqual(len(self.parts),2)

    def test_nested_groups_share_the_source_and_compiler_bounds_path(self):
        cfg={"orientation":[0,0,0,1]}
        nodes=[{"name":"Front","children":[1,3,5]},
               {"name":"door_front_l_anim_21","children":[2]},
               {"name":"Object_1","mesh":0},
               {"name":"door_front_r_anim_36","children":[4]},
               {"name":"Object_2","mesh":1},
               {"name":"Hood.001","mesh":2}]
        doc={"nodes":nodes,"scenes":[{"nodes":[0]}],
             "meshes":[{"primitives":[{"attributes":{"POSITION":i},"material":0}]} for i in range(3)]}
        def ownership(controls):
            owners,guides,matrices,hints=art._source_nodes(doc,cfg,np.eye(4).tolist(),controls)
            instances=[(i,matrices[i],False) for i in (2,4,5)]
            with patch.object(art,"rows",side_effect=[self.left,self.right,self.body]), \
                 patch.object(art,"_fit_points",side_effect=lambda t,v:v):
                parts,_,_=art._bounds_by_part(doc,None,instances,[{"shader":"paint"}],owners,guides,
                                              {},controls,hints)
            return parts
        self.assertEqual(set(ownership({})),{"door_left","door_right"})
        self.assertFalse(ownership({"parts":{"door_left":""}}))
        self.assertFalse(ownership({"mode":"manual"}))
