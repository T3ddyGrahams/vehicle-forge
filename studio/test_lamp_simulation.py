"""Visible switched surfaces, moving auxiliary contacts and preview-only fallbacks."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from lamp_preview import assembly_key
from lamp_simulation import active_parameters, collect, indicator_pose, project


def scene(count=1):
    # All source centres deliberately lie on the right, behind the cabin.
    # A verified circuit must take precedence over this estimate.
    xyz = np.array([[.2, 0., 1.], [.4, .1, 1.], [.4, 0., 1.]])
    part = (0, 0, xyz, None, np.array([0, 1, 2]))
    view = SimpleNamespace(part_keys=[(i, 0) for i in range(count)], parts=[part]*count,
                           source_bounds=[[-1., -1., -2.], [1., 1., 2.]],
                           rows=[dict(name="lamp", role="light", emission=[0., 0., 8.])])
    cfg = dict(orientation=[0., 0., 0., 1.])
    host = SimpleNamespace(view=view, p={"config": cfg}, doc={"materials": [{}]},
                           lod=SimpleNamespace(currentIndex=lambda: 0))
    data = dict(bounds=view.source_bounds, lamps={}, all_emitters={}, regions={}, switches={},
                manual={}, rear={}, led={}, white=set())
    return host, data, {}


def preview(host, data, records, placement=None, assignments=None):
    def anchors(host, *, evidence, automatic):
        evidence.update(data)
        return records, 0., np.eye(4) if placement is None else placement

    with patch("emitter_panel.anchors", side_effect=anchors):
        return collect(host, None, assignments or {})


def chip(data, records, i, name, role, *, unlit=False):
    key = f"{i}:0:0"
    pos = [.25, .6, 1.]
    data["all_emitters"][key] = dict(role=role, side="right", position=pos, material=0)
    data["regions"][key] = [0, 1, 2]
    data["switches"][key] = dict(requested=name, role=role, joint=None if unlit else name,
                                 mode="unlit" if unlit else "switch")
    if not unlit:
        records[key] = (name, pos, None, "Detected geometry")
    return key


class LampPreview(unittest.TestCase):
    def test_combined_turn_requires_a_lateral_verified_switch(self):
        from lamp_simulation import RED
        host,data,records = scene()
        key = chip(data,records,0,"brakelight_l","brake")
        lamp = data["lamps"][key] = data["all_emitters"][key]
        lamp.update(side="left", yaw=180., combinedTurn=True, manual=True, explicit=False)
        decision = data["switches"][key]
        decisions = data["switches"]
        data["switches"] = None
        offline, = preview(host,data,records)[2]
        self.assertEqual((offline.kind,offline.turn_side,offline.color),("brake","left",RED))
        data["switches"] = decisions
        ordinary, = preview(host,data,records)[2]
        self.assertFalse(ordinary.turn_side)
        decision.update(combinedTurn=True)
        records["unused"] = ("indicator_lr", records[key][1], None, "Imported joint")
        combined, = preview(host,data,records)[2]
        self.assertEqual((combined.kind,combined.turn_side,combined.side),("brake","left","left"))
        self.assertEqual((combined.anchor,combined.color),(key,RED))
        del records["unused"]
        decision.update(requested="brakelight_m", joint="brakelight_m")
        center, = preview(host,data,records)[2]
        self.assertEqual((center.side,center.turn_side),("center",""))
        decision.update(mode="unlit",joint=None)
        self.assertFalse(preview(host,data,records)[2])

    def test_combined_stop_reaches_all_owned_uv_islands_but_no_other_chip(self):
        host,data,records = scene()
        points = host.view.parts[0][2]
        host.view.parts[0] = (0,0,np.vstack([points]*4),None,np.arange(12))
        key = "0:0:0"
        data["regions"][key] = list(range(9))
        data["lamps"][key] = dict(role="brake",side="left",yaw=180,combinedTurn=True)
        data["switches"] = None
        for i in (0,3,6,9):
            data["rear"][f"0:0:{i}"] = ((0,0),0,list(range(i,i+3)),dict(role="brake",static=i==6))
        before = deepcopy(data)
        lights = preview(host,data,records)[2]
        self.assertEqual([o.turn_side for o in lights],["left","left","",""])
        self.assertEqual([o.contact for o in lights],[key,key,"",""])
        self.assertEqual(before,data)
        data["switches"] = {}
        self.assertFalse(any(o.turn_side for o in preview(host,data,records)[2]))
        data["switches"] = None
        data["regions"][key].remove(4)
        self.assertEqual([o.turn_side for o in preview(host,data,records)[2]],["left","","",""])

    def test_red_and_amber_rear_indicators_are_distinct_from_the_front(self):
        from lamp_simulation import AMBER, RED
        host,data,records = scene(3)
        for i,(name,tone) in enumerate((("indicator_lr","red"),("indicator_rr","amber"),
                                        ("indicator_lf","red"))):
            key = chip(data,records,i,name,"indicator")
            data["all_emitters"][key].update(rearTone=tone,yaw=180. if i<2 else 0.)
        _,space,lights = preview(host,data,records)
        self.assertEqual([(o.kind,o.aim[0]) for o in lights],[("left",180.),("right",180.),("left",0.)])
        self.assertEqual([project(o,space,records,{}, {},host.view.rows,0)[0].color for o in lights],
                         [RED,AMBER,AMBER])
        self.assertFalse(any(o.turn_side for o in lights))

    def test_manual_colour_and_advanced_override_do_not_inherit_a_shared_stop(self):
        host,data,records = scene()
        key = chip(data,records,0,"brakelight_r","brake")
        data["all_emitters"][key].update(combinedTurn=True)
        data["switches"][key].update(combinedTurn=True)
        data["manual"][key] = ((0,0),0,[0,1,2],dict(role="brake",mask="Solid",color=[.2,.3,.7],strength=4.))
        manual, = preview(host,data,records)[2]
        self.assertEqual((manual.color,manual.strength,manual.turn_side),((.2,.3,.7),4.,""))
        data["manual"].clear()
        host.p["config"]["light_preview"] = dict(changes={key:dict(role="reverse",position=[1.,1.,1.],yaw=180.)})
        advanced, = preview(host,data,records)[2]
        self.assertEqual((advanced.kind,advanced.turn_side),("reverse",""))
        temporary, = preview(host,data,records,assignments={"0:0":"brake"})[2]
        self.assertFalse(temporary.turn_side)

    def test_combined_rear_guides_and_diagnostics_use_the_actual_contact(self):
        from import_rules import check_rear_switches
        from lighting_editor import guide_color
        lamps = {k:dict(role="brake",side=k,combinedTurn=True,yaw=180.) for k in ("left","right","center")}
        self.assertEqual(guide_color(lamps["left"],"left indicator"),guide_color(lamps["left"],"brake"))
        self.assertIsNone(guide_color(lamps["left"],"right indicator"))
        self.assertIsNone(guide_color(lamps["center"],"hazards"))
        self.assertEqual(guide_color(dict(role="indicator",side="left",yaw=180.,rearTone="red"),"hazards"),
                         guide_color(lamps["left"],"brake"))
        issues = []
        a = SimpleNamespace(issue=lambda *args,**kwargs:issues.append(args[2]))
        switches = dict(l=dict(role="brake",mode="switch",joint="lamp",requested="brakelight_l",combinedTurn=True),
                        r=dict(role="indicator",mode="switch",joint="indicator_rf",requested="indicator_rf"))
        check_rear_switches(a,lamps,None)
        self.assertFalse(issues)
        check_rear_switches(a,lamps,switches)
        self.assertEqual(len(issues),1)
        self.assertIn("right",issues[0])
        switches["r"].update(requested="indicator_rr1",joint="indicator_rr1")
        check_rear_switches(a,lamps,switches)
        self.assertEqual(len(issues),1)
        switches["r"]["mode"]="unlit"
        check_rear_switches(a,lamps,switches)
        self.assertEqual(len(issues),2)

    def test_headlight_side_and_upper_beam_follow_the_resolved_circuit(self):
        for suffix, side in (("l","left"),("r","right")):
            host, data, records = scene()
            # A clipped source island can be across the centre line from its socket.
            if side == "right":
                host.view.parts[0][2][:,0] *= -1
            key = chip(data, records, 0, "headlight_"+suffix, "low")
            records["upper"] = ("headlight_hi_"+suffix, records[key][1], key, "Shared low beam")
            _, _, lamps = preview(host, data, records)
            self.assertEqual([(o.kind,o.side,o.anchor) for o in lamps],
                             [("low",side,key), ("high",side,"upper")])

    def test_static_preview_uses_linear_hdr_pass_and_manual_mask_uvs(self):
        from lighting_panel import LightingPanel
        from preview_renderer import Preview
        emitter={"index":1,"texCoord":1}
        base={"index":0}
        host,_,_=scene()
        host.doc["materials"][0]["emissiveTexture"]=emitter
        panel=SimpleNamespace(host=host,preview=SimpleNamespace(isChecked=lambda:True),
                              prims={"0:0":{"material":0}})
        view=host.view
        view.emissive=True
        renderer=Preview.__new__(Preview)
        renderer.draws=[(0,0,0,3,(base,None,None,emitter),None)]
        renderer.handles={(0,(True,False,False,True)):[11,0,0,22]}
        renderer.buffers,renderer.bases,renderer.textures=[1,2],[0],{}
        renderer.overlay=SimpleNamespace(islands=None,set_islands=lambda *args:None)
        renderer.loc=lambda name:name
        renderer.texture=lambda *args:33
        for kind,coverage,texture in (("Solid",0,None),("Source emission",1,22),
                                      ("Base color texture",2,11),("Neutral highlights",3,11),
                                      ("Custom PNG",2,33),("Native switch",0,None)):
            for selected in (True,False):
                with self.subTest(mask=kind,selected=selected):
                    item=dict(color=[.5,.1,.2],strength=3.,mask=kind,png="payload")
                    surface=LightingPanel.preview_surface(panel,0,np.arange(3),"0:0","low",item,selected)
                    panel.overlay=[surface]
                    with patch("preview_renderer.g") as gl:
                        renderer.lighting_pass(view,0,panel,set(),False)
                    gl.glUniform1i.assert_any_call("mode",4)
                    gl.glUniform1i.assert_any_call("lampMask",coverage)
                    if texture:
                        gl.glBindTexture.assert_called_with(gl.GL_TEXTURE_2D,texture)
                    expected=[7.,7.,7.] if kind=="Native switch" else [1.5,.3,.6]
                    np.testing.assert_allclose(gl.glUniform4f.call_args.args[1:4],expected)

    def test_switch_uses_compiled_mask_while_manual_source_retains_rgb(self):
        import hashlib
        from io import BytesIO
        from PIL import Image
        from preview_renderer import Preview
        from signal_lamps import signal_texture
        source = Image.new("RGBA",(2,1))
        source.putdata([(198,0,0,128),(40,110,222,255)])
        buffer = BytesIO()
        source.save(buffer,"PNG")
        payload = buffer.getvalue()
        digest = hashlib.sha256(payload).hexdigest()
        host,data,records = scene()
        key = chip(data, records, 0, "taillight_r", "tail")
        ref = {"index":0, "texCoord":1}
        material = host.doc["materials"][0]
        material["emissiveTexture"] = ref
        host.doc.update(textures=[{"source":0}],images=[{"bufferView":0}])
        view = host.view
        view.source, view.doc, view.blob, view.emissive = None, host.doc, b"", True
        renderer = Preview.__new__(Preview)
        renderer.bases, renderer.buffers = [0], [1,2]
        renderer.draws = [(0,0,0,3,(None,None,None,ref),None)]
        renderer.textures, renderer.sizes = {},{}
        renderer.bytes = renderer.uploads = 0
        renderer.batch_limit = 512
        renderer.handles = {(0,(False,False,False,True)):[0,0,0,23]}
        renderer.overlay = SimpleNamespace(islands=None, set_islands=lambda *args:None)
        renderer.loc = lambda name:name

        def draw():
            lamp, = preview(host,data,records)[2]
            lamp.surface.color[:] = [1.,.1,.05]
            view.simulator = SimpleNamespace(enabled=True, combined=lambda _: [lamp.surface])
            with patch("preview_renderer.image_bytes",return_value=(payload,"png")), \
                    patch("preview_renderer.g") as gl:
                gl.glGenTextures.return_value = 31
                renderer.lighting_pass(view,0,None,set(),False)
                gl.glUniform1i.assert_any_call("lampMask",1)  # Authored emissive UV channel.
                return gl

        for proof in (None,digest,"stale"):
            lamp = data["all_emitters"][key]
            lamp["redMaskSha256"] = proof
            expected = signal_texture(material,lamp,lambda *_:payload)
            with Image.open(BytesIO(expected)) as image:
                uploaded = draw().glTexImage2D
                uploaded.assert_called_once()
                self.assertEqual(uploaded.call_args.args[-1],image.tobytes())
            self.assertEqual(draw().glTexImage2D.call_count,0)
        data["manual"][key] = ((0,0),0,[0,1,2],dict(role="tail",color=[.7,.1,.4],
                                                   strength=4.,mask="Source emission"))
        gl = draw()
        gl.glTexImage2D.assert_not_called()
        gl.glBindTexture.assert_called_with(gl.GL_TEXTURE_2D,23)
        self.assertFalse(renderer.textures)

    def test_only_the_qualified_front_island_uses_the_exported_led_variant(self):
        from lamp_preview import surface_plan
        host,data,records = scene(2)
        host.doc["materials"][0].update(emissiveFactor=[.8]*3,emissiveTexture={"index":0},
              extensions={"KHR_materials_emissive_strength":{"emissiveStrength":3.}})
        host.view.rows[0].update(emission=[2.4]*3,notes=[])
        for i in range(2):
            key = f"{i}:0:0"
            data["lamps"][key] = dict(role="daytime",material=0,side="right",position=[.1,.2,-.8])
            data["regions"][key] = [0,1,2]
        data["led"] = {"0:0:0":(0,"right",[0,1,2],True,"daytime")}
        variant, slots = surface_plan(host.doc,host.p["config"],host.view.rows,
                                      dict(leds=data["led"],edits={},white=set()))
        material = variant["materials"][slots[0,0][0]]
        power = material["extensions"]["KHR_materials_emissive_strength"]["emissiveStrength"]
        _,space,(qualified,other) = preview(host,data,records)
        self.assertEqual(qualified.surface.mask,"signal:")
        self.assertIs(other.surface.mask,True)
        np.testing.assert_allclose(project(qualified,space,{}, {}, {},host.view.rows,0)[1],
                                   np.asarray(material["emissiveFactor"])*power)
        np.testing.assert_allclose(project(other,space,{}, {}, {},host.view.rows,0)[1], [2.4]*3)

    def test_signal_budget_reserves_one_extra_upload_per_active_atlas_variant(self):
        from preview_renderer import texture_limit
        host,_,_ = scene()
        view = host.view
        view.emissive = True
        view.doc = dict(images=[{}]*5,textures=[dict(source=i) for i in range(5)])
        view.simulator = SimpleNamespace(enabled=True,surfaces=[SimpleNamespace(mask="signal:",index=0)])
        draws = [(None,i,None,None,[None,None,None,{"index":i}],None) for i in range(5)]
        limit = texture_limit(view,draws,4096)
        self.assertLessEqual(limit**2*6*6,512<<20)
        view.simulator.surfaces *= 30
        self.assertEqual(texture_limit(view,draws,4096),limit)
        view.simulator.enabled = False
        self.assertEqual(texture_limit(view,draws,4096),4096)

    def test_static_source_texture_has_no_duplicate_anchor_or_projector(self):
        host,data,records = scene(2)
        key=chip(data,records,1,"taillight_r","tail")
        records[key]=("taillight_r",[.31,.2,1.3],object(),"Detected geometry")
        host.doc["materials"][0]["pbrMetallicRoughness"]={"baseColorTexture":{"index":2}}
        data["rear"]["0:0:0"]=((0,0),0,[0,1,2],dict(role="tail",color=[1.,1.,1.],
                 mask="Base color texture",strength=.5,static=True))
        _,space,optics=preview(host,data,records)
        self.assertEqual(len(optics),2)
        artwork,switched=optics
        self.assertEqual(artwork.surface.mask,"diffuse")
        self.assertFalse(artwork.anchor)
        self.assertFalse(artwork.switched)
        self.assertTrue(artwork.static)
        self.assertEqual(switched.anchor,key)
        self.assertTrue(switched.switched)
        beam,visible=project(artwork,space,records,{},{"power":80},host.view.rows,0)
        self.assertEqual(beam.intensity,0.)
        np.testing.assert_allclose(visible,[.5,.5,.5])

    def test_bilateral_lens_keeps_one_visible_range_and_both_physical_origins(self):
        host,data,records = scene()
        key = chip(data,records,0,"taillight_l","tail")
        data["switches"][key].update(requested="taillight_m",sharedSwitch=True)
        data["all_emitters"][key]["side"] = "center"
        records[key] = ("taillight_l",[-.35,.35,1.8],None,"Detected geometry")
        records["joint:taillight_r"] = ("taillight_r",[.35,.35,1.8],None,"Detected geometry")
        _,space,optics = preview(host,data,records)
        strip, = optics
        self.assertIsNotNone(strip.surface)
        self.assertIsNone(strip.partner.surface)
        self.assertEqual(strip.partner.anchor,"joint:taillight_r")
        for lamp,x in ((strip,-.35),(strip.partner,.35)):
            beam,_ = project(lamp,space,records,{}, {},host.view.rows,0)
            np.testing.assert_allclose(beam.position,space.point([x,.35,1.8]))
        del data["switches"][key]["sharedSwitch"]
        self.assertIsNone(preview(host,data,records)[2][0].partner)

    def test_daytime_switch_overrides_a_review_hint_without_mutating_the_scan(self):
        host, data, records = scene()
        key = chip(data, records, 0, "drlight_lf", "daytime")
        data["all_emitters"][key].update(role="review", secondaryRunning=True)
        data["lamps"][key] = data["all_emitters"][key]
        _, space, optics = preview(host, data, records)
        self.assertEqual([(o.kind, o.anchor, o.switched) for o in optics], [("daytime", key, True)])
        self.assertEqual(data["all_emitters"][key]["role"], "review")

    def test_one_cluster_can_move_and_stay_fixed_without_lighting_a_rejected_insert(self):
        host, data, records = scene()
        key = chip(data, records, 0, "reversinglight_r", "reverse")
        parent = data["all_emitters"][key]
        data["lamps"][key] = parent
        data["regions"][key] = list(range(6))
        child = "0:0:3"
        data["switches"][child] = dict(joint=None, mode="unlit", role="reverse")
        data["switch_sections"] = {key: (parent, [3,4,5]), child: (parent, [0,1,2])}
        v = host.view.parts[0][2]
        host.view.parts[0] = (0, 0, np.concatenate([v,v]), None, np.arange(6))
        _, space, optics = preview(host, data, records)
        patch_light, = optics
        self.assertEqual(patch_light.surface.indices.tolist(), [3,4,5])
        self.assertFalse(space.unlit)
        self.assertEqual(list(data["all_emitters"]), [key])

    def test_advanced_keeps_recovered_strip_and_includes_only_explicit_mesh(self):
        from lamp_preview import editable_lamps, source_key
        host, _, _ = scene()
        host.p["source"], host.data = "scene.glb", b""
        strip = "1:0:0"
        added = "2:0:3"
        lamps = {strip: dict(role="daytime", confidence="medium", pairedDaytime=True)}
        ranges = {strip: [0,1,2]}
        scan = lamps, ranges, set(), {}, {}, [0.], host.view.source_bounds
        original = deepcopy(scan)
        host.lighting = SimpleNamespace(automatic=scan, token=source_key(host))

        def raw(doc, blob, cfg, included, *, regions):
            self.assertEqual(included, {"2:0"})
            regions.update({strip: [0,1], added: [3,4,5], "3:0:2": [2]})
            return {k: dict(role="low") for k in regions}

        def analyze(*args, automatic, **kwargs):
            found, ids = automatic[:2]
            self.assertEqual(ids[strip], [0,1,2])
            self.assertEqual(set(found), set(ids))
            return dict(lamps=found)

        with patch("vehicle_lighting.detect", side_effect=raw) as extra, \
                patch("light_assignments.analyze_emitters", side_effect=analyze):
            editable_lamps(host)[strip]["role"] = "fog"
            extra.assert_not_called()
            result = editable_lamps(host, {"2:0"})
        self.assertEqual(set(result), {strip, added})
        self.assertEqual(result[strip]["role"], "daytime")
        self.assertEqual(original, scan)

    def test_advanced_never_promotes_partial_or_manually_owned_led_regions(self):
        from lamp_preview import editable_lamps
        host, _, _ = scene()
        keys = ["0:0:0","1:0:0","2:0:0","3:0:0"]
        lamps = {k: dict(role="review", manual=k==keys[1]) for k in keys}
        plan = dict(lamps=lamps, regions={k: [0,1,2,3] for k in keys}, rear={}, white=set(), leds={})
        proposals = [(k,"daytime",[0,1] if k==keys[0] else [0,1,2,3],{}) for k in keys]
        proposals += [("2:0:4","daytime",[4,5],{}), ("3:0:3","low",[3],{})]
        plan["regions"]["2:0:0"] = [0,1,2,3,4,5]
        with patch("lamp_preview.detect",return_value=(plan,0,None)), \
                patch("lamp_preview.surface_roles",return_value=proposals):
            result = editable_lamps(host)
        self.assertEqual([result[k]["role"] for k in keys], ["review","review","daytime","review"])
        self.assertEqual(lamps[keys[2]]["role"], "review")

    def test_selection_and_scene_caches_follow_the_actual_source_and_template(self):
        from lamp_preview import donor_key, source_key
        host, _, _ = scene()
        host.data = bytes(12)
        cfg = host.p["config"]
        self.assertIsNone(donor_key(host.p))
        host.p["template"] = "previous"
        self.assertEqual(donor_key(host.p), "previous")
        cfg["donor"] = "selected"
        self.assertEqual(donor_key(host.p), "selected")
        stamp = source_key(host)
        cfg["light_positions"] = {"7:0": [1.,0.,1.]}
        self.assertEqual(stamp, source_key(host))
        cfg["ground_planes"] = [5]
        self.assertNotEqual(stamp, source_key(host))

    def test_rear_scan_reacts_to_assignment_and_joint_ownership_not_motion(self):
        from lamp_preview import source_key
        host, _, _ = scene()
        host.data = bytes(12)
        cfg = host.p["config"]
        stamp = source_key(host)
        cfg["light_positions"] = {"joint:brakelight_l": [1.,0.,1.]}
        self.assertNotEqual(stamp, source_key(host))
        stamp = source_key(host)
        cfg["light_positions"]["joint:brakelight_l"][1] = .25
        self.assertEqual(stamp, source_key(host))
        cfg["lighting"] = {"changes":{"0:0:0":{"role":"tail"}}}
        self.assertNotEqual(stamp, source_key(host))
        stamp = source_key(host)
        cfg["lighting"]["changes"]["0:0:0"]["role"] = "rear"
        self.assertNotEqual(stamp, source_key(host))
        stamp = source_key(host)
        host.view.rows[0]["authoredEmission"] = True
        self.assertNotEqual(stamp, source_key(host))

    def test_only_the_switched_lid_can_drive_reverse(self):
        host, data, records = scene(2)
        lid = chip(data, records, 0, "reversinglight_l", "reverse")
        bumper = chip(data, records, 1, "reversinglight_l", "reverse", unlit=True)
        data["lamps"][bumper] = data["all_emitters"][bumper]
        data["rear"][bumper] = ((1, 0), 0, [0, 1, 2], {"role": "reverse"})
        _, space, optics = preview(host, data, records)
        lamp, = optics
        self.assertEqual((lamp.anchor, lamp.surface.index, lamp.kind), (lid, 0, "reverse"))
        self.assertEqual(space.unlit, {1})
        cfg = host.p["config"]
        cfg["light_positions"] = {lid: [-.5, .25, 1.5]}
        self.assertEqual(active_parameters(lamp, records, cfg)[0], cfg["light_positions"][lid])
        cfg["inactive_lamp_edits"] = {lid: True}
        self.assertEqual(active_parameters(lamp, records, cfg)[0], records[lid][1])

    def test_rejection_does_not_blank_unrelated_vertices_or_a_preview_assignment(self):
        host, data, records = scene()
        chip(data, records, 0, "reversinglight_l", "reverse", unlit=True)
        _, space, optics = preview(host, data, records, assignments={"0:0": "fog"})
        self.assertEqual([o.kind for o in optics], ["rearFog"])
        self.assertFalse(space.unlit)
        _, _, points, _, _ = host.view.parts[0]
        host.view.parts[0] = (0, 0, np.vstack((points, points)), None, np.arange(6))
        _, space, optics = preview(host, data, records)
        self.assertFalse(space.unlit)
        self.assertFalse(optics)

    def test_numbered_indicators_follow_their_own_direction_and_socket(self):
        for side in ("left", "right"):
            for end, yaw in (("f", 0.), ("r", 180.), ("m", -90. if side=="left" else 90.)):
                for number in ("", "1", "2"):
                    with self.subTest(side=side, end=end, number=number):
                        host, data, records = scene()
                        stem = "indicator_" + side[0] + end
                        key = chip(data, records, 0, stem+number, "side" if end=="m" else "indicator")
                        data["switches"][key]["requested"] = stem
                        if number:
                            records["other"] = (stem, [0., 0., 0.], None, "Optional donor joint")
                        _, space, optics = preview(host, data, records)
                        lamp, = optics
                        self.assertEqual((lamp.kind, lamp.side, lamp.aim[0], lamp.anchor), (side, side, yaw, key))
                        beam, _ = project(lamp, space, records, host.p["config"], {}, host.view.rows, 0)
                        self.assertGreater(beam.color[0], beam.color[2])
        self.assertIsNone(indicator_pose("headlight_l"))

    def test_mirror_contact_uses_the_light_position_once_not_the_leaf_pivot(self):
        host, data, records = scene()
        key = chip(data, records, 0, "indicator_lm", "side")
        data["switches"][key].update(joint="mirror_glass_l", contact="indicator_lm1",
                                     contactPosition=[-.9, .8, .5], contactOffset=[.01, .02, .03])
        records.clear()
        records["joint:indicator_lm"] = ("indicator_lm", [.1, 0., 0.], None, "Optional donor joint")
        placement = np.diag([2., 2., 2., 1.])
        placement[:3, 3] = [.1, .1, .2]
        _, space, optics = preview(host, data, records, placement)
        lamp, = optics
        self.assertEqual((lamp.kind, lamp.aim[0], lamp.anchor), ("left", -90., ""))
        np.testing.assert_allclose(lamp.position, [-.5, .2, -.5])
        self.assertIn("indicator_lm1", lamp.source)

    def test_dormant_optional_indicator_requires_an_active_edit(self):
        host, data, records = scene(0)
        cfg = host.p["config"]
        for name in ("indicator_lm", "indicator_lr1", "indicator_rf2"):
            key = "joint:" + name
            records.clear()
            records[key] = (name, [.2, .5, 1.], None, "Optional donor joint")
            self.assertFalse(preview(host, data, records)[2])
            cfg["light_positions"] = {key: [.1, .4, .9]}
            lamp, = preview(host, data, records)[2]
            self.assertEqual((lamp.kind, lamp.aim[0]), indicator_pose(name))
            cfg["inactive_lamp_edits"] = {key: True}
            self.assertFalse(preview(host, data, records)[2])
            del cfg["light_positions"], cfg["inactive_lamp_edits"]

    def test_one_imported_optic_per_side_does_not_invent_sockets(self):
        from vehicle_lighting import single_optics
        host,data,records=scene(2)
        for n,side in enumerate(("left","right")):
            key=chip(data,records,n,"headlight_"+side[0],"low")
            row=data["all_emitters"][key]
            row.update(side=side,sourceChannel=n+1,verifiedSwitch=True)
            data["lamps"][key]=row
            data["switches"][key]["channel"]=n+1
        lamps,switches=data["lamps"],data["switches"]
        self.assertEqual(set(single_optics(lamps,switches,records).values()),
                         {"headlight_hi_l","headlight_hi_r"})
        optics=preview(host,data,records)[2]
        self.assertEqual(sorted(o.kind for o in optics),["high","high","low","low"])
        for optic in optics:
            self.assertEqual(records[optic.anchor][0],"headlight_"+optic.side[0])
        self.assertEqual(len(records),2)
        self.assertFalse(single_optics(lamps,None,records))
        self.assertFalse(single_optics(dict(lamps,extra={"role":"high"}),switches,records))
        lamps[key]["explicit"]=True
        self.assertFalse(single_optics(lamps,switches,records))
        lamps[key].pop("explicit")
        switches[key]["joint"]="headlight_l"
        self.assertFalse(single_optics(lamps,switches,records))

    def test_manual_mask_and_shared_headlight_priority_survive(self):
        host, data, records = scene()
        key = chip(data, records, 0, "headlight_r", "low")
        records["high"] = ("headlight_hi_r", [.25, .6, 1.], key, "Shared low beam")
        _, _, optics = preview(host, data, records)
        self.assertEqual([o.kind for o in optics], ["low", "high"])
        self.assertEqual(optics[1].source, "Shared low-beam optic")
        edit = dict(role="fog", mask="Solid", color=[.1, .6, .2], strength=2.)
        data["manual"][key] = ((0, 0), 0, [0, 1, 2], edit)
        lamp, = preview(host, data, records)[2]
        self.assertEqual((lamp.kind, lamp.color, lamp.strength), ("rearFog", (.1, .6, .2), 2.))
        edit["role"] = "ignore"
        self.assertFalse(preview(host, data, records)[2])

    def test_cache_uses_assembly_and_edited_keys_not_drag_coordinates(self):
        cfg = {"light_positions": {"0:0:0": [.2, .5, 1.]}}
        old = assembly_key(cfg)
        cfg["light_positions"]["0:0:0"][0] += .02
        self.assertEqual(old, assembly_key(cfg))
        for field in ("inactive_lamp_edits", "headlamp_aim", "material_edits", "articulation"):
            self.assertNotEqual(old, assembly_key(dict(cfg, **{field: {"key": True}})))

    def test_reusing_detection_does_not_mutate_the_panel_scan(self):
        from light_assignments import analyze_emitters
        lamp = dict(role="low", position=[.2, 1., -1.])
        automatic = ({"0:0:0": lamp}, {"0:0:0": [0, 1, 2]}, {0}, {}, {}, [0.], [])
        saved = deepcopy(automatic)
        def fit(doc, blob, cfg, lamps, regions, *, bounds=None):
            self.assertEqual(bounds,[])
            lamps["0:0:0"]["position"] = [.8, 1., -1.]
            regions["0:0:0"] = [5, 6, 7]
        with patch("light_assignments.resolve_auto", side_effect=AssertionError("second scan")), \
                patch("vehicle_lighting.fit_emitters", side_effect=fit), \
                patch("signal_pairs.recover", return_value=None):
            data = analyze_emitters(None, {}, b"", {}, [], automatic=automatic)
        data["white"].clear()
        self.assertEqual(automatic, saved)
        self.assertEqual(data["all_emitters"]["0:0:0"]["position"], [.8, 1., -1.])
