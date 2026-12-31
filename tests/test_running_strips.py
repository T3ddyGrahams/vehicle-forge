"""Neutral signature strips with no source circuit on a mixed colour atlas."""
import base64
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import numpy as np
from PIL import Image

from automotive import plan
from light_assignments import analyze_emitters, fingerprint
from native_materials import front_variants
from signal_lamps import requirements, surfaces


class RunningStripTests(unittest.TestCase):
    def setUp(self):
        image = Image.new("RGB",(64,64),(237,104,11))
        image.paste((186,185,190),(0,0,32,64))
        image.putpixel((8,8),(140,160,185))
        encoded = BytesIO()
        image.save(encoded, "PNG")
        self.cfg = dict(orientation=[0,0,0,1])
        self.doc = dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
                        scenes=[dict(nodes=[])],nodes=[],meshes=[],accessors=[],bufferViews=[],
                        images=[dict(uri="data:image/png;base64,"+base64.b64encode(encoded.getvalue()).decode())],
                        textures=[dict(source=0)],materials=[
                            dict(name="body"),
                            dict(name="lamp",emissiveFactor=[1.]*3),
                            dict(name="emitter",emissiveFactor=[.8]*3,emissiveTexture=dict(index=0))])
        self.blob = b""
        self.add("body",0,[[-1,0,-2],[1,1,2],[0,.5,0]])
        for side in (-1,1):
            self.add("headlamp",1,[[side*.6,.38,-1.8],[side*.8,.38,-1.8],[side*.7,.5,-1.81]],
                     channel=1 if side<0 else 2)
            self.add("shell",2,[[side*.55,.51,-1.83],[side*.85,.51,-1.83],[side*.85,.54,-1.83]],
                     uv=[[.02,.04],[.45,.04],[.02,.95]])

    def add(self,name,slot,points,uv=None,channel=None):
        def stream(values,kind):
            data = np.asarray(values,"<f4").tobytes()
            index = len(self.doc["accessors"])
            self.doc["bufferViews"].append(dict(buffer=0,byteOffset=len(self.blob),byteLength=len(data)))
            self.blob += data
            self.doc["accessors"].append(dict(count=len(values),type=kind,componentType=5126,bufferView=index))
            return index
        index = len(self.doc["nodes"])
        self.doc["scenes"][0]["nodes"].append(index)
        self.doc["nodes"].append(dict(mesh=index,name=name,translation=[4,0,3]))
        attrs=dict(POSITION=stream(points,"VEC3"))
        if uv is not None:
            attrs["TEXCOORD_0"]=stream(uv,"VEC2")
        prim=dict(material=slot,attributes=attrs)
        if channel is not None:
            prim["extras"]=dict(gta5LightChannel=channel)
        self.doc["meshes"].append(dict(primitives=[prim]))

    def scan(self):
        self.rows=plan(self.doc)
        return analyze_emitters(Path("fixture.glb"),self.doc,self.blob,self.cfg,self.rows)

    def test_inferred_pair_uses_dedicated_sockets_and_preserves_low_beams(self):
        for gta in (True,False):
            if not gta:
                self.doc["asset"]={}
            data=self.scan()
            wanted=requirements(self.doc,self.cfg,self.rows,data,{})
            self.assertEqual({i["name"] for i in wanted},
                             {"headlight_l","headlight_r","drlight_lf","drlight_rf"})
            appearance=dict(materials=list(self.doc["materials"]),automotive=list(self.rows))
            slots=front_variants(appearance,data["leds"],{},data["white"].copy())
            self.assertTrue(appearance["automotive"][slots[2,0][0]]["neutralEmission"])
            joints=[dict(index=i,name=name) for i,name in enumerate(("drlight_lf","drlight_rf"))]
            owners,report=surfaces(self.doc,self.cfg,appearance,data["all_emitters"],
                                   data["regions"],{},{},{},slots,joints)
            for i,joint in ((2,"drlight_lf"),(4,"drlight_rf")):
                entry=report[f"{i}:0:0"]
                self.assertIsNone(entry["channel"])
                self.assertIs(entry["neutralDaytime"],True)
                self.assertEqual((entry["role"],entry["mode"],entry["joint"]),("daytime","switch",joint))
                self.assertEqual(set(owners[i,0].values()),{joint})
                self.assertEqual(appearance["automotive"][entry["slot"]]["shader"],"29648098")
            self.assertEqual(self.doc["materials"][2]["emissiveFactor"],[.8]*3)

    def test_tinted_surface_and_distinct_colour_map_exclude_automatic_white_optics(self):
        for pbr in (dict(baseColorFactor=[1.,.5,.1,1.]),dict(baseColorTexture=dict(index=0,texCoord=1))):
            with self.subTest(pbr=pbr):
                self.doc["materials"][2]["pbrMetallicRoughness"]=pbr
                data=self.scan()
                self.assertFalse(any(v.get("neutralDaytime") for v in data["all_emitters"].values()))

    def secondary_source(self,bad=None):
        # Give each side a tagged primary DRL and one untagged ribbon
        # split into two UV islands immediately above its beam.
        for n in (2,4):
            self.doc["scenes"][0]["nodes"].remove(n)
        for side in (-1,1):
            self.add("source",1,[[side*.62,.18,-1.7],[side*.79,.19,-1.7],[side*.7,.3,-1.71]],
                     channel=14 if side<0 else 15)
        for side in (-1,1):
            points=[[side*.55,.51,-1.83],[side*.85,.51,-1.83],[side*.85,.54,-1.83]]
            uv=[[.24,.04],[.45,.04],[.24,.95]]
            alt=uv
            channel=None
            if side==1 and bad=="colour":
                alt=[[u+.5,v] for u,v in uv]
            if side==1 and bad=="tag":
                channel=5
            self.add("source",2,points+points[::-1],uv=uv+alt,channel=channel)
        if bad=="cover":
            self.doc["materials"][2]=dict(name="glass",alphaMode="BLEND",baseColorFactor=[1.,1.,1.,.4])
        return self.scan()

    def test_secondary_requires_neutral_emission_on_every_island(self):
        for bad in (None,"colour","tag","cover"):
            with self.subTest(bad=bad):
                self.setUp()
                data=self.secondary_source(bad)
                pair={k for k,l in data["all_emitters"].items() if l.get("secondaryRunning")}
                self.assertEqual(pair,set() if bad else {"7:0:0","8:0:0"})
                self.assertEqual(pair,{k for k,l in data["all_emitters"].items() if l.get("neutralDaytime")})
                self.assertEqual({k for k,l in data["lamps"].items() if l["role"]=="daytime"},
                                 {"5:0:0","6:0:0"})

    def test_secondary_surfaces_keep_primary_and_follow_independent_contacts(self):
        pair={"drlight_lf":"drlight_mf1","drlight_rf":"drlight_mf"}
        for bad in (None,"missing","protected","moving","manual","damage"):
            with self.subTest(bad=bad):
                self.setUp()
                data=self.secondary_source()
                rig=SimpleNamespace(joints={},selected={},fixed_glass={},panes={},static_vertices={})
                bones=[dict(name="chassis",parent=None,index=0)]
                for main,extra in pair.items():
                    for name in (main,extra):
                        bones.append(dict(name=name,index=len(bones),parent=0))
                        bones.append(dict(name=name+"_glass",index=len(bones),parent=len(bones)-1))
                damage=SimpleNamespace(regions=set(range(len(bones))))
                if bad=="damage": damage.regions.remove(8)
                if bad=="manual": self.cfg["import_mode"]="manual"
                if bad=="protected": self.cfg["light_positions"]={"joint:drlight_mf":[.3,.3,.3]}
                if bad=="moving":
                    rig.joints[10]="boot"
                    rig.selected[8,0]=10
                appearance=dict(materials=list(self.doc["materials"]),automotive=list(self.rows))
                slots=front_variants(appearance,data["leds"],{},data["white"].copy())
                with patch("light_circuits.secondary_daytime",return_value={} if bad=="missing" else pair):
                    owners,report=surfaces(self.doc,self.cfg,appearance,data["all_emitters"],
                                           data["regions"],{},{},{},slots,bones,rig,damage)
                for i,joint in ((5,"drlight_lf"),(6,"drlight_rf")):
                    self.assertEqual(set(owners[i,0].values()),{joint})
                    k=f"{i+2}:0:0"
                    if bad:
                        self.assertNotIn(k,report)
                    else:
                        self.assertEqual(report[k]["joint"],pair[joint])
                        self.assertEqual(owners[i+2,0],dict.fromkeys(range(6),pair[joint]))
                        self.assertEqual(appearance["automotive"][report[k]["slot"]]["shader"],"29648098")

    def test_missing_socket_retains_source_variant_and_exclusion_wins(self):
        data=self.scan()
        appearance=dict(materials=list(self.doc["materials"]),automotive=list(self.rows))
        slots=front_variants(appearance,data["leds"],{},data["white"].copy())
        _,report=surfaces(self.doc,self.cfg,appearance,data["all_emitters"],data["regions"],{},{},{},slots,[])
        self.assertNotIn("2:0:0",report)
        self.assertTrue(appearance["automotive"][slots[2,0][0]]["neutralEmission"])
        self.cfg.update(lighting=dict(version=1,source=fingerprint(self.doc,self.blob),
                                      changes={"2:0":dict(role="ignore")}))
        data=self.scan()
        self.assertNotIn("drlight_lf",{x["name"] for x in requirements(self.doc,self.cfg,self.rows,data,{})})

    def test_refuse_one_sided_coloured_or_competing_candidates(self):
        for case in ("amber","other channel","badge","offset","no beam","override","opaque face","multiple"):
            with self.subTest(case=case):
                self.setUp()
                if case=="amber":
                    acc=self.doc["meshes"][4]["primitives"][0]["attributes"]["TEXCOORD_0"]
                    uv=self.doc["bufferViews"][acc]
                    raw=bytearray(self.blob)
                    np.frombuffer(raw,"<f4",6,uv["byteOffset"])[::2]+=.5
                    self.blob=bytes(raw)
                elif case=="other channel":
                    self.doc["meshes"][4]["primitives"][0].update(extras=dict(gta5LightChannel=5))
                elif case=="badge":
                    self.doc["nodes"][2]["name"]="logo"
                elif case=="offset":
                    self.doc["nodes"][2]["translation"][0]+=.18
                elif case=="no beam":
                    self.doc["scenes"][0]["nodes"].remove(3)
                elif case=="override":
                    self.cfg.update(material_overrides={"emitter":"light"})
                elif case=="opaque face":
                    pos=self.doc["meshes"][4]["primitives"][0]["attributes"]["POSITION"]
                    raw=bytearray(self.blob)
                    offset=self.doc["bufferViews"][pos]["byteOffset"]
                    np.frombuffer(raw,"<f4",9,offset)[[1,4]]=.35
                    self.blob=bytes(raw)
                elif case=="multiple":
                    self.doc["nodes"].append(dict(self.doc["nodes"][4]))
                    self.doc["scenes"][0]["nodes"].append(5)
                self.assertFalse(any(l["role"]=="daytime" for l in self.scan()["lamps"].values()))
