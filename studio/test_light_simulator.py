"""Automated, offline checks of the simulator's draw ranges and scene-space projectors."""
from copy import deepcopy
from math import cos, radians
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from lamp_simulation import Space, project, punctual_lights, temperature
from main import Studio

ROOT = Path(__file__).resolve().parents[1]
KIRI = ROOT / "examples/kiri86/kiri86.vehicle"
PANEL = ROOT / "tests/fixtures/panel_vehicle/panel_vehicle.vehicle"


class LightCoordinates(unittest.TestCase):
    def space(self, fitted, placement):
        host = SimpleNamespace(
            view=SimpleNamespace(source_bounds=([-1.,0.,-2.],[1.,2.,2.])),
            p={"config":{"orientation":[0,0,0,1]}},
            lod=SimpleNamespace(currentIndex=lambda:fitted),
        )
        return Space(host,placement)

    def test_native_fitted_scale_and_gltf_spotlight(self):
        placement = np.diag([2.,2.,2.,1.])
        placement[:3,3] = [.4,0.,-.1]
        source = self.space(0,placement)
        fitted = self.space(1,placement)
        item = {"type":"spot","range":12.,"intensity":32.,"color":[.8,.4,.25],
                "spot":{"innerConeAngle":radians(10),"outerConeAngle":radians(30)}}
        c = float(np.sqrt(.5))
        doc = {"scenes":[{"nodes":[0]}],
               "extensions":{"KHR_lights_punctual":{"lights":[item]}},
               "nodes":[{"translation":[.2,.3,-1.],"children":[1]},
                        {"translation":[.1,0.,0.],"rotation":[0.,-c,0.,c],
                         "extensions":{"KHR_lights_punctual":{"light":0}}}]}
        optic, = punctual_lights(doc,{"orientation":[0,0,0,1]})
        np.testing.assert_allclose(optic.position,[.3,.3,-1.])
        for space,point,unit in [(source,[.3,.3,-1.],.5),(fitted,[1.,.6,-2.1],1.)]:
            beam,_ = project(optic,space,{}, {}, {}, [],0)
            np.testing.assert_allclose(space.source(beam.position),optic.position)
            np.testing.assert_allclose(beam.position,(np.array(point)-[0,1,0])*.775)
            np.testing.assert_allclose(beam.direction,[1,0,0],atol=1.e-7)
            self.assertEqual(beam.color,tuple(item["color"]))
            self.assertAlmostEqual(beam.range,12*.775*unit)
            self.assertAlmostEqual(beam.intensity/(.775*unit)**beam.falloff,32.)
            self.assertAlmostEqual(beam.inner,cos(radians(10)))
            self.assertAlmostEqual(beam.outer,cos(radians(30)))
        item["spot"]["outerConeAngle"] = 0.
        self.assertEqual(list(punctual_lights(doc,{"orientation":[0,0,0,1]})),[])

    def test_nonuniform_fit_does_not_rotate_a_source_spot(self):
        ext="KHR_lights_punctual"
        yaw=np.deg2rad(30.)
        node=dict(rotation=[0.,-np.sin(yaw/2.),0.,np.cos(yaw/2.)],extensions={ext:dict(light=0)})
        doc=dict(nodes=[node],scenes=[dict(nodes=[0])],extensions={ext:dict(lights=[dict(type="spot")])})
        spot,=punctual_lights(doc,dict(orientation=[0.,0.,0.,1.]))
        expected=[np.sin(yaw),0.,-np.cos(yaw)]
        for fitted,placement in ((0,None),(0,np.diag([1.1,1.1,.95,1.])),(1,np.diag([1.1,1.1,.95,1.]))):
            beam,_=project(spot,self.space(fitted,placement),{}, {}, {}, [],0)
            np.testing.assert_allclose(beam.direction,expected,atol=1.e-7)

    def test_attached_spot_keeps_photometry_and_independent_emission(self):
        from emitter_layout import _Layout
        from lamp_simulation import Optic, connect_spots
        ext = "KHR_lights_punctual"
        spot = dict(type="spot",range=12.,intensity=39.,color=[1.,.51,.18])
        point = [-.625,.5,-1.7]
        node = dict(translation=point,extensions={ext:dict(light=0)})
        doc = dict(nodes=[node,dict(node)],scenes=[dict(nodes=[0,1])],
                   extensions={ext:dict(lights=[spot])})
        spots = list(punctual_lights(doc,dict(orientation=[0.,0.,0.,1.])))
        key = "0:0:1"
        records = _Layout()
        records[key] = "headlight_l",point,None,"Detected geometry"
        records.spots[key] = 0
        low = Optic("left","low","left",point,(1.,-1.),key,"Detected geometry",
                    color=(1.,1.,1.),strength=1.)
        extra,lens = connect_spots(records,[low],spots)
        self.assertIs(extra,spots[1])  # Same position and definition, independent node.
        self.assertEqual(lens.spot_node,0)
        space = self.space(0,None)
        for settings in ({},{"gain":.25}):
            own,surface = project(lens,space,records,{},settings,[],0)
            reference,_ = project(extra,space,{}, {},settings,[],0)
            self.assertAlmostEqual(own.intensity,reference.intensity)
            self.assertEqual(own.color,reference.color)
            self.assertEqual(own.range,reference.range)
            np.testing.assert_allclose(surface,np.full(3,settings.get("gain",1.)))
        cfg = {"headlamp_aim":{key:[19.,3.]},"light_positions":{key:[-.5,.5,-1.7]}}
        own,_ = project(lens,space,records,cfg,{},[],0)
        np.testing.assert_allclose(space.source(own.position),cfg["light_positions"][key])
        np.testing.assert_allclose(own.direction,space.aim(19.,3.)[0])
        self.assertEqual(tuple(extra.position),tuple(point))
        self.assertEqual(connect_spots(records,[],spots),spots)

    def test_rotated_source_and_fitted_edits_match_export_without_double_rotation(self):
        from emitter_layout import _Layout, compile_layout
        from lamp_pose import beam_rotation
        from lamp_simulation import Optic
        from vehicle_scene import affine
        q = float(np.sqrt(.5))
        point, aim = [.4,.7,-1.7], [21.,-9.]
        cfg = dict(orientation=[0,q,0,q], headlamp_aim={"low":aim}, light_positions={"low":point})
        orientation = np.asarray(affine({"rotation":cfg["orientation"]}))[:3,:3]
        fit = np.diag([.8,.9,1.3,1.])
        fit[:3,3] = [.13,.07,-.2]
        records = _Layout()
        records["low"] = ("headlight_r",[.45,.65,-1.6],None,"Detected geometry")
        records["high"] = ("headlight_hi_r",records["low"][1],"low","Shared low beam")
        poses,_,angles = compile_layout(records,cfg,fit)
        for fitted in (False,True):
            host = SimpleNamespace(view=SimpleNamespace(source_bounds=([-1.,-2.,-1.],[1.,2.,1.])),
                                   p=dict(config=cfg),lod=SimpleNamespace(currentIndex=lambda:fitted))
            space = Space(host,fit)
            for key,(joint,base,_,label) in records.items():
                optic = Optic(key,key,"right",base,(0.,0.),key,label)
                beam,_ = project(optic,space,records,cfg,{},[],0)
                pos = np.asarray(beam.position)/.775
                axis = np.asarray(beam.direction)
                if not fitted:
                    pos = fit[:3,:3] @ orientation @ pos + fit[:3,3]
                    axis = fit[:3,:3] @ orientation @ axis
                np.testing.assert_allclose(pos[[0,2,1]]*[1,-1,1],poses[joint],atol=1.e-7)
                np.testing.assert_allclose(axis[[0,2,1]]*[1,-1,1]/np.linalg.norm(axis),
                                           beam_rotation(*angles[key])[0][1],atol=1.e-7)

    def test_temperature_is_linear_and_bounded(self):
        warm, cool = temperature(3200), temperature(8500)
        self.assertGreater(warm[0],warm[2])
        self.assertLess(cool[0],cool[2])
        for k in range(1600,12501,100):
            self.assertEqual(max(temperature(k)),1.)
            self.assertGreaterEqual(min(temperature(k)),0.)


class LightSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        with patch("main.runners.detect"):
            self.host = h = Studio()
        h.setAttribute(Qt.WA_DontShowOnScreen)
        self.panel = h.lighting
        self.sim = h.view.simulator
        self.donor = patch("reference_data.settings")
        self.donor.start().return_value.is_file.return_value = False
        self.addCleanup(self.donor.stop)

    def load(self, path=KIRI):
        self.host.open(path)
        before = deepcopy(self.host.p["config"])
        self.panel.show_simulator()
        self.sim.pause()
        self.sim.seek(0)
        self.assertTrue(self.sim.enabled)
        self.assertTrue(self.sim.optics,self.sim.summary.text())
        return before

    def tearDown(self):
        self.sim.enable(False)
        self.host.hide()
        self.host.deleteLater()
        self.app.processEvents()

    def kinds(self):
        return {b.kind for b in self.sim.lights}

    def test_combined_turn_overrides_brake_on_only_the_signalling_side(self):
        from test_lamp_simulation import scene, chip, preview
        self.load(PANEL)
        s = self.sim
        host,data,records = scene(3)
        for i,suffix in enumerate("lrm"):
            key = chip(data,records,i,"brakelight_"+suffix,"brake")
            data["all_emitters"][key].update(side=("left","right","center")[i],yaw=180.)
            data["switches"][key]["combinedTurn"] = i != 2
        with patch("light_simulator.collect",return_value=preview(host,data,records)):
            s.refresh(True)
        self.assertEqual(s.available,{"brake","left","right","hazards"})
        self.assertEqual(len(s.surfaces),3)
        s.group.setCurrentIndex(s.group.findData("left"))
        self.assertIn("Combined brake",s.origin.text())
        s.frequency.setValue(1.)
        s.set_states("brake","left")
        self.assertEqual(sorted(b.kind for b in s.lights),["brake","brake","left"])
        self.assertTrue(all(b.color[0]>b.color[1]*10 for b in s.lights))
        self.assertEqual(len({b.key for b in s.lights}),3)
        s.seek(.65)
        self.assertEqual([any(o.surface.color) for o in s.optics],[False,True,True])
        self.assertEqual([b.kind for b in s.lights],["brake","brake"])
        s.set_states("brake","right")
        self.assertEqual([any(o.surface.color) for o in s.optics],[True,False,True])
        s.set_states("hazards","brake")
        self.assertEqual([any(o.surface.color) for o in s.optics],[False,False,True])
        self.assertEqual(len(s.lights),1)
        s.seek(1.)
        self.assertEqual(self.kinds(),{"left","right","brake"})
        self.assertEqual(len(s.lights),3)
        s.set_states("hazards")
        self.assertEqual([any(o.surface.color) for o in s.optics],[True,True,False])
        s.seek(1.7)
        self.assertFalse(s.lights)
        s.set_states("brake")
        self.assertTrue(all(any(o.surface.color) for o in s.optics))

    def test_generated_contact_projects_once_and_preserves_distinct_repeaters(self):
        from test_lamp_simulation import scene, chip, preview
        self.load(PANEL)
        s = self.sim
        host, data, records = scene(3)
        for i in range(3):
            key = chip(data,records,i,"indicator_lm","side")
            contact = "indicator_lm1" if i<2 else "indicator_lm2"
            data["switches"][key].update(contact=contact, joint="mirror_glass_l",
                                           contactPosition=[-.9,.8,.5])
        records.clear()
        s.records, s.space, s.optics = preview(host,data,records)
        s.available = {"left"}
        s.populate()
        s.set_states("left")
        self.assertEqual(len(s.lights),2)
        self.assertTrue(all(any(o.surface.color) for o in s.optics))
        self.assertEqual(s.lights[0].position,s.lights[1].position)

    def test_lamp_projection_follows_only_its_moving_panel_without_drift(self):
        from lamp_simulation import Optic
        from lighting_panel import Surface
        from panel_preview import Pose
        from test_panel_preview import model
        self.load(PANEL)
        s = self.sim
        doc, model_scene, *details = model()
        model_scene.parts.fitted = True
        pose = Pose(doc, model_scene, *details)
        self.host.panel_preview.pose = pose
        s.view.parts = model_scene.parts
        s.view.source_bounds = model_scene.frame
        s.space = Space(SimpleNamespace(view=s.view,p={"config":{"orientation":[0,0,0,1]}},
                                        lod=SimpleNamespace(currentIndex=lambda:1)),np.eye(4))
        s.optics = [Optic(str(i),"reverse","right",(0.,float(i),1.),(180.,0.),"","test",
                          Surface(2,np.arange(3*i+3,3*i+6),[0.,0.,0.],False)) for i in range(2)]
        s.available = {"reverse"}
        s.populate()
        s.set_states("reverse")
        moving,fixed = s.lights
        slider = self.host.panel_preview.sliders["trunk"]
        for angle in (30,60,15,0):
            slider.setValue(angle)
            expected = model_scene.parts[2][2][3]
            np.testing.assert_allclose(s.lights[0].position,expected,atol=1.e-6)
            np.testing.assert_allclose(s.lights[0].direction,expected,atol=1.e-6)
            self.assertEqual(s.lights[1],fixed)
            self.assertEqual(s.lights[0].range,moving.range)
            self.assertEqual(s.lights[0].inner,moving.inner)
            self.assertEqual(s.lights[0].outer,moving.outer)
        self.assertEqual((moving,fixed),s.lights)

    def test_combined_states_idle_reuse_and_no_project_writes(self):
        s = self.sim
        before = self.load()
        self.assertFalse(s.states)
        self.assertFalse(s.lights)
        self.assertNotIn("plate",s.available)
        self.assertNotIn("interior",s.available)
        self.assertEqual(s.controlled,{u.index for u in s.surfaces})
        original = tuple(id(u.indices) for u in s.surfaces)
        overlay = [s.surfaces[0]]
        merged = s.combined(overlay)
        s.set_states("low","tail","reverse","hazards","parking")
        self.assertEqual(self.kinds(),{"low","tail","reverse","left","right"})
        self.assertTrue(s.frame_button.isEnabled())
        selection = s.view.selection
        s.frame_lights()
        self.assertTrue(s.view.perspective)
        self.assertLess(s.view.zoom,1.)
        self.assertEqual(s.view.selection,selection)
        self.assertTrue(any(any(u.color) for u in s.surfaces))
        s.seek(.42)
        self.assertEqual(self.kinds(),{"low","tail","reverse"})
        self.assertFalse(any(any(o.surface.color) for o in s.optics if o.kind in ("left","right")))
        s.seek(.75)
        s.set_states("low","high","tail","brake","left")
        self.assertEqual(self.kinds(),{"high","brake","left"})
        s.seek(1.1)
        self.assertEqual(self.kinds(),{"high","brake"})
        self.assertIs(s.combined(overlay),merged)
        self.assertEqual(tuple(id(u.indices) for u in s.surfaces),original)
        s.play()
        self.assertTrue(s.clock.isActive())
        s.set_states("reverse")
        self.assertFalse(s.clock.isActive())
        s.all_off()
        self.assertFalse(s.lights)
        self.assertFalse(any(any(u.color) for u in s.surfaces))
        s.enable(False)
        self.assertIs(s.combined(overlay),overlay)
        self.assertEqual(self.host.p["config"],before)

    def test_indicators_segmentation_pause_frequency_and_cycle(self):
        self.load()
        s = self.sim
        s.sequential.setChecked(True)
        s.frequency.setValue(1.)
        s.set_states("hazards")
        def lit(kind):
            return sum(any(o.surface.color) for o in s.optics if o.kind==kind)
        self.assertEqual(lit("left"),lit("right"))
        start = lit("left")
        s.seek(.4)
        self.assertGreater(lit("left"),start)
        self.assertEqual(lit("left"),lit("right"))
        s.seek(.51)
        self.assertFalse(s.lights)
        s.frequency.setValue(2.)
        self.assertEqual(self.kinds(),{"left","right"})
        with patch("light_simulator.time") as clock:
            clock.monotonic.return_value = 10.
            s.speed.setValue(2.)
            s.seek(0)
            s.play()
            clock.monotonic.return_value = 10.15
            s.tick()
            self.assertFalse(s.lights)
            s.pause()
            clock.monotonic.return_value = 20.
            self.assertAlmostEqual(s.now(),.30)
            s.all_off()
            s.cycle.setChecked(True)
            for i in range(s.group.count()):
                s.seek(i*2)
                self.assertEqual(self.kinds(),{s.group.itemData(i)})
            s.restart()
            self.assertEqual(s.now(),0.)

    def test_single_headlight_photometry_and_reset(self):
        before = self.load()
        s = self.sim
        s.set_states("low")
        both = s.lights
        self.assertEqual(len(both),2)
        s.sides.setCurrentIndex(1)
        low, = s.lights
        self.assertIn(low,both)
        s.set_states("high")
        high, = s.lights
        self.assertGreater(high.range,low.range)
        self.assertGreater(high.intensity,low.intensity)
        self.assertGreater(high.inner,low.inner)
        self.assertGreater(high.direction[1],low.direction[1])
        np.testing.assert_allclose(high.position,low.position)
        s.sides.setCurrentIndex(2)
        other, = s.lights
        self.assertNotEqual(other.position,high.position)
        s.set_temperature(3200)
        self.assertEqual(s.lights[0].color,temperature(3200))
        s.set_temperature(8500)
        active, = [o.surface for o in s.optics if o.surface and any(o.surface.color)]
        np.testing.assert_allclose(np.array(active.color)/max(active.color),temperature(8500))
        s.group.setCurrentIndex(s.group.findData("high"))
        s.fields["inner"].setValue(50.)
        self.assertGreater(s.lights[0].inner,s.lights[0].outer)
        s.fields["power"].setValue(0.)
        self.assertFalse(s.lights)
        s.reset_group()
        self.assertEqual(s.lights[0].intensity,other.intensity)
        s.reset()
        self.assertFalse(s.lights)
        self.assertFalse(s.kelvin)
        self.assertFalse(s.clock.isActive())
        self.assertEqual(self.host.p["config"],before)

    def test_live_native_pivot_aim_and_suspended_edits(self):
        self.load()
        s = self.sim
        s.set_states("low")
        before = s.lights
        self.panel.mode.setCurrentIndex(1)
        e = self.panel.emitters
        e.fields[0].setValue(e.read()[0]+.02)
        view = self.host.view
        self.assertNotEqual(s.lights[0].position,before[0].position)
        np.testing.assert_allclose(s.lights[0].position,view.targets[view.selected],atol=1.e-6)
        self.assertEqual(s.lights[1],before[1])
        e.fields[3].setValue(12)
        e.fields[4].setValue(-7)
        self.assertAlmostEqual(s.lights[0].direction[1],-np.sin(radians(7)))
        self.assertGreater(s.lights[0].direction[2],0.)
        e.active.setChecked(False)
        self.assertEqual(s.lights,before)
        # This marker starts as an offline estimate. Its explicit edit must
        # immediately become authoritative, without replacing the mesh.
        e.pick(next(k for k,r in e.records.items() if r[0]=="indicator_lf"))
        e.fields[0].setValue(e.read()[0]+.05)
        s.set_states("left")
        np.testing.assert_allclose(s.lights[0].position,view.targets[view.selected],atol=1.e-6)

    def test_switch_mask_uses_native_colour_and_persists_without_texture(self):
        self.load(PANEL)
        p,s = self.panel,self.sim
        p.mode.setCurrentIndex(0)
        p.tree_items["8:0"].setSelected(True)
        p.role.setCurrentIndex(p.role.findData("low"))
        p.color=[.1,.4,.7]
        p.strength.setValue(3.)
        p.mask.setCurrentText("Native switch")
        self.assertFalse(p.strength.isEnabled())
        self.assertFalse(p.tint.isEnabled())
        p.apply()
        self.assertEqual(self.host.p["config"]["lighting"]["changes"]["8:0"]["mask"],"Native switch")
        s.set_states("low")
        self.assertTrue(any(o.source=="Native switch (game colour)" for o in s.optics))
        self.assertFalse(any(b.color==(.1,.4,.7) for b in s.lights))
        s.enable(False)
        p.preview.setChecked(True)
        active=next(x for x in p.overlay if x.selected)
        self.assertEqual(active.color,[7.]*3)
        p.tree.clearSelection()
        self.assertTrue(any(x.index==active.index and x.color==active.color for x in p.overlay))
        p.tree_items["8:0"].setSelected(True)
        p.mask.setCurrentText("Solid")
        np.testing.assert_allclose(next(x.color for x in p.overlay if x.selected),[.3,1.2,2.1])
        self.assertTrue(p.strength.isEnabled())
        self.assertTrue(p.tint.isEnabled())

    def test_preview_assignment_is_separate_from_persistent_edit(self):
        self.load(PANEL)
        p,s = self.panel,self.sim
        p.mode.setCurrentIndex(0)
        p.tree_items["8:0"].setSelected(True)
        p.change(dict(role="low",color=[.1,.4,.7],strength=3.,mask="Solid"))
        original = deepcopy(self.host.p["config"])
        s.set_states("low")
        manual = [o for o in s.optics if o.source=="Surface assignment"]
        self.assertTrue(manual)
        for o in manual:
            np.testing.assert_allclose(o.surface.color,[.3,1.2,2.1])
        self.assertTrue(any(b.color==(.1,.4,.7) for b in s.lights))
        p.history(False)
        self.assertTrue(all(b.color==(1.,1.,1.) for b in s.lights))
        p.history(True)
        p.tree_items["8:0"].setSelected(True)
        p.preview_role.setCurrentIndex(p.preview_role.findData("fog"))
        p.assign_preview()
        self.assertIn("fog",self.kinds())
        self.assertEqual(self.host.p["config"],original)
        s.reset()
        self.assertNotIn("fog",s.available)
        self.assertEqual(self.host.p["config"],original)

    def test_light_edits_use_original_digest_and_live_material_output(self):
        self.load(PANEL)
        from automotive import plan
        from light_assignments import fingerprint
        from material_edits import apply
        h,p,s = self.host,self.panel,self.sim
        material = next(o.material for o in s.optics if o.kind=="low")
        original = h.material_editor.original
        digest = fingerprint(original,h.data)
        def edit(strength):
            values = {"emissiveFactor":[1.,.4,.15],"emissiveStrength":strength}
            cfg = {"material_edits":{str(material):values}}
            doc = apply(original,cfg,preview=True)
            h.doc.clear()
            h.doc.update(doc)
            h.view.rows = plan(h.doc)
            h.view.material_changed()
        s.set_states("low")
        edit(3.)
        self.assertEqual(len(s.lights),2)
        for beam in s.lights:
            np.testing.assert_allclose(beam.color,[1.,.4,.15])
        edit(0.)
        self.assertFalse(s.lights)
        p.mode.setCurrentIndex(0)
        p.tree_items["8:0"].setSelected(True)
        p.change({"role":"ignore"})
        self.assertEqual(h.p["config"]["lighting"]["source"],digest)
        self.assertFalse(any(o.key.startswith("8:0:") for o in s.optics))
        edit(2.)
        self.assertEqual(len(s.lights),1)
        with patch("light_simulator.collect",side_effect=AssertionError("scalar edit rebuilt geometry")):
            edit(1.5)
            self.assertEqual(len(s.lights),1)
        edit(0.)
        s.all_off()
        edit(3.)
        self.assertFalse(s.states)
        self.assertFalse(s.lights)

    def test_advanced_preview_role_and_native_overrides_take_precedence(self):
        self.load(PANEL)
        s, cfg = self.sim,self.host.p["config"]
        key = next(o.anchor for o in s.optics if o.kind=="low" and o.side=="left")
        advanced = dict(role="low",position=[-.3,1.,-1.6],yaw=14.,pitch=-10.)
        cfg["light_preview"] = dict(changes={key:advanced})
        s.refresh(True)
        s.set_states("low")
        s.sides.setCurrentIndex(1)
        bulb, = s.lights
        np.testing.assert_allclose(bulb.position,s.space.point(advanced["position"]))
        self.assertAlmostEqual(bulb.direction[1],-np.sin(radians(10)))
        cfg["headlamp_aim"] = {key:[-5.,-2.]}
        cfg["light_positions"] = {key:[-.4,.9,-1.7]}
        s.relight()
        np.testing.assert_allclose(s.lights[0].position,s.space.point(cfg["light_positions"][key]))
        self.assertAlmostEqual(s.lights[0].direction[1],-np.sin(radians(2)))
        del cfg["headlamp_aim"],cfg["light_positions"]
        advanced["role"] = "fog"
        s.refresh(True)
        s.set_states("fog")
        self.assertEqual(self.kinds(),{"fog"})

    def test_edited_rear_colour_and_intensity_survive_surface_selection(self):
        self.load()
        panel=self.panel
        panel.mode.setCurrentIndex(0)
        key = next(k for k in panel.rear if panel.rear[k][3]["role"]=="brake")
        item=panel.rear[key][3]
        item.update(color=[.85,.03,.07],strength=3.25)
        panel.expand(panel.tree_items[key.rsplit(":",1)[0]])
        panel.tree_items[key].setSelected(True)
        self.assertEqual(panel.color,item["color"])
        self.assertEqual(panel.strength.value(),item["strength"])
        panel.apply()
        self.assertEqual(panel.changes[key]["color"],item["color"])
        self.assertEqual(panel.changes[key]["strength"],item["strength"])
        self.assertIn("Static",panel.scope.text())

    def test_new_anchor_without_geometry_follows_edit_and_reset(self):
        self.load()
        s=self.sim
        self.panel.mode.setCurrentIndex(0)
        self.panel.tree_items["53:0"].setSelected(True)
        self.panel.change(dict(role="ignore"))
        self.assertNotIn("brake",s.available)
        self.panel.mode.setCurrentIndex(1)
        e=self.panel.emitters
        e.pick(next(k for k,r in e.records.items() if r[0]=="brakelight_l"))
        e.fields[0].setValue(e.read()[0]+.02)
        self.assertTrue(any(o.anchor==e.view.selected for o in s.optics))
        s.set_states("brake")
        np.testing.assert_allclose(s.lights[0].position,
                                   e.view.targets[e.view.selected],atol=1.e-6)
        e.history(False)
        self.assertNotIn("light_positions",self.host.p["config"])
        self.assertNotIn("brake",s.available)

    def test_optional_plate_joint_requires_edit_and_keeps_mirror_off(self):
        self.load()
        s=self.sim
        self.panel.mode.setCurrentIndex(1)
        e=self.panel.emitters
        from emitter_panel import anchors
        def augmented(*args,**kwargs):
            records,middle,fit=anchors(*args,**kwargs)
            records["joint:platelight"]=("platelight",[0.,.4,2.],None,"Optional donor joint")
            return records,middle,fit
        with patch("emitter_panel.anchors",side_effect=augmented):
            e.start()
            e.pick("joint:platelight")
            self.assertFalse(e.mirror.isEnabled())
            self.assertFalse(e.fields[3].isEnabled())
            self.assertNotIn("plate",s.available)
            e.fields[1].setValue(.45)
            s.set_states("plate")
            self.assertEqual(len(s.lights),1)
            np.testing.assert_allclose(s.lights[0].position,e.view.targets[e.view.selected],atol=1.e-6)
            e.active.setChecked(False)
            self.assertNotIn("plate",s.available)
            e.history(False)
            self.assertIn("plate",s.available)
            e.reset_selected()
            self.assertNotIn("plate",s.available)

    def test_static_preview_does_not_double_dynamic_emission(self):
        self.load(PANEL)
        p,s = self.panel,self.sim
        p.mode.setCurrentIndex(0)
        s.enable(False)
        p.preview.setChecked(True)
        p.tree_items["8:0"].setSelected(True)
        static = p.overlay
        self.assertTrue(any(x.selected for x in static))
        self.assertTrue(any(not x.selected for x in static))
        s.enable(True)
        self.assertFalse(p.preview.isEnabled())
        self.assertTrue(p.preview.isChecked())
        s.all_off()
        combined = s.combined(static)
        self.assertTrue(any(x.selected for x in combined))
        self.assertFalse(any(any(x.color) for x in combined if not x.selected))
        s.enable(False)
        self.assertTrue(p.preview.isEnabled())
        self.assertIs(s.combined(static),static)

    def test_switching_project_does_not_reuse_draw_indices(self):
        self.load()
        s = self.sim
        s.set_states("low","brake","hazards")
        s.set_temperature(3200)
        s.play()
        self.load(PANEL)
        self.assertFalse(s.clock.isActive())
        self.assertFalse(s.kelvin)
        self.assertFalse(s.lights)
        self.assertFalse(s.preview_roles)
        self.assertEqual(s.available,{"low","high","tail"})
