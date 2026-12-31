import unittest
from pathlib import Path
from glb_geometry import read_geometry_source
from light_assignments import resolve, fingerprint, apply_edits, custom_image
from native_materials import solid_png
from automotive import plan
import base64


class LightingEdits(unittest.TestCase):
    def setUp(self):
        self.doc,self.blob=read_geometry_source(Path(__file__).resolve().parents[1]/"tests/fixtures/panel_vehicle/panel_vehicle.glb")
        self.edit=dict(role="daytime",mask="Solid",color=[1.,.5,.1],strength=3.)
        self.cfg=dict(lighting=dict(version=1,source=fingerprint(self.doc,self.blob),
                                    changes={"8:0":self.edit}))

    def test_isolated_variant(self):
        edits=resolve(self.doc,self.blob,self.cfg)
        rows=plan(self.doc)
        data=dict(materials=list(self.doc["materials"]),automotive=rows)
        original=len(rows)
        slots=apply_edits(data,edits,{},set(),{})
        self.assertEqual(list(slots),[(8,0)])
        self.assertEqual(set(slots[8,0].values()),{original})
        self.assertEqual(data["materials"][-1]["emissiveFactor"],self.edit["color"])
        self.assertEqual(data["materials"][-1]["extensions"]["KHR_materials_emissive_strength"]["emissiveStrength"],3.)
        self.assertEqual(self.cfg["lighting"]["source"],fingerprint(self.doc,self.blob))

    def test_exclude(self):
        self.edit.update(role="ignore")
        edits=resolve(self.doc,self.blob,self.cfg)
        slots={(8,0):{0:7},(17,0):{0:7}}
        apply_edits(dict(materials=[],automotive=[]),edits,slots,set(),{})
        self.assertEqual(slots,{(8,0):{},(17,0):{0:7}})

    def test_stale(self):
        with self.assertRaises(ValueError):resolve(self.doc,bytes(self.blob)+b"x",self.cfg)
        self.cfg["lighting"]["changes"]={"8:0:999999":self.edit}
        with self.assertRaises(ValueError):resolve(self.doc,self.blob,self.cfg)

    def test_mask(self):
        data=solid_png([32,32,32,255])
        self.assertEqual(custom_image(base64.b64encode(data).decode()),data)
        with self.assertRaises(ValueError):custom_image("../mask.png")

    def test_invalid(self):
        for strength in (float("nan"), -1, 101):
            self.edit["strength"]=strength
            with self.assertRaises(ValueError):resolve(self.doc,self.blob,self.cfg)


