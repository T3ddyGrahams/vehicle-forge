import unittest

from native_materials import neutral_map, solid_png, white_led_slots


class WhiteLedTests(unittest.TestCase):
    def slots(self, label, emission=(1,1,1), overrides=None):
        rows = [dict(name="Light", role="light", emission=emission)]
        lamps = {"0:0:0":dict(material=0, label=label)}
        return white_led_slots({"nodes":[]}, rows, lamps, overrides or {})

    def test_static_emission_keeps_single_colour_and_hdr_intensity(self):
        import struct
        from types import SimpleNamespace
        from native_materials import parameter_hash, write_emission_constants

        for previous in ((1.,1.,1.), (.1,.9,.2), (.4,.2,.1)):
            data = bytearray(b"_"*80)
            struct.pack_into("<3f", data, 32, *previous)
            fragment = SimpleNamespace(v=data, ptr=lambda address: {8: 16, 16: 32}[address])
            params = [dict(buffer=b, offset=o, hash=f"{parameter_hash(k):08x}", count=n)
                      for b,o,k,n in [(5,0,"emissiveColorMultiplier",3),
                                      (1,4,"emissiveMultiplier",1),
                                      (5,16,"emissiveGammaExponent",3)]]
            write_emission_constants(fragment, 8, params, 4.5)
            self.assertEqual(struct.unpack_from("<3f", data, 32), (1.,1.,1.))
            self.assertEqual(struct.unpack_from("<3f", data, 48), (1.,1.,1.))
            self.assertEqual(struct.unpack_from("<f", data, 20), (4.5,))
            self.assertEqual(data[44:48], b"____")
            with self.assertRaisesRegex(ValueError, "emissiveColorMultiplier"):
                write_emission_constants(fragment, 8, params[1:], 1.)
            with self.assertRaisesRegex(ValueError, "emissiveColorMultiplier"):
                write_emission_constants(fragment, 8, params+params[:1], 1.)

    def test_manual_masks_use_the_untinted_source_and_own_colour_once(self):
        import base64
        import struct
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from PIL import Image
        from light_assignments import apply_edits
        from native_materials import MaterialCompiler, parameter_hash
        from reference_fragment import ReferenceFragment

        # Use the real material pass and inspect its compressor inputs without
        # requiring a game installation or texture encoder on the test host.
        keys=("c8e8c282","c6f46e79","8e0d63ee")
        parameters=[("emissiveColorMultiplier",0,3),("emissiveMultiplier",12,1),
                    ("emissiveGammaExponent",16,3)]
        shader=dict(name_hash="5a693bbe",
                    constants=[dict(buffer=0,offset=o,count=n,hash=f"{parameter_hash(k):08x}")
                               for k,o,n in parameters],
                    textures=[dict(param_hash=k,param=i) for i,k in enumerate(keys)])
        material=dict(pbrMetallicRoughness=dict(baseColorTexture={"index":0},
                                               baseColorFactor=[.2,.3,.2,1.]),
                      emissiveTexture={"index":1})
        edit=dict(role="low",color=[1.,.5,0.],strength=3.25)
        custom=base64.b64encode(solid_png((89,120,255,255))).decode()
        with TemporaryDirectory() as work:
            root=Path(work)
            (root/"base.png").write_bytes(solid_png((188,188,188,255)))
            (root/"glow.png").write_bytes(solid_png((145,77,64,255)))
            for mask,red in (("Neutral highlights",212),("Base color texture",188),
                             ("Source emission",145),("Custom PNG",89),("Solid",255)):
                with self.subTest(mask=mask):
                    row=dict(role="gloss",notes=[],metallic=0.,roughness=.4)
                    appearance=dict(automotive=[row],materials=[material],
                                    images=[{"path":"base.png"},{"path":"glow.png"}],
                                    textures=[{"source":0},{"source":1}])
                    item=dict(edit,mask=mask,png=custom)
                    apply_edits(appearance,{"0:0:0":((0,0),0,[0,1,2],item)},{},set(),{})
                    for key in ("automotive","materials"):
                        appearance[key]=appearance[key][1:]
                    fragment=ReferenceFragment.__new__(ReferenceFragment)
                    fragment.v,fragment.group=bytearray(256),0
                    fragment.link(16,32)
                    fragment.link(48,64)
                    with patch("native_finishes.neutral_auxiliary",return_value={}), \
                            patch("native_materials.clone_descriptor",return_value=(32,3,48,96)):
                        writer=MaterialCompiler(fragment,dict(shaders=[shader]),root,None)
                        inputs=[]
                        def upload(data,linear,two_channels=False):
                            with Image.open(BytesIO(data)) as tex:
                                inputs.append((tex.getpixel((0,0)),linear))
                            return len(inputs)
                        writer.texture=upload
                        writer.compile(appearance,root,tier="_hi")
                    pixel,linear=inputs[fragment.ptr(96+16)-1]
                    self.assertFalse(linear)
                    self.assertEqual((pixel[0],pixel[2]),(red,0))
                    self.assertEqual(struct.unpack_from("<7f",fragment.v,64),
                                     (1.,1.,1.,3.25,1.,1.,1.))

    def test_front_emitters(self):
        for label in ("Daylight_Light_0", "DRL", "Headlight_light", "Daytime Running Light"):
            self.assertEqual(self.slots(label), {0})

    def test_preserve_other_lights(self):
        for label in ("Tail_light", "Headlight_indicator", "Cluster", "DRL blue", "Light"):
            self.assertFalse(self.slots(label))
        self.assertFalse(self.slots("Headlight", (1,.3,0)))
        self.assertFalse(self.slots("DRL", overrides={"Light":"light"}))

    def test_map_chroma(self):
        self.assertTrue(neutral_map(solid_png([120,120,120,255])))
        self.assertFalse(neutral_map(solid_png([255,30,0,255])))

    def test_shared_front_and_rear(self):
        from native_materials import front_variants
        from vehicle_lighting import partition
        row=dict(name="Shared",role="light",emission=[1,1,1],notes=[])
        data=dict(materials=[{}],automotive=[row])
        regions={"0:0:0": (0,"left",[0,1,2])}
        self.assertFalse(front_variants(data,regions,{"Shared":"light"},set()))
        white=set()
        slots=front_variants(data,regions,{},white)
        self.assertEqual(white,{1})
        self.assertEqual(partition([0,1,2,3,4,5],slots[0,0],0),{1:[0,1,2],0:[3,4,5]})

    def test_bilateral_atlas_uses_geometry_as_emission_mask(self):
        from native_materials import front_variants
        mat = dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=2)))
        data = dict(materials=[mat], automotive=[dict(name="", role="chrome", emission=[0]*3, notes=[])])
        regions = {"0:0:1": (0, "left", [1,2,3]), "0:0:2": (0, "right", [4,5,6])}
        slots = front_variants(data, regions, {}, set())
        self.assertEqual(slots[0,0], dict.fromkeys(range(1,7), 1))
        self.assertTrue(data["automotive"][1]["ledIslands"])
        self.assertFalse(data["automotive"][1].get("ledAtlas"))
        variant = data["materials"][1]
        self.assertEqual(variant["pbrMetallicRoughness"], mat["pbrMetallicRoughness"])
        self.assertEqual(variant["emissiveFactor"], [1]*3)
        self.assertNotIn("emissiveTexture", variant)
        self.assertNotIn("emissiveFactor", mat)

    def test_mixed_emission_atlas_qualifies_only_neutral_front_island(self):
        from unittest.mock import patch
        from io import BytesIO
        import numpy as np
        from PIL import Image
        from light_assignments import filter_emissive_regions
        from native_materials import front_variants
        image = Image.new("RGBA",(32,32),(255,95,0,255))
        image.paste((140,143,145,128),(0,0,16,16))
        data = BytesIO()
        image.save(data,"PNG")
        mat = dict(emissiveFactor=[.7]*3,emissiveTexture=dict(index=0))
        doc = dict(nodes=[dict(mesh=0)],meshes=[dict(primitives=[{}])],materials=[mat])
        rows = [dict(name="shared",role="light",emission=[.7]*3,notes=[])]
        uv = np.array([[.05,.05],[.35,.05],[.05,.35],[.55,.05],[.85,.05],[.55,.35]])
        regions = {"0:0:0":(0,"left",[0,1,2]),"0:0:3":(0,"right",[3,4,5])}
        white = {0}
        with patch("light_assignments.mapped_texture",return_value=data.getvalue()), \
             patch("glb_geometry.primitive_streams",return_value=(None,None,None,{"TEXCOORD_0":uv})), \
             patch("light_assignments.triangles",return_value=np.arange(6).reshape(-1,3)):
            filter_emissive_regions(None,doc,None,rows,regions,white,{})
        self.assertEqual(regions,{"0:0:0":(0,"left",[0,1,2],True)})
        self.assertEqual(white,set())
        appearance=dict(materials=[mat],automotive=rows)
        variants=front_variants(appearance,regions,{},white)
        self.assertEqual(variants,{(0,0):{0:1,1:1,2:1}})
        self.assertTrue(appearance["automotive"][1]["neutralEmission"])
        self.assertEqual(appearance["materials"][0],mat)
        self.assertEqual(white,{1})

    def test_dedicated_neutral_drl_and_reverse_variants(self):
        from native_materials import front_variants
        mat=dict(emissiveFactor=[.7]*3,extensions={"KHR_materials_emissive_strength":{"emissiveStrength":3.}})
        rows=[dict(name="shared",role="light",emission=[2.1]*3,notes=[])]
        appearance=dict(materials=[mat],automotive=rows)
        regions={"0:0:0":(0,"left",[0,1,2],True,"daytime"),"1:0:0":(0,"right",[0,1,2],True,"reverse")}
        white=set()
        slots=front_variants(appearance,regions,{},white)
        self.assertEqual(set(slots[0,0].values()),{1})
        self.assertEqual(set(slots[1,0].values()),{2})
        self.assertEqual(appearance["materials"][1]["extensions"]["KHR_materials_emissive_strength"]["emissiveStrength"],10.)
        self.assertEqual(appearance["materials"][2],mat)
        self.assertEqual(white,{1,2})

    def test_led_mask(self):
        from native_materials import led_mask
        from PIL import Image
        from io import BytesIO
        for color, expected in [([210,210,210],255),([235,180,140],0),([60,60,60],0)]:
            with Image.open(BytesIO(led_mask(solid_png(color+[255])))) as im:
                self.assertEqual(im.getpixel((0,0)),(expected,)*3)
