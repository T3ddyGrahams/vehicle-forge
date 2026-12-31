import unittest
import numpy as np
from emitter_layout import JOINTS, layout, compile_layout


class LampLayout(unittest.TestCase):
    def setUp(self):
        self.cfg = {"orientation":[0,0,0,1]}
        self.doc = {"nodes":[],"scenes":[{"nodes":[]}]}
        self.fit = np.diag([.01,.01,.01,1])
        self.bones = [dict(name=name,pivot=[-.7,2,.3]) for name in JOINTS]

    def rows(self,geometry=False):
        lamps = {"0:0:1":{"position":[-60,40,-180]}} if geometry else {}
        return layout(self.doc,self.cfg,lamps,{"0:0:1":[1]},
                      {(0,0):{1:"headlight_l"}},self.bones,self.fit,
                      [[-100,0,-220],[100,130,220]])

    def test_spot_attached_to_one_lens_keeps_its_aim_and_accepts_joint_edits(self):
        ext="KHR_lights_punctual"
        point=[-60.,40.,-180.]
        yaw=np.deg2rad(12.)
        node=dict(mesh=0,translation=point,rotation=[0.,-np.sin(yaw/2.),0.,np.cos(yaw/2.)],
                  extensions={ext:dict(light=0)})
        self.doc.update(extensions={ext:dict(lights=[dict(type="spot")])},nodes=[node])
        self.doc["scenes"][0]["nodes"]=[0]
        self.bones=[dict(name=n,index=i,parent=0 if i else None,
                         bind_matrix=np.eye(4).ravel().tolist(),pivot=[-.7,2.,.4])
                    for i,n in enumerate(("chassis","headlight_l","headlight_hi_l"))]
        def placed():
            lamps={"0:0:1":dict(role="low",position=point,side="left",yaw=0.)}
            data=layout(self.doc,self.cfg,lamps,{"0:0:1":[1]},{(0,0):{1:"headlight_l"}},
                        self.bones,self.fit,[[-100,0,-220],[100,130,220]])
            return compile_layout(data,self.cfg,self.fit)
        xyz,records,aims=placed()
        for name in ("headlight_l","headlight_hi_l"):
            np.testing.assert_allclose(aims[records[name]],[12.,0.],atol=1.e-6)
        self.cfg["headlamp_aim"]={"joint:headlight_l":[4.,-7.]}
        self.cfg["light_positions"]={"joint:headlight_l":[-65.,41.,-183.]}
        xyz,records,aims=placed()
        np.testing.assert_allclose(xyz["headlight_l"],[-.65,1.83,.41])
        for name in ("headlight_l","headlight_hi_l"):
            np.testing.assert_allclose(aims[records[name]],[4.,-7.])
        # Without a neutral binding no automatic rotation may be written.
        del self.cfg["headlamp_aim"], self.cfg["light_positions"]
        self.bones[1]["bind_matrix"]=np.diag([-1.,-1.,1.,1.]).ravel().tolist()
        self.assertFalse(placed()[2])

    def test_projector_tracks_same_panel_as_switched_surface(self):
        def rows():
            return layout(self.doc,self.cfg,{fixed:lamps[fixed]}, {fixed:[8]},
                          {(1,1):{8:"reversinglight_r"}},self.bones,self.fit,
                          [[-100,0,-220],[100,130,220]],emitters=lamps,switches=signals)
        fixed, lid = "1:1:0","2:2:0"
        lamps = {fixed:dict(position=[80,40,208]), lid:dict(position=[32,69,199])}
        signals = {fixed:dict(mode="unlit",joint=None),
                   lid:dict(mode="switch",joint="reversinglight_r")}
        ready = rows()
        self.assertNotIn(fixed,ready)
        self.assertEqual(ready[lid][0],"reversinglight_r")
        np.testing.assert_allclose(compile_layout(ready,self.cfg,self.fit)[0]["reversinglight_r"],
                                   [.32,-1.99,.69])
        # Ambiguous split chips do not move a light to an arbitrary section.
        signals["3:0:1"] = signals[lid]
        lamps["3:0:1"] = lamps[fixed]
        self.assertIn("joint:reversinglight_r",rows())
        self.cfg["light_positions"] = {fixed:[77,42,208]}
        self.assertEqual(rows()[fixed][0],"reversinglight_r")

    def test_split_indicator_contacts_must_not_drag_unrelated_children(self):
        from emitter_layout import OPTIONAL
        def rows():
            return layout(self.doc,self.cfg,{},{},{},self.bones,self.fit,
                          [[-100,0,-220],[100,130,220]],emitters=lamps,switches=signals)
        lamps = {"2:0:1":dict(position=[-81,62,-200])}
        joint = "indicator_lf1"
        signals = {"2:0:1":dict(mode="switch",joint=joint)}
        self.assertEqual(OPTIONAL[joint],("left","left"))
        self.bones.append(dict(index=90,name=joint,pivot=[0,0,0],parent=3))
        self.assertIn("2:0:1",rows())
        self.bones.append(dict(index=91,name="indicator_lf_glass",parent=90))
        self.assertIn("2:0:1",rows())
        self.bones.append(dict(index=92,name="bumper_f",parent=90))
        self.assertNotIn("2:0:1",rows())
        self.bones.pop()
        signals["2:0:1"]["mode"]="unlit"
        self.assertNotIn("2:0:1",rows())

    def test_no_surfaces_and_separate_high(self):
        rows = self.rows()
        self.assertEqual(len(rows),14)
        self.cfg.update(light_positions={"joint:headlight_l":[-65,45,-200]},
                        headlamp_aim={"joint:headlight_l":[8,-4]})
        pos,_,aim = compile_layout(rows,self.cfg,self.fit)
        np.testing.assert_allclose(pos["headlight_l"],[-.65,2,.45])
        self.assertEqual(aim["joint:headlight_hi_l"],[8,-4])
        self.cfg["light_positions"]["joint:headlight_hi_l"] = [-52,38,-190]
        pos,_,_ = compile_layout(rows,self.cfg,self.fit)
        np.testing.assert_allclose(pos["headlight_hi_l"],[-.52,1.9,.38])
        self.cfg["inactive_lamp_edits"] = {"joint:headlight_l":True}
        pos,_,aim = compile_layout(rows,self.cfg,self.fit)
        np.testing.assert_allclose(pos["headlight_l"],[-.7,2,.3])
        self.assertFalse(aim)

    def test_optional_positions_require_the_donor_cover_and_edits(self):
        def rows():
            return layout(self.doc,self.cfg,{}, {}, {},self.bones,self.fit,
                          [[-100,0,-220],[100,130,220]])
        from emitter_layout import OPTIONAL
        before=compile_layout(rows(),self.cfg,self.fit)
        self.bones.extend([dict(name="platelight",pivot=[0.,-2.,.4],index=20,parent=0),
                           dict(name="interiorlight",pivot=[0.,0.,.4],index=21,parent=0)])
        self.assertFalse(any(k.startswith("joint:"+name) for k in rows() for name in OPTIONAL))
        self.bones.append(dict(name="platelight_glass",parent=20))
        key="joint:platelight"
        self.assertIn(key,rows())
        np.testing.assert_allclose(rows()[key][1],[0.,40.,200.])
        self.assertEqual(compile_layout(rows(),self.cfg,self.fit)[1],before[1])
        self.cfg["light_positions"]={key:[0.,42.,201.]}
        pos,owners,_=compile_layout(rows(),self.cfg,self.fit)
        np.testing.assert_allclose(pos["platelight"],[0.,-2.01,.42])
        self.assertEqual(owners["platelight"],key)
        self.cfg["inactive_lamp_edits"]={key:True}
        self.assertNotIn("platelight",compile_layout(rows(),self.cfg,self.fit)[0])
        self.bones.append(dict(name="wheel_rf",parent=20))
        self.assertNotIn(key,rows())

    def test_joint_over_geometry_and_saved_override(self):
        key = "0:0:1"
        self.assertEqual(self.rows(True)[key][3],"Detected geometry")
        self.doc = {"nodes":[{"children":[1],"scale":[2]*3},
                            {"name":"headlight_l","translation":[-35,20,-90]}],
                    "scenes":[{"nodes":[0]}]}
        self.assertEqual(self.rows(True)[key][1],[-70,40,-180])
        self.cfg["light_positions"] = {key:[-58,44,-180]}
        pos,_,_ = compile_layout(self.rows(True),self.cfg,self.fit)
        np.testing.assert_allclose(pos["headlight_l"],[-.58,1.8,.44])
