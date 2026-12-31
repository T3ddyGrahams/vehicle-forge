"""Generated emitters must not inherit the chassis paint mask."""
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from complex_drawable import DrawableWriter, emission_colours, emission_streams
from reference_fragment import PHYSICAL, ReferenceFragment


class EmissionColourTests(unittest.TestCase):
    def test_emitter_cannot_inherit_a_body_modulation_or_alpha(self):
        for tier, body in ((b"\xff"*4, b"\x04\x80\x80\x3f"),
                           (b"\xff\xff\x00\xff", b"\x13\x80\x80\x3f")):
            fmt = {1: (24, 4, 0x26, body), 12: (25, 4, 0x26, body)}
            result = emission_streams(fmt, {24: tier, None: bytes(4)}, 24, 3)
            self.assertEqual(result, {1: tier*3, 12: b"\xff"*12})
            self.assertEqual(fmt[12][-1], body)
            self.assertEqual(emission_streams({1: fmt[1]}, {}, 2, 1), {1: b"\xff"*4})
            with self.assertRaisesRegex(ValueError, "modulation"):
                emission_streams({**fmt, 12: (25, 2, 0x28)}, {}, 24, 1)

    def test_selects_template_and_joint_within_current_level(self):
        # The first section is bodywork with an unrelated slot. The second
        # model is an emitter with one joint-specific colour.
        v, p = bytearray(2400), bytearray(512)
        ptr = {80: 128, 88: 152}
        f = SimpleNamespace(v=v, p=p, draw=0, ptr=ptr.__getitem__)
        for i, level in enumerate((128, 152)):
            data = 200 + i*1000
            ptr[level] = data
            struct.pack_into("<H",v,level+8,2)
            body, model = data+32,data+112
            ptr[data],ptr[data+8] = body,model
            for j, section in enumerate((body,model)):
                struct.pack_into("<H",v,section+16,1)
                ptr[section+32] = data+200+2*j
                struct.pack_into("<H",v,ptr[section+32],4+j)
            table, geom, vb, decl = data+224,data+248,data+344,data+432
            ptr[model+8],ptr[table],ptr[geom+8],ptr[vb+64] = table,geom,vb,decl
            base = i*256
            struct.pack_into("<I",v,vb+8,64)
            struct.pack_into("<Q",v,vb+24,PHYSICAL+base)
            struct.pack_into("<Q",v,decl+312,3<<10)
            v[decl+208+24],v[decl+260+24] = 4,28
            struct.pack_into("<I",v,decl+24*4,128)
            struct.pack_into("<I",p,base+4,(64<<8)|0x26)
            v[decl+208+20] = 2
            struct.pack_into("<I",v,decl+20*4,144)
            struct.pack_into("<3H",p,base+144,333,2,2)
            p[base+128:base+140] = bytes([254,255,i,255])+bytes([255,254,i,255])*2

        for i in (0,1):
            values = emission_colours(f,i,5)
            self.assertEqual(values[None],bytes([255,254,i,255]))
            self.assertEqual(values[333],bytes([254,255,i,255]))
            self.assertEqual(values[2],values[None])
            self.assertEqual(emission_colours(f,i,9),{})
        p[4]=0
        with self.assertRaisesRegex(ValueError,"emission colour"):
            emission_colours(f,0,5)

    def test_native_emitter_and_body_output_at_each_lod(self):
        from reference_data import extract
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not directory:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR to read the stock vertex formats")
        for suffix, expected in (("_hi",b"\xff"*4),("_mid",b"\xff\xff\x00\xff")):
            path = Path(directory)/("phoenix"+suffix+".zft")
            f = ReferenceFragment(path)
            ref = extract(path)
            shaders = ref["drawable"]["shaders"]
            lamp = next(i for i,s in enumerate(shaders) if s["name_hash"]=="5a693bbe")
            head = next(b["index"] for b in ref["drawable"]["skeleton"] if b["name"]=="headlight_l")
            writer = DrawableWriter(f,0)
            body = writer.channels[1][3]
            self.assertNotEqual(body,expected)
            items = [([(0,0,0),(1,0,0),(0,1,0)],[(0,0,1)]*3,{},[0,1,2],bone,slot)
                     for bone,slot in ((0,0),(head,lamp))]
            with patch("complex_drawable.parts",return_value=items):
                writer.replace({},b"",{},ref,0,steering={})
            for lod in range(2 if suffix=="_mid" else 1):
                model = f.ptr(f.ptr(f.ptr(f.draw+80+8*lod)))
                for j,colour in enumerate((body,expected)):
                    vb = f.ptr(f.ptr(f.ptr(model+8)+8*j)+8)
                    start = struct.unpack_from("<Q",f.v,vb+24)[0]-PHYSICAL
                    offset = (struct.unpack_from("<I",f.p,start+4)[0]>>8)*2
                    self.assertEqual(f.p[start+offset:start+offset+12],colour*3)
                    other = (struct.unpack_from("<I",f.p,start+4*12)[0]>>8)*2
                    word = writer.channels[12][3] if j == 0 else b"\xff"*4
                    self.assertEqual(f.p[start+other:start+other+12],word*3)
