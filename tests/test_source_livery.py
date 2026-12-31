"""Layer bindings are immutable. Paint, labels and alpha remain independent."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import base64
import struct
import unittest

from PIL import Image
from material_edits import apply
from material_sources import image_bytes
from source_livery import selected, variants


def image(pixels, n=2):
    out = BytesIO()
    tex = Image.new("RGBA", (n, len(pixels)//n))
    tex.putdata(pixels)
    tex.save(out, format="PNG")
    return {"uri":"data:image/png;base64,"+base64.b64encode(out.getvalue()).decode()}


def fixture():
    layers = [dict(name="design", index=i, texCoord=1, sourceOrdinal=i+1) for i in range(2)]
    return dict(images=[image([(255,255,255,255),(0,255,0,0),(255,255,255,128),(0,0,255,255)]),
                        image([(120,80,40,255)]*4)],
                textures=[dict(source=i) for i in range(2)],
                materials=[dict(name="coating", extras=dict(liveries=layers),
                                pbrMetallicRoughness=dict(baseColorFactor=[1,0,0,1], roughnessFactor=.28))],
                meshes=[],extras=dict(colorVariations=[dict(liveries=["false","true"])]))


def pixels(doc,data=b""):
    tex = doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]
    source = doc["textures"][tex["index"]]["source"]
    out = image_bytes(Path("source.glb"),doc,data,doc["images"][source])
    return Image.open(BytesIO(out[0])).convert("RGBA")


class PrintedSurface(unittest.TestCase):
    def test_linear_coverage_and_neutral_sponsor(self):
        src = fixture()
        frozen = deepcopy(src)
        for preview in (True,False):
            doc = apply(src,{"livery":1},preview=preview)
            mat = doc["materials"][0]
            pbr = mat["pbrMetallicRoughness"]
            self.assertEqual(pbr["baseColorTexture"]["texCoord"],1)
            self.assertEqual(pbr["roughnessFactor"],.28)
            self.assertEqual(pbr["baseColorFactor"],[1]*4)
            self.assertEqual(mat["_liveryPaint"],[1,0,0,1])
            pic = pixels(doc)
            self.assertEqual(pic.getpixel((0,0)),(255,255,255,255))
            self.assertEqual(pic.getpixel((1,0)),(255,0,0,255))
            self.assertEqual(pic.getpixel((0,1)),(255,188,188,255))
        self.assertEqual(src,frozen)

    def test_disable_switch_and_keep_plain_materials(self):
        src = fixture()
        self.assertEqual(len(variants(src)),2)
        self.assertEqual(pixels(apply(src,{})).getpixel((0,0)),(120,80,40,255))
        self.assertEqual(apply(src,{"livery":0}),src)
        src["extras"]["defaultLivery"]=1
        self.assertEqual(selected(src,{}),1)
        self.assertEqual(selected(src,{"livery":2}),2)
        for invalid in [True,-1,3,"0"]:
            with self.assertRaises(ValueError):
                apply(src,{"livery":invalid})
        del src["materials"][0]["extras"]["liveries"]
        self.assertIs(apply(src,{}),src)

    def test_validate_secondary_layers_and_preserve_distinct_samplers(self):
        src = fixture()
        other = deepcopy(src["materials"][0])
        src["materials"].append(other)
        layer = other["extras"]["liveries"][0]
        layer.update(index=1, texCoord=0)
        self.assertEqual(len(variants(src)), 2)
        layer.update(index=True)
        with self.assertRaisesRegex(ValueError, "texture"):
            apply(src, {})
        layer.update(index=1, sourceOrdinal=3)
        with self.assertRaisesRegex(ValueError, "order"):
            apply(src, {})

    def test_transient_claims_from_file_are_ignored(self):
        from gta5_surface import resolve_surfaces
        src = fixture()
        material = src["materials"][0]
        material.update(_liveryPaint=0, _liveryChoice=44, _liveryBase={"index":444})
        resolve_surfaces(src)
        self.assertFalse(any(k.startswith("_livery") for k in material))
        self.assertEqual(apply(src, {})["materials"][0]["_liveryChoice"], 2)
        material["pbrMetallicRoughness"]["baseColorFactor"] = ["0"]
        with self.assertRaisesRegex(ValueError, "factor"):
            apply(src, {})

    def test_manual_factor_preserves_graphic(self):
        src=fixture()
        cfg=dict(livery=1,material_edits={"0":{"baseColorFactor":[0,0,1,1]}})
        pic=pixels(apply(src,cfg))
        self.assertEqual(pic.getpixel((1,0)),(0,0,255,255))
        self.assertEqual(pic.getpixel((0,0)),(255,255,255,255))

    def test_mapped_base_through_another_uv(self):
        doc=fixture()
        doc["images"][0]=image([(0,0,0,0)]*4)
        doc["images"][1]=image([(255,0,0,255),(0,255,0,255)]*2)
        doc["materials"][0]["pbrMetallicRoughness"].update(baseColorTexture={"index":1},baseColorFactor=[1]*4)
        data = struct.pack("<16f6H",1,0,0,0,1,1,0,1, 0,0,1,0,0,1,1,1, 0,1,2,2,1,3)
        doc.update(accessors=[dict(componentType=5126,count=4,type="VEC2",bufferView=i) for i in (0,1)]+
                   [dict(componentType=5123,count=6,type="SCALAR",bufferView=2)],
                   bufferViews=[dict(buffer=0,byteOffset=32*i,byteLength=n) for i,n in enumerate([32,32,12])],
                   meshes=[dict(primitives=[dict(material=0,indices=2,attributes=dict(TEXCOORD_0=0,TEXCOORD_1=1))])])
        pic=pixels(apply(doc,dict(livery=1)),data)
        self.assertEqual(pic.getpixel((0,0)),(0,255,0,255))
        self.assertEqual(pic.getpixel((1,1)),(255,0,0,255))
        del doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_1"]
        with self.assertRaisesRegex(ValueError,"TEXCOORD_1"):
            pixels(apply(doc,dict(livery=1)),data)
