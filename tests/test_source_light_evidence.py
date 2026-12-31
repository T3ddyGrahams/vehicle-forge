"""Imported light evidence must survive detection and per-island overrides."""
import unittest

import numpy as np

from automotive import plan
from gta5_convert import lamp_channels
from light_assignments import analyze_emitters, apply_edits, fingerprint
from native_materials import solid_png
from scene_output import SceneOutput
from signal_lamps import surfaces
from vehicle_lighting import bindings


def source(*, alpha=None, factor=(1.,0.,0.), mask=False, strength=None, red_base=False, name="surface", centre=False):
    g=SceneOutput()
    d=g.doc
    d["nodes"]=[dict(mesh=0)]
    d["scenes"][0]["nodes"]=[0]
    points=[(-.85,1.,1.92),(-.58,1.,1.92),(-.75,1.08,1.92)]
    if centre:
        points=[(x,y,0.) for x,y,z in points]
    if alpha and len(alpha)==6:
        points.extend([(x+.35,y,z) for x,y,z in points[:3]])
    attrs=dict(POSITION=g.accessor(points,"VEC3"))
    prim=dict(attributes=attrs,material=0)
    pbr=dict(baseColorFactor=[1.,0.,0.,1.] if red_base else [1.]*4,metallicFactor=0,roughnessFactor=1)
    mat=dict(name=name,pbrMetallicRoughness=pbr)
    if factor is not None:
        mat["emissiveFactor"]=list(factor)
    if strength is not None:
        mat["extensions"]=dict(KHR_materials_emissive_strength=dict(emissiveStrength=strength))
    if mask:
        attrs["TEXCOORD_0"]=g.accessor([(0,0),(1,0),(0,1)],"VEC2")
        view=g.view(solid_png([255,0,0,255]))
        d["images"]=[dict(bufferView=view,mimeType="image/png")]
        d["textures"]=[dict(source=0)]
        mat["emissiveTexture"]=dict(index=0)
    if alpha:
        d["extras"]=dict(sourceModel="fixture",sourceLightingVersion=1)
        mat["extras"]=dict(sourceShader="vehicle_lightsemissive")
        colors=np.asarray([(255.,255.,255.,a) for a in alpha])
        attrs["_GTA5_COLOUR0"]=g.accessor(colors,"VEC4")
        channels=lamp_channels({"Colour0":colors},np.arange(len(alpha)).reshape(-1,3))
        if channels[0]:
            prim["extras"]=dict(gta5LightChannel=int(channels[0]))
    else:
        d["asset"]["generator"]="independent glTF"
    bounds=g.accessor([(-1.,0.,-2.),(1.,0.,2.),(0.,2.,0.)],"VEC3")
    d["materials"]=[mat,dict(name="shell")]
    d["meshes"]=[dict(primitives=[prim,dict(attributes=dict(POSITION=bounds),material=1)])]
    return d,g.blob


def resolve(asset, edit=None):
    doc,blob=asset
    cfg=dict(orientation=[0,0,0,1],wheels={})
    if edit:
        cfg["lighting"]=dict(version=1,source=fingerprint(doc,blob),changes={"0:0:0":edit})
    rows=plan(doc)
    data=analyze_emitters(None,doc,blob,cfg,rows)
    bones=[dict(name=n,index=i,parent=0 if i else None,pivot=[0.,0.,0.])
           for i,n in enumerate(("chassis","taillight_l","brakelight_l"))]
    anchors=bindings(data["lamps"],rows,bones,data["regions"])
    appearance=dict(automotive=rows,materials=list(doc["materials"]))
    slots=apply_edits(appearance,data["edits"],{},set(),{})
    _,switches=surfaces(doc,cfg,appearance,data["all_emitters"],data["regions"],anchors,
                        data["rear"],data["manual"],slots,bones)
    return data,anchors.get((0,0),{}),switches,slots.get((0,0),{}),appearance