class SourceRearLights(unittest.TestCase):
    """Rear trim can share its label, atlas and silhouette with an actual lamp."""
    def scan(self,*,converted=True,signal=True,texture=False,shader="vehicle_mesh",
             side=-1,channel=3,manual=False,level=None):
        import numpy as np
        from light_assignments import analyze_emitters
        from unittest.mock import patch
        mats=[{"name":"panel"},
              {"name":"insert","pbrMetallicRoughness":{"baseColorFactor":[.25,0.,0.,1.]}},
              {"name":"chip","emissiveFactor":[1.,.04,.01]}]
        doc=dict(asset={"version":"2.0"},materials=mats,nodes=[],meshes=[],accessors=[],
                 bufferViews=[],scenes=[dict(nodes=[])])
        if converted:
            doc["asset"]["generator"]="Vehicle Forge"
            doc["extras"]={"sourceModel":"input","sourceLightingVersion":1}
            mats[1]["extras"]=dict(sourceShader=shader,samplerBindings={
                "diffusesampler":dict(status="bound" if texture else "missing")})
            if level is not None:
                mats[1]["extras"]["vectors"]={"emissiveMultiplier":{"x":str(level)}}
            mats[2]["extras"]=dict(sourceShader="vehicle_lightsemissive")
        if texture:
            mats[1]["pbrMetallicRoughness"]={"baseColorTexture":{"index":0}}
            doc.update(textures=[{"source":0}],images=[{"uri":"atlas.png"}])
        raw=bytearray()
        def add(points):
            array=np.asarray(points,dtype="<f4")
            i=len(doc["accessors"])
            doc["accessors"].append(dict(type="VEC"+str(array.shape[1]),count=len(array),
                                         componentType=5126,bufferView=i))
            doc["bufferViews"].append(dict(buffer=0,byteOffset=len(raw),byteLength=array.nbytes))
            raw.extend(array.tobytes())
            return i
        for i in range(3 if signal else 2):
            x=side if i==2 else -1
            pts=([[-1,-.5,-2],[1,1.,2],[-1,.5,-2]] if i==0 else
                 [[.7*x,.31,1.99],[.44*x,.31,1.99],[.7*x,.35,1.99]])
            a={"POSITION":add(pts)}
            if converted and i:
                a["_GTA5_COLOUR0"]=add([[255,255,255,channel if i==2 else (0 if 'emissive' in shader else 255)]]*3)
            if i==1 and texture:
                a["TEXCOORD_0"]=add([[.2,.1]]*3)
                a["TEXCOORD_1"]=add([[.8,.1]]*3)
            p=dict(material=i,attributes=a)
            if i==2 and converted:
                p["extras"]={"gta5LightChannel":channel}
            doc["nodes"].append(dict(mesh=i,name=["frame","light assembly","source lamp"][i]))
            doc["meshes"].append(dict(name="group",primitives=[p]))
            doc["scenes"][0]["nodes"].append(i)
        doc["buffers"]=[dict(byteLength=len(raw))]
        cfg=dict(orientation=[0,0,0,1])
        if manual:
            cfg["lighting"]=dict(version=1,source=fingerprint(doc,raw),
                                 changes={"1:0":dict(role="tail",color=[.9,.05,.01],strength=3.,mask="Solid")})
        with patch("light_assignments.mapped_texture",return_value=solid_png([255,0,0,255])):
            return analyze_emitters(None,doc,memoryview(raw),cfg,plan(doc),source_doc=doc)

    def test_static_source_artwork_keeps_its_map_without_claiming_an_active_tail_socket(self):
        for level,want in ((None,1.),(0.,0.),(.64,.64)):
            with self.subTest(level=level):
                result=self.scan(texture=True,shader="vehicle_dash_emissive_opaque",level=level)
                item=result["edits"]["1:0:0"][3]
                self.assertEqual(item["mask"],"Base color texture")
                self.assertEqual(item["color"],[1.,1.,1.])
                self.assertEqual(item["strength"],want)
                self.assertTrue(item["static"])
                self.assertFalse(any(l["material"]==1 for l in result["all_emitters"].values()))
                self.assertEqual(result["lamps"]["2:0:0"]["sourceChannel"],3)
        data=self.scan(texture=True,shader="vehicle_dash_emissive",manual=True)
        self.assertEqual(data["edits"]["1:0:0"][3]["mask"],"Solid")
        self.assertEqual(data["edits"]["1:0:0"][3]["strength"],3.)

    def test_base_artwork_variant_uses_the_colour_uv_including_transform(self):
        from copy import deepcopy
        from complex_drawable import compatible_samplers
        from light_assignments import masked_sources
        result=self.scan(texture=True,shader="vehicle_dash_emissive_opaque")
        key="1:0:0"
        edits={key:result["edits"][key]}
        tex=dict(index=4,texCoord=1,extensions={"KHR_texture_transform":{"offset":[.5,.1]}})
        mat=dict(name="decal",pbrMetallicRoughness={"baseColorTexture":tex})
        rows=plan({"materials":[{"name":"base"},mat]})
        base=compatible_samplers(mat,rows[1])[0]
        before=deepcopy(base)
        appearance=dict(automotive=rows,materials=[{},base])
        self.assertNotIn(1,masked_sources(edits))
        slots=apply_edits(appearance,edits,{},set(),{})
        slot=next(iter(slots[1,0].values()))
        self.assertEqual(appearance["materials"][slot]["emissiveTexture"],tex)
        self.assertEqual(appearance["materials"][1],before)
        self.assertNotIn("emissiveTexture",base)
        with self.assertRaisesRegex(ValueError,"base color"):
            apply_edits(dict(automotive=rows[:2],materials=[{},{}]),edits,{},set(),{})

    def test_existing_source_signal_does_not_turn_passive_trim_into_a_second_emitter(self):
        for tex,shader in ((False,"vehicle_mesh"),(True,"vehicle_mesh"),(True,"vehicle_detail2")):
            with self.subTest(texture=tex,shader=shader):
                result=self.scan(texture=tex,shader=shader)
                self.assertNotIn("1:0:0",result["edits"])
                self.assertFalse(any(row[1]==1 for row in result["rear"].values()))
                self.assertEqual(result["lamps"]["2:0:0"]["sourceChannel"],3)
                self.assertIn("2:0:0",result["edits"])

    def test_preserve_manual_emission_and_uncertain_diffuse_recovery(self):
        for args in (dict(converted=False),dict(signal=False),dict(channel=1),dict(side=1,channel=4)):
            with self.subTest(args=args):
                self.assertIn("1:0:0",self.scan(**args)["edits"])
        result=self.scan(manual=True)
        edit,=[item for _,idx,_,item in result["edits"].values() if idx==1]
        self.assertEqual((edit["role"],edit["color"],edit["strength"]),("tail",[.9,.05,.01],3.))


