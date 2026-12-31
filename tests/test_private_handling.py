import hashlib
import io
import struct
import unittest
import zlib
from unittest.mock import Mock, patch

import handling_info as h


class PrivateHandling(unittest.TestCase):
    def setUp(self):
        data=bytearray(17840)
        data[14976:16032]=(bytes([128])*16+bytes(512))*2
        donor=h.hash32("phoenix")
        data[15504]=donor&127
        struct.pack_into("<II",data,15520,donor,1234)
        struct.pack_into("<Q",data,56,0x50000000+16224)
        struct.pack_into("<H",data,76,5)
        for i,((kind,size),offset) in enumerate(zip(h.SINGLE,(14976,16304,96,16872,16032))):
            struct.pack_into("<IIQ",data,16224+16*i,kind,size,0x50000000+offset)
        struct.pack_into("<Q",data,16312,h.owner_id("phoenix"))
        checksum=patch.dict(h.PINS,{"phoenix":h.PINS["phoenix"][:4]+(hashlib.sha256(data).hexdigest(),)})
        checksum.start()
        self.addCleanup(checksum.stop)
        self.archive=Mock()
        class Local(io.BytesIO):
            def seek(self,offset):
                if offset!=190263312:raise AssertionError(offset)
                return super().seek(0)
        self.archive.open.side_effect=lambda mode:Local(zlib.compress(data))

    def test_roundtrip_both_groups(self):
        for bit in (0,128):
            name=next("test"+str(i) for i in range(100) if h.hash32("test"+str(i))&128==bit)
            resource=h.clone(self.archive,name)
            self.assertEqual(h.inspect_private(resource,name),h.hash32(name))
            with self.assertRaises(ValueError):h.inspect_private(resource,"different")

    def test_independent_stream_owner_with_shared_ancestor(self):
        import tempfile
        from pathlib import Path
        models=["demo_a","demo_b"]
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)/"sdk_addons"
            folder.mkdir()
            for model in models:
                current=h.clone(self.archive,model)
                path=folder/(model+"_handlinginfo.zmt")
                legacy=bytearray(current)
                struct.pack_into("<Q",legacy,16+16312,h.owner_id("phoenix"))
                path.write_bytes(legacy)
                self.assertFalse(h.session_current(Path(name),[model]))
                with self.assertRaisesRegex(ValueError,"owner"):
                    h.inspect_private(legacy,model)
                h.inspect_private(legacy,model,allow_legacy=True)
                with self.assertRaisesRegex(ValueError,"dependency"):
                    h.for_startup(legacy,current,model,"phoenix",legacy=False)
                fixed=h.for_startup(legacy,current,model,"phoenix",legacy=True)
                self.assertEqual(fixed,current)
                self.assertEqual(path.read_bytes(),legacy)
                self.assertEqual(struct.unpack_from("<Q",fixed,16+16312)[0],h.owner_id(model))
                path.write_bytes(fixed)
                for pos in (16+16312,16+16244,16+15520,-1):
                    bad=bytearray(legacy)
                    bad[pos]^=1
                    with self.assertRaises(ValueError):
                        h.for_startup(bad,current,model,"phoenix",legacy=True)
            self.assertTrue(h.session_current(Path(name),models))
            self.assertFalse(h.session_current(Path(name),["../bad"]))

    def test_detect_damage(self):
        resource=h.clone(self.archive,"test")
        for index in (0,8,16+14976,16+15504,16+16232,16+15520,-1):
            with self.subTest(index=index),self.assertRaises(ValueError):
                bad=bytearray(resource)
                bad[index]^=1
                h.inspect_private(bad,"test")
        with self.assertRaises(ValueError):h.inspect_private(resource[:-1],"test")

    @patch.object(h,"binding",return_value=(0,4))
    def test_crossed_references(self,_):
        for private in (False,True):
            key=h.hash32("test" if private else "phoenix")
            dep=h.hash32("test_handlinginfo" if private else "phoenix/handlinginfo")
            h.validate_binding(struct.pack("<II",key,dep),"test",private)
            for pair in ((key,0),(0,dep)):
                with self.assertRaises(ValueError):
                    h.validate_binding(struct.pack("<II",*pair),"test",private)