class SourceLightEvidence(unittest.TestCase):
    def assert_no_inference(self,asset):
        before=fingerprint(*asset)
        data,anchors,switches,slots,_=resolve(asset)
        self.assertEqual(fingerprint(*asset),before)
        self.assertFalse(data["rear"])
        self.assertFalse(data["edits"])
        self.assertFalse(anchors)
        self.assertFalse(switches)
        self.assertFalse(slots)

    def test_electrical_function_survives_unrelated_labels(self):
        for label in ("analogous", "untrimmed", "homologous", "housing_trim", "panel_logo"):
            for key in ("nodes", "meshes", "materials"):
                with self.subTest(label=label, key=key):
                    doc, blob = source(alpha=[9]*3)
                    doc[key][0]["name"] = label
                    data, anchors, switches, _, _ = resolve((doc, blob))
                    self.assertEqual(set(anchors.values()), {"brakelight_l"})
                    self.assertEqual(switches["0:0:0"]["joint"], "brakelight_l")
                    self.assertEqual(data["all_emitters"]["0:0:0"]["sourceChannel"], 9)
                    _, anchors, switches, slots, _ = resolve((doc, blob), dict(role="ignore"))
                    self.assertFalse(anchors or switches or slots)

    def test_decorative_channel_exception_requires_checked_emissive_island(self):
        for field in ("foreign", "mixed", "untagged", "different_shader", "dark", "strength"):
            with self.subTest(field=field):
                doc, blob = source(alpha=([9, 0, 9] if field=="mixed" else [9]*3), name="door_trim")
                mat = doc["materials"][0]
                prim = doc["meshes"][0]["primitives"][0]
                if field=="foreign":
                    doc.pop("extras")
                if field=="untagged":
                    prim["attributes"].pop("_GTA5_COLOUR0")
                if field=="different_shader":
                    mat["extras"]["sourceShader"]="vehicle_dash_emissive"
                if field=="dark":
                    mat["emissiveFactor"]=[0.,0.,0.]
                if field=="strength":
                    mat["extensions"]=dict(KHR_materials_emissive_strength=dict(emissiveStrength=0))
                self.assert_no_inference((doc, blob))

    def test_a_checked_channel_does_not_authorize_its_unassigned_neighbour(self):
        doc, blob = source(alpha=[9]*3+[0]*3, name="trim")
        doc["meshes"][0]["primitives"][0].pop("extras")
        data, anchors, switches, _, _ = resolve((doc, blob))
        self.assertEqual(set(switches), {"0:0:0"})
        self.assertEqual(set(anchors), {0, 1, 2})
        self.assertEqual(set(data["all_emitters"]), {"0:0:0"})

    def test_verified_signal_binds_even_when_its_label_describes_the_housing(self):
        for label in ("light_lens", "cover_1", "housing_trim", "uncovered", "plastic"):
            with self.subTest(label=label):
                doc, blob = source(alpha=[9]*3, name=label, factor=(1.,.55,.18))
                data, anchors, switches, _, _ = resolve((doc,blob))
                self.assertEqual(set(anchors.values()), {"brakelight_l"})
                self.assertEqual(switches["0:0:0"]["joint"], "brakelight_l")
                self.assertEqual(data["all_emitters"]["0:0:0"]["yaw"], 180.)
        doc, blob = source(alpha=[9]*3, name="glass", factor=(1.,.55,.18))
        doc["materials"][0]["alphaMode"]="BLEND"
        _, anchors, switches, _, _ = resolve((doc,blob))
        self.assertFalse(anchors or switches)

    def test_rear_automatic_and_manual_surfaces_keep_rear_orientation(self):
        for channel, function in ((9, "brake"), (3, "tail")):
            asset = source(alpha=[channel]*3)
            for edit in (None, dict(role=function, color=[.25,.04,0.],strength=3.,mask="Solid")):
                with self.subTest(channel=channel, custom=bool(edit)):
                    data, *_ = resolve(asset,edit)
                    self.assertEqual(data["all_emitters"]["0:0:0"]["yaw"],180.)

    def test_import_channel_cannot_change_triangle_owner(self):
        for value in (0., 1., 5., 255., 5.75, -1., 256., float("inf"), float("nan")):
            with self.subTest(value=value):
                colour = np.array([[0, 0, 0, value]] * 3, np.float32)
                result = lamp_channels({"Colour0":colour}, np.array([[0,1,2]]))
                expected = int(value) if 0 <= value <= 255 and value.is_integer() else 0
                self.assertEqual(int(result[0]), expected)

    def test_reexported_channel_reaches_original_switch_without_tags(self):
        for value, role, joint in ((9, "brake", "brakelight_l"), (3, "tail", "taillight_l")):
            for tag in ({}, {"gta5LightChannel":True}, 7, "unknown"):
                with self.subTest(channel=value, tag=tag):
                    doc, blob = source(alpha=[value]*3)
                    doc["asset"].pop("generator", None)
                    doc["meshes"][0]["primitives"][0]["extras"] = tag
                    data, anchors, switches, _, _ = resolve((doc,blob))
                    key = "0:0:0"
                    self.assertEqual(data["all_emitters"][key]["sourceChannel"], value)
                    self.assertEqual(set(anchors.values()), {joint})
                    self.assertEqual(switches[key]["mode"], "switch")
                    self.assertEqual(switches[key]["role"], role)

    def test_tag_cannot_override_stream_or_create_lamp_from_boolean(self):
        from vehicle_lighting import gta5_lamp_role
        for tag in (True, 1.0, "1", [1]):
            self.assertFalse(gta5_lamp_role(tag, True))
        for value in (0., 3., 9.5, 256.):
            doc,blob = source(alpha=[value]*3)
            doc["meshes"][0]["primitives"][0]["extras"] = {"gta5LightChannel":9}
            self.assert_no_inference((doc,blob))

    def test_shared_shader_keeps_separate_island_functions(self):
        doc, blob = source(alpha=[3]*3+[9]*3)
        doc["asset"]["generator"] = "scene editor"
        doc["meshes"][0]["primitives"][0].pop("extras")
        data, anchors, switches, _, _ = resolve((doc,blob))
        self.assertEqual({k:v["role"] for k,v in switches.items()},
                         {"0:0:0":"tail", "0:0:3":"brake"})
        self.assertEqual({k:v["sourceChannel"] for k,v in data["all_emitters"].items()},
                         {"0:0:0":3, "0:0:3":9})
        self.assertEqual(set(anchors.values()), {"taillight_l","brakelight_l"})

    def test_other_scene_with_similar_metadata_does_not_claim_signal(self):
        from source_lamps import gta5_lighting
        for changed in ("version", "model", "shader", "colour", "foreign"):
            with self.subTest(changed=changed):
                d, _ = source(alpha=[9]*3)
                d["asset"]["generator"]="independent glTF"
                p=d["meshes"][0]["primitives"][0]
                if changed=="version": d["extras"]["sourceLightingVersion"]=True
                if changed=="model": d["extras"].pop("sourceModel")
                if changed=="shader": d["materials"][0]["extras"]["sourceShader"]="unknown"
                if changed=="colour": p["attributes"].pop("_GTA5_COLOUR0")
                if changed=="foreign": d["extras"]=["sourceModel"]
                self.assertFalse(gta5_lighting(d))
                self.assertFalse(gta5_lighting(d,p))

    def test_qualified_roles_and_ancestor_survive_neutral_lod_groups(self):
        for parent, local, expected in (("DRL", "Lens", "daytime"),
                                        ("indicator", "Lens", "indicator"),
                                        ("fog_light", "Lens", "fog"),
                                        ("headlight", "Lens", "low"),
                                        ("headlight","indicator", "indicator"),
                                        ("", "Headlight_HI_L", "high"),
                                        ("", "Headlight_HighBeam_L", "high"),
                                        ("", "Headlight indicator", "review"),
                                        ("", "high beam low beam", "review")):
            with self.subTest(parent=parent, local=local):
                d,b = source(factor=(1.,1.,1.), name=local)
                d["nodes"] += [dict(name="LOD_1", children=[0]), dict(name=parent,children=[1])]
                d["scenes"][0]["nodes"] = [2]
                d["meshes"][0]["primitives"][0]["extras"] = "opaque"
                cfg = dict(orientation=[0,1,0,0],wheels={})
                data = analyze_emitters(None,d,b,cfg,plan(d))
                self.assertEqual(data["lamps"]["0:0:0"]["role"],expected)
                if expected=="review":
                    self.assertFalse(data["white"] or data["leds"])

    def test_side_centre_moves_with_remaining_triangles(self):
        g=SceneOutput()
        d=g.doc
        d["nodes"]=[dict(mesh=0)]
        d["scenes"][0]["nodes"]=[0]
        d["materials"]=[dict(name="indicator",emissiveFactor=[1.,.4,0.]),dict(name="shell")]
        points = [(-.95,y,z+dz) for z in (.20,.52) for y,dz in ((.9,0.),(1.,0.),(.9,.08))]
        bounds = [(-1.,0.,-2.),(1.,0.,2.),(0.,2.,0.)]
        d["meshes"]=[dict(primitives=[dict(attributes=dict(POSITION=g.accessor(rows,"VEC3")),
                                          material=i) for i,rows in enumerate((points,bounds))])]
        for first,keep in ((0,3),(3,0)):
            cfg = dict(orientation=[0,0,0,1],wheels={},
                       lighting=dict(version=1,source=fingerprint(d,g.blob),
                                     changes={f"0:0:{first}":dict(role="ignore")}))
            data = analyze_emitters(None,d,g.blob,cfg,plan(d))
            lamp, = data["lamps"].values()
            self.assertEqual(lamp["role"], "side")
            self.assertAlmostEqual(lamp["position"][2],points[keep][2]+.08/3,places=6)

    def test_conflicting_triangle_is_not_a_tail_light(self):
        for alpha in ([9,10,3],[9,9,10],[0,9,0]):
            with self.subTest(alpha=alpha):
                self.assert_no_inference(source(alpha=alpha,name="taillight"))

    def test_conflict_does_not_consume_a_separate_unassigned_island(self):
        data,anchors,_,slots,_=resolve(source(alpha=[9,10,3,0,0,0]))
        self.assertEqual(set(data["rear"]),{"0:0:3"})
        self.assertEqual(anchors,dict.fromkeys((3,4,5),"taillight_l"))
        self.assertEqual(set(slots),{3,4,5})

    def test_centre_geometry_does_not_create_new_unassigned_lamps(self):
        data,anchors,switches,slots,_=resolve(source(alpha=[1,2,3],factor=(1.,1.,1.),centre=True))
        self.assertFalse(data["all_emitters"] or anchors or switches or slots)

    def test_dark_emission_map_cannot_relight_a_surface(self):
        for factor in ([0.,0.,0.],None):
            with self.subTest(factor=factor):
                self.assert_no_inference(source(factor=factor,mask=True,name="taillight"))

    def test_tag_cannot_restore_an_explicitly_disabled_material(self):
        for generator in ("Vehicle Forge","independent glTF"):
            for options in (dict(factor=[0.]*3,mask=True),dict(factor=None,mask=True),
                            dict(factor=[0.]*3),dict(strength=0.)):
                with self.subTest(generator=generator,values=options):
                    d,b=source(alpha=[9]*3,name="taillight",**options)
                    d["asset"]["generator"]=generator
                    self.assert_no_inference((d,b))
        d,b=source(red_base=True,factor=[0.]*3,name="taillight")
        d["materials"][0]["_authoredEmission"]=True
        self.assert_no_inference((d,b))

    def test_zero_strength_cannot_claim_a_projector(self):
        self.assert_no_inference(source(strength=0.,name="taillight"))

    def test_original_circuit_and_automatic_fallbacks_still_work(self):
        for channel,role in ((9,"brake"),(3,"tail")):
            data,anchors,switches,_,_=resolve(source(alpha=[channel]*3))
            self.assertEqual(switches["0:0:0"]["role"],role)
            self.assertEqual(switches["0:0:0"]["mode"],"switch")
        for options in (dict(alpha=[0]*3),dict(factor=None,red_base=True),
                        dict(mask=True,factor=(1.,1.,1.)),dict(mask=True,strength=.125)):
            with self.subTest(options=options):
                data,anchors,_,_,_=resolve(source(**options))
                self.assertEqual(data["rear"]["0:0:0"][3]["role"],"tail")
                self.assertEqual(set(anchors.values()),{"taillight_l"})

    def test_explicit_map_edit_can_activate_a_dark_source(self):
        asset=source(factor=[0.,0.,0.],mask=True)
        edit=dict(role="tail",color=[.25,.04,0.],strength=3.,mask="Source emission")
        _,anchors,_,slots,out=resolve(asset,edit)
        self.assertEqual(set(anchors.values()),{"taillight_l"})
        self.assertEqual(out["materials"][slots[0]]["emissiveTexture"],{"index":0})

    def test_source_bound_user_choices_win(self):
        for asset in (source(alpha=[9,10,3]),source(factor=[0.,0.,0.],mask=True),source(strength=0)):
            base=fingerprint(*asset)
            _,anchors,switches,slots,_=resolve(asset,dict(role="ignore"))
            self.assertFalse(anchors or switches or slots)
            change=dict(role="brake",color=[.25,.04,0.],strength=3.,mask="Solid")
            _,anchors,switches,slots,out=resolve(asset,change)
            self.assertEqual(set(anchors.values()),{"brakelight_l"})
            self.assertFalse(switches)
            self.assertEqual(out["materials"][slots[0]]["emissiveFactor"],change["color"])
            _,_,switches,_,_=resolve(asset,dict(change,mask="Native switch"))
            self.assertEqual(switches["0:0:0"]["joint"],"brakelight_l")
            self.assertEqual(switches["0:0:0"]["mode"],"switch")
            self.assertEqual(fingerprint(*asset),base)
