import base64
from io import BytesIO
from pathlib import Path
import struct
import unittest

import numpy as np
from PIL import Image

from instrument_emission import display_slots, instrument_image
from material_pixels import uv_coverage


def fixture():
    image = Image.new("RGB",(32,32),(5,5,5))
    image.paste((180,180,180),(0,0,16,32))
    image.paste((20,90,200),(26,0,32,32))
    buf=BytesIO()
    image.save(buf,"PNG")
    pic = "data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()
    uv = [(0.,0.),(1.,0.),(0.,1.),(1.,1.)]
    points = [(-.08,.45,-.4),(.08,.45,-.4),(-.08,.53,-.4),(.08,.53,-.4)]
    stream = b"".join(struct.pack("<3f",*p) for p in points)
    stream += b"".join(struct.pack("<2f",*p) for p in uv)+bytes([0,1,2,2,1,3])
    prim = dict(attributes=dict(POSITION=0,TEXCOORD_0=1),material=0,indices=2)
    doc = dict(nodes=[dict(mesh=0)],scenes=[dict(nodes=[0])],meshes=[dict(primitives=[prim])],
               images=[dict(uri=pic)], textures=[dict(source=0)],
               materials=[dict(emissiveFactor=[.8]*3,emissiveTexture=dict(index=0),
                               pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))],
               accessors=[dict(count=n,type=t,componentType=c,bufferView=i)
                          for i,(n,t,c) in enumerate(((4,"VEC3",5126),(4,"VEC2",5126),(6,"SCALAR",5121)))],
               bufferViews=[dict(byteOffset=pos,byteLength=n,buffer=0) for pos,n in ((0,48),(48,32),(80,6))],
               buffers=[dict(byteLength=len(stream))])
    wheels={a:dict(node=a,point=[x,0,z]) for a,x,z in
            (("lf",-.8,-1.3),("rf",.8,-1.3),("lr",-.8,1.3),("rr",.8,1.3))}
    for a in wheels:
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(name=a))
    cfg=dict(orientation=[0,0,0,1],wheels=wheels)
    rows=[dict(name="unnamed",role="light",shader="5a693bbe")]
    evidence=dict(white=set(),all_emitters={},edits={},leds={})
    return doc,stream,cfg,rows,evidence


class Instruments(unittest.TestCase):
    def selected(self):
        return display_slots(Path("scene.glb"), *self.inputs)

    def setUp(self):
        self.inputs=fixture()
        self.doc,_,self.cfg,self.rows,self.evidence = self.inputs

    def test_isolated_static_dual_use_art(self):
        self.assertEqual(self.selected(), {0})
        self.assertEqual(self.inputs,fixture())

    def test_coordinate_system_independence(self):
        self.doc["nodes"].append(dict(children=list(range(5)),translation=[11,2,6],scale=[10]*3))
        self.doc["scenes"][0]["nodes"]=[5]
        self.assertEqual(self.selected(), {0})

    def test_whole_slot_vetoes(self):
        for reason in ("ownership","manual","switch","mask","wheel","body","tint","sampler","side","override","authored"):
            with self.subTest(reason=reason):
                doc,_,cfg,rows,analysis = self.inputs=fixture()
                if reason=="ownership":
                    doc["nodes"].append(dict(mesh=0,translation=[0,0,1.5]))
                    doc["scenes"][0]["nodes"].append(5)
                if reason=="manual":
                    cfg["material_edits"]={"0":{"emissiveStrength":2}}
                if reason=="switch":
                    doc["meshes"][0]["primitives"][0]["extras"]=dict(gta5LightChannel=6)
                if reason=="mask":
                    analysis["edits"]["0:0:1"]=((0,0),0,[0,1,2],{})
                if reason=="wheel": doc["nodes"][1]["mesh"]=0
                if reason=="body": analysis["all_emitters"]["0:0:1"]=dict(material=0)
                if reason=="tint": doc["materials"][0]["emissiveFactor"]=[.1,.5,.5]
                if reason=="sampler":doc["materials"][0]["emissiveTexture"]["texCoord"]=1
                if reason=="side":doc["nodes"][0]["translation"]=[.85,0,0]
                if reason=="override":cfg["material_overrides"]={"unnamed":"light"}
                if reason=="authored":rows[0]["authoredEmission"]=True
                self.assertEqual(self.selected(),set())

    def test_uv_domain_and_artwork(self):
        uv = np.array([[0,0],[.45,0],[0,.95]])
        ix = np.array([0,1,2])
        img=Image.new("RGB",(128,64),"white")
        self.assertFalse(instrument_image(img,uv,ix))
        img.paste("black",(0,0,30,64))
        self.assertTrue(instrument_image(img,uv,ix))
        img.paste("orange",(30,0,64,64))
        self.assertFalse(instrument_image(img,uv,ix))
        self.assertIsNone(uv_coverage(img.size,uv*10,ix))
        self.assertIsNone(uv_coverage(img.size,uv*np.nan,ix))
        np.testing.assert_array_equal(uv_coverage(img.size,uv,ix),
                                      uv_coverage(img.size,uv+[4.,-1.],ix))