class RearRegions(unittest.TestCase):
    def test_isolate_red_and_high_center_from_other_lamps(self):
        from light_assignments import rear_assignments
        colors=([1,0,0],[1,.5,0],[1,1,1],[1,.01,0])
        doc=dict(materials=[dict(emissiveFactor=c) for c in colors])
        rows=[dict(name=str(i),role="light") for i in range(4)]
        parts={str(i)+":0:0":(i,[],[0,1,2],x,y,.94,.18,.03,False)
               for i,(x,y) in enumerate(((.2,.54),(.24,.54),(.3,.54),(.5,.8)))}
        hits=rear_assignments(None,doc,None,rows,parts,{})
        self.assertEqual({k:v[3]["role"] for k,v in hits.items()},
                         {"0:0:0":"tail","3:0:0":"brake"})
        self.assertFalse(rear_assignments(None,doc,None,rows,parts,{"0":"light","3":"light"}))

    def test_rear_islands_do_not_alias_cluster_or_front(self):
        from light_assignments import resolve_auto
        import json
        path=Path(__file__).resolve().parents[1]/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle"
        cfg=json.loads(path.read_bytes())["config"]
        source=path.with_suffix(".glb")
        doc,blob=read_geometry_source(source)
        rear={}
        resolve_auto(source,doc,blob,cfg,plan(doc),rear)
        self.assertTrue(rear)
        seen=set()
        for pair,idx,ids,item in rear.values():
            self.assertEqual(item["role"],"tail")
            vertices={(pair,v) for v in ids}
            self.assertTrue(seen.isdisjoint(vertices))
            seen.update(vertices)

    def test_rear_atlas_selects_vertical_chips_not_long_housing(self):
        from unittest.mock import patch
        from io import BytesIO
        from PIL import Image
        from light_assignments import rear_assignments
        image=Image.new("RGB",(3,1))
        image.putdata([(190,190,190),(85,85,85),(255,155,0)])
        data=BytesIO()
        image.save(data,"PNG")
        doc=dict(nodes=[dict(mesh=0)],meshes=[dict(primitives=[{}])],materials=[
            dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0))),
            dict(pbrMetallicRoughness=dict(baseColorFactor=[1,0,0,.4]))])
        rows=[dict(name="",role="chrome"),dict(name="lens",role="glass")]
        parts={"0:0:99":(1,[],[99],.25,.56,.98,.12,.1,False)}
        uv=[]
        for i,x in enumerate((.2,.8,.2,.8,.2,.8)):
            start=3*i
            uv.extend([((i//2+.5)/3,.5)]*3)
            parts[f"0:0:{start}"]=(0,[],list(range(start,start+3)),x,.56,.97,
                                    .003 if i<2 else .13,.022,True)
        with patch("light_assignments.mapped_texture",return_value=data.getvalue()), \
             patch("glb_geometry.primitive_streams",return_value=(None,None,None,{"TEXCOORD_0":uv})):
            hits=rear_assignments(None,doc,None,rows,parts,{})
        self.assertEqual(set(hits),{"0:0:0","0:0:3"})
        self.assertEqual(hits["0:0:0"][3]["mask"],"Solid")

    def test_static_tail_binding_preserves_anchors_and_manual_overrides(self):
        from light_assignments import surface_bindings
        anchors={(1,0):{0:"taillight_l",1:"taillight_r",2:"brakelight_l",3:"taillight_l_glass"}}
        edits={str(i):((1,0),0,[i],{"role":"tail"}) for i in range(4)}
        result=surface_bindings(anchors,edits,{"1":edits["1"]})
        self.assertEqual(result[(1,0)],{1:"taillight_r",2:"brakelight_l",3:"taillight_l_glass"})
        self.assertEqual(anchors[1,0][0],"taillight_l")
