"""Only opted-in solid body panels may consume the live vehicle colour."""
from copy import deepcopy
from io import BytesIO
import os
from pathlib import Path
import unittest
import zlib

from PIL import Image

from body_colour import classify, paint_mask, primary
from late_vehicle_package import ENTRY, STORED
from material_pixels import bake
from native_finishes import finish_streams
from startup_paint import select, swatches


class Respray(unittest.TestCase):
    def setUp(self):
        row = dict(name="A", linear=[.25,.04,0.,1.], emission=[0.]*3, notes=[],
                   shader="412da645", role="metallic_paint")
        self.data = dict(automotive=[row,dict(row,name="B",notes=[])],
                         materials=[{},{}])
        self.cfg = dict(body_paint={"0":dict(name="A",channel="primary")})

    def test_solid_primary_changes_only_selected_finish(self):
        original = deepcopy(self.data)
        self.assertEqual(classify(self.data,{}),{})
        self.assertEqual(self.data,original)
        self.assertEqual(classify(self.data,self.cfg),{"primary":[137,56,0]})
        a,b = self.data["automotive"]
        self.assertEqual(a["shader"],"4aa38282")
        self.assertEqual(b,original["automotive"][1])
        self.assertEqual(self.data["materials"],original["materials"])
        self.assertEqual(primary([b,a]),[137,56,0])
        self.assertIsNone(primary([b]))

    def test_respect_glass_trim_mapped_colour_and_assignment(self):
        for update in (dict(role="glass"),dict(role="carbon"),dict(role="rubber"),
                       dict(role="metal"),dict(role="light"),dict(name="Changed"),
                       dict(emission=[0,.1,0]),dict(linear=[1.,1.,1.,.22])):
            data=deepcopy(self.data)
            data["automotive"][0].update(update)
            with self.assertRaises(ValueError):
                classify(data,self.cfg)
        for material in (dict(pbrMetallicRoughness={"baseColorTexture":{"index":0}}),
                         dict(_gtaSurface={"map":{"index":0}}),dict(alphaMode="MASK"),
                         dict(emissiveTexture={"index":0})):
            data=deepcopy(self.data)
            data["materials"][0]=material
            with self.assertRaises(ValueError):
                classify(data,self.cfg)
        self.cfg["body_paint"]["1"]=dict(name="B",channel="primary")
        self.data["automotive"][1]["linear"]=[0.,0.,1.,1.]
        with self.assertRaisesRegex(ValueError,"one colour"):
            classify(self.data,self.cfg)

    def test_paint_mask_is_not_lost_during_metal_rough_packing(self):
        stream=BytesIO()
        Image.new("RGBA",(4,3),(101,66,182,91)).save(stream,"PNG")
        packed=bake(stream.getvalue(),(.5,.5),linear_rg=True)
        with Image.open(BytesIO(paint_mask(packed))) as im:
            self.assertEqual(im.size,(4,3))
            self.assertEqual(im.getpixel((1,2)),(91,33,255,255))
        channels={k:(0,4,0x26) for k in (1,12,13)}
        self.assertEqual(finish_streams(channels,"primary",2)[1],b"\xff\xff\xff\0"*2)

    def test_paint_match_requires_single_known_primary(self):
        palette=({14,7},((7,(44,11,32)),(14,(16,32,190))))
        for seq in ([22,3],[7,7],[14,7],[]):
            original=seq[:]
            self.assertIsNone(select(seq,[16,32,190],palette))
            self.assertEqual(seq,original)
        seq=[3,7,9]
        self.assertEqual(select(seq,[19,36,185],palette),[16,32,190])
        self.assertEqual(seq,[3,14,9])
        for bad in ([2,3],[-1,0,0],[1,.5,1],[True,0,1],[256,1,1]):
            with self.assertRaises(ValueError):
                select(seq,bad,palette)

    def test_native_paint_sources_use_only_disjoint_primary_options(self):
        path=os.environ.get("FORGE_TEST_DATA_ARCHIVE")
        if not path:
            self.skipTest("requires authorized original packs.rpf")
        with Path(path).with_name("packs.rpf").open("rb") as file:
            file.seek(ENTRY)
            stock=zlib.decompress(file.read(STORED))
        try:
            keys,paints=swatches(stock)
            from startup_family import component_choices
            from late_vehicle_package import directory, hash32
            groups=component_choices(stock,directory(stock))
            self.assertTrue(keys.issubset(groups.pop(hash32("paint1_colour"))))
            self.assertFalse(any(keys & options for options in groups.values()))
            self.assertGreater(len(paints),20)
            self.assertTrue(all(k in keys for k,_ in paints))
            for rgb,channel in [([16,45,210],2),([165,55,10],0)]:
                value=select([paints[0][0]],rgb,(keys,paints))
                self.assertEqual(value.index(max(value)),channel)
        finally:
            swatches.cache_clear()
