"""An atlas can feed a red-only stop lamp and a multicoloured neighbour."""
from io import BytesIO
from types import SimpleNamespace
import hashlib
import unittest

import numpy as np
from PIL import Image

from light_assignments import mark_red_masks
from signal_lamps import signal_texture, surfaces


def png(image):
    data=BytesIO()
    image.save(data,"PNG")
    return data.getvalue()


class SignalMasks(unittest.TestCase):
    def setUp(self):
        # UV0 intentionally addresses blue. A transformed UV1 addresses
        # the red triangle only on the first disconnected group.
        self.image=Image.new("RGBA",(32,32),(200,0,0,127))
        self.image.paste((0,0,200,64),(16,0,32,32))
        self.image.putpixel((6,6),(117,0,0,23))
        self.uv=np.array([(0,0),(.25,0),(0,.25),(.5,0),(.75,0),(.5,.25)],dtype="<f4")
        transform=dict(texCoord=1,offset=[.125,.125])
        self.ref=dict(index=0,extensions=dict(KHR_texture_transform=transform))
        self.prim=dict(material=0,attributes=dict(POSITION=0,TEXCOORD_0=1,TEXCOORD_1=2),
                       extras=dict(gta5LightChannel=9))
        self.mat=dict(emissiveFactor=[1.,1.,1.],emissiveTexture=self.ref)
        self.doc=dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
                      textures=[dict(source=0)],images=[dict(bufferView=2,mimeType="image/png")],
                      materials=[self.mat],nodes=[dict(mesh=0)],meshes=[dict(primitives=[self.prim])],
                      accessors=[dict(count=6,type="VEC3")]+
                                [dict(count=6,type="VEC2",componentType=5126,bufferView=i)
                                 for i in range(2)])
        self.rows=[dict(name="shared",role="light",notes=[])]
        self.lamps={f"0:0:{i}":dict(material=0,role="brake",side="left",yaw=180.,
                                    manual=True,explicit=False) for i in (0,3)}
        self.regions={"0:0:0":[0,1,2],"0:0:3":[3,4,5]}

    def classify(self,**overrides):
        data=png(self.image)
        uv0=np.full_like(self.uv,.75).tobytes()
        uv1=self.uv.tobytes()
        self.doc["bufferViews"]=[dict(buffer=0,byteOffset=i*len(uv0),byteLength=len(v))
                                 for i,v in enumerate((uv0,uv1,data))]
        lamps={key:dict(lamp) for key,lamp in self.lamps.items()}
        mark_red_masks(None,self.doc,uv0+uv1+data,self.rows,lamps,self.regions,overrides)
        return lamps

    def test_isolated_variant_restores_red_level_only_where_proved(self):
        lamps=self.classify()
        self.assertEqual(lamps["0:0:0"]["redMaskSha256"],hashlib.sha256(png(self.image)).hexdigest())
        self.assertNotIn("redMaskSha256",lamps["0:0:3"])
        appearance=dict(automotive=list(self.rows),materials=[self.mat])
        bones=[dict(name="chassis",index=0,parent=None,pivot=[0.,0.,0.]),
               dict(name="brakelight_l",index=1,parent=0,pivot=[-.5,-2.,.5])]
        _,results=surfaces(self.doc,{},appearance,lamps,self.regions,{},{},{},{},bones,
                           SimpleNamespace(selected={},joints={}))
        self.assertNotEqual(results["0:0:0"]["slot"],results["0:0:3"]["slot"])
        def texture(key):
            slot=results[key]["slot"]
            data=signal_texture(appearance["materials"][slot],appearance["automotive"][slot],
                                lambda *_:png(self.image))
            return Image.open(BytesIO(data))
        with texture("0:0:0") as mask,texture("0:0:3") as existing:
            self.assertEqual(mask.getpixel((4,4)),(200,200,200,127))
            self.assertEqual(mask.getpixel((6,6)),(117,117,117,23))
            self.assertEqual(existing.getpixel((4,4)),(60,60,60,127))
            self.assertEqual(mask.getpixel((22,6)),existing.getpixel((22,6)))
        self.assertNotIn("redMaskSha256",self.rows[0])
        self.image.putpixel((22,6),(255,255,255,255))
        with texture("0:0:0") as changed:
            self.assertEqual(changed.getpixel((4,4)),(60,60,60,127))

    def test_interior_filter_margin_and_repeat_are_part_of_proof(self):
        for xy in [(7,7),(3,4)]:
            with self.subTest(xy=xy):
                self.image.putpixel(xy,(255,1,0,255))
                self.assertNotIn("redMaskSha256",self.classify()["0:0:0"])
                self.image.putpixel(xy,(255,0,0,255))
        self.uv[:3,0]-=.125
        self.assertNotIn("redMaskSha256",self.classify()["0:0:0"])

    def test_manual_authored_partial_mismatched_uv_black_and_coloured_sources_are_preserved(self):
        def check(**overrides):
            self.assertNotIn("redMaskSha256",self.classify(**overrides)["0:0:0"])
        check(shared={})
        for prop,val in [("explicit",True),("role","daytime"),("role","indicator")]:
            lamp=self.lamps["0:0:0"]
            old=lamp.get(prop)
            lamp[prop]=val
            check()
            lamp[prop]=old
        self.rows[0]["authoredEmission"]=True
        check()
        del self.rows[0]["authoredEmission"]
        self.regions["0:0:0"].pop()
        check()
        self.regions["0:0:0"].append(2)
        self.mat["pbrMetallicRoughness"]=dict(baseColorTexture=dict(index=0))
        check()
        del self.mat["pbrMetallicRoughness"]
        self.mat["emissiveFactor"]=[1.,.2,.1]
        check()
        self.mat["emissiveFactor"]=[1.,1.,1.]
        self.image.paste((0,0,0,255),(0,0,32,32))
        check()

    def test_separate_native_mask_with_transformed_uv_and_manual_exclusions(self):
        lamps=self.classify()
        measured=lamps["0:0:0"]["opticalMask"]
        self.assertTrue(measured.endswith(".brake.200"))
        self.assertIn("opticalMask",lamps["0:0:3"])
        self.assertNotIn("opticalMask",self.classify(shared={})["0:0:0"])
        self.lamps["0:0:0"]["explicit"]=True
        self.assertNotIn("opticalMask",self.classify()["0:0:0"])
        self.lamps["0:0:0"]["explicit"]=False
        self.rows[0]["authoredEmission"]=True
        self.assertNotIn("opticalMask",self.classify()["0:0:0"])
        self.rows[0].pop("authoredEmission")
        self.regions["0:0:0"].pop()
        self.assertNotIn("opticalMask",self.classify()["0:0:0"])

    def test_colour_is_only_supplied_once_and_ambient_image_is_retained(self):
        measured=self.classify()["0:0:0"]
        data=png(self.image)
        a=signal_texture(self.mat,measured,lambda *_:data)
        b=signal_texture(self.mat,measured,lambda *_:data,emission=True)
        with Image.open(BytesIO(a)) as lens,Image.open(BytesIO(b)) as emitter:
            self.assertEqual(lens.getpixel((4,4)),(200,200,200,127))
            r,g,b,alpha=emitter.getpixel((4,4))
            self.assertTrue(r==g==b and r>200)
            self.assertEqual(alpha,127)
        self.doc.pop("images")
        self.assertNotIn("opticalMask",self.classify()["0:0:0"])
