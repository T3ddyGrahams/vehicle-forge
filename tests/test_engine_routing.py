"""Per-model synth recipes, original audio identity and non-engine routing."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import numpy as np

import engine_audio as audio
from engine_sound.design import draft, model_hash, LAYOUTS
from engine_sound.settings import automatic, request
from engine_sound import stream
from engine_sound.synth import Params, native_params
from test_engine_audio import original


def row(name, **spec):
    engine = automatic(spec)
    return dict(modelId=name, modelHash=model_hash(name), donor="example",
                engineSound=request(name, dict(engine_sound_mode="synthesized", engine=engine)))


class RecipeStream(unittest.TestCase):
    def test_only_selected_model_and_verified_runtime(self):
        rows = [row("newcar", cylinders=4), dict(modelId="second", nativeAudio="example")]
        self.assertEqual(audio.session(rows), {"second": "example"})
        self.assertIsNone(audio.synthesis_data(rows,audio.session(rows)))
        voices=audio.session(rows,enabled=True)
        self.assertEqual(voices,{"newcar":{"synthesis":1,"voice":"example"},"second":"example"})
        data=audio.synthesis_data(rows,voices)
        self.assertEqual(stream.HEADER.unpack_from(data), (stream.MAGIC,1,stream.RECORD))
        self.assertEqual(len(data),stream.HEADER.size+stream.RECORD)
        original_data=data
        rows[0]["nativeAudio"]="new_voice"
        with self.assertRaises(ValueError):
            audio.synthesis_data(rows,voices)
        voices=audio.session(rows,enabled=True)
        self.assertEqual(voices["newcar"]["voice"],"new_voice")
        self.assertEqual(audio.synthesis_data(rows,voices),original_data)
        rows[0].pop("engineSound")
        self.assertEqual(audio.session(rows,enabled=True),{"newcar":"new_voice","second":"example"})
        with self.assertRaises(ValueError):
            audio.synthesis_data(rows,voices)

    def test_all_layouts_preserve_exact_studio_parameters(self):
        rows=[row(f"vf_audio_{i}",cylinders=n,layout=kind,aspiration="turbocharged",boost_bar=.7,
                  idle_rpm=780,redline_rpm=7025,exhaust="sport") for i,(n,kind) in enumerate(LAYOUTS)]
        data=stream.encode(rows)
        self.assertEqual(data,stream.encode(reversed(rows)))
        records={int(r["modelHash"],16):r for r in rows}
        self.assertEqual(stream.HEADER.unpack_from(data),(b"VFES01\r\n",len(rows),1388))
        previous=0
        for start in range(stream.HEADER.size,len(data),stream.RECORD):
            record=data[start:start+stream.RECORD]
            key,name=stream.IDENTITY.unpack_from(record)
            self.assertGreater(key,previous)
            previous=key
            r=records.pop(key)
            self.assertEqual(name.rstrip(b"\0").decode(),r["modelId"])
            self.assertEqual(stream.CRC.unpack_from(record,len(record)-4)[0],zlib.crc32(record[:-4]))
            control=stream.CONTROLS.unpack_from(record,stream.IDENTITY.size)
            self.assertEqual(control[0],780)
            expected=draft(r["modelId"],r["engineSound"]["engine"])
            params=record[stream.IDENTITY.size+stream.CONTROLS.size:-4]
            self.assertEqual(params,bytes(native_params(expected["engine"],expected["physics"])))
            q=Params.from_buffer_copy(params)
            self.assertEqual((q.red,q.turbo),(7025,.7))
        self.assertFalse(records)

    def test_partial_catalog_falls_back_per_model_and_preserves_native(self):
        unsupported = dict(row("missing"), donor="nocatalog")
        supported = dict(row("working"), donor="nocatalog", nativeAudio="measured")
        rows = [unsupported, supported, dict(modelId="unchanged", nativeAudio="measured")]
        with patch.object(audio, "catalogue", return_value={"measured":object()}):
            voices = audio.session(rows, enabled=True, archive=Path("packs.rpf"))
            self.assertEqual(voices, {"working":{"voice":"measured","synthesis":1},
                                      "unchanged":"measured"})
            selected = stream.encode([supported])
            self.assertEqual(audio.synthesis_data(rows, voices, archive=Path("packs.rpf")), selected)
            self.assertEqual(audio.synthesis_data(rows, voices), selected)
            with self.assertRaises(ValueError):
                audio.synthesis_data(rows, dict(voices, missing=dict(voice="nocatalog", synthesis=1)),
                                     archive=Path("packs.rpf"))
            with self.assertRaises(ValueError):
                audio.session([dict(supported, nativeAudio="nocatalog")], enabled=True, archive=Path("packs.rpf"))
            with self.assertRaises(ValueError):
                audio.session([supported, supported], enabled=True, archive=Path("packs.rpf"))
        with patch.object(audio, "catalogue", side_effect=ValueError("unsupported archive")):
            self.assertEqual(audio.session([unsupported], enabled=True, archive=Path("packs.rpf")), {})

    def test_reject_duplicate_owner_even_without_native_override(self):
        with self.assertRaises(ValueError):
            audio.session([dict(modelId="same"), row("same")], enabled=True)
        with self.assertRaises(ValueError):
            audio.session([dict(modelId="one",nativeAudio={"synthesis":1,"voice":"other"})])

    def test_bad_owner_and_unsupported_schema_rejected(self):
        r=row("vf_test",cylinders=6)
        for wrong in (dict(r,modelId="other"),dict(r,modelHash="00"),
                      dict(r,engineSound=dict(r["engineSound"],shell="bad"))):
            with self.assertRaises(ValueError):
                stream.encode([wrong])
        with self.assertRaises(ValueError):
            stream.encode([r,r])
        self.assertIsNone(stream.encode([]))
        for bad in ({"voice":"p","synthesis":True},{"voice":"p","synthesis":2},{"synthesis":0},0):
            with self.assertRaises(ValueError):
                audio._voice(bad)


@unittest.skipUnless(original() and original().is_file(),"requires verified local original audio metadata")
class LocalSelectorRouting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive=original().with_name("packs.rpf")
        cls.source=audio.stock(original())
        cls.before=audio.Bank(cls.source)
        cls.usable=audio.profiles(cls.before,cls.archive)
        cls.selectors=audio._Selectors(cls.before,cls.usable)

    def test_all_originals_unchanged_every_synth_route_has_a_single_private_owner(self):
        requests={"vf_test_"+k:{"voice":k,"synthesis":1} for k in self.usable}
        requests["a_particular_native"]=min(self.usable)
        result=audio.build(self.source, requests, self.usable)
        self.assertEqual(result,audio.build(self.source,dict(reversed(requests.items())),self.usable))
        after=audio.Bank(result)
        self.assertEqual(after.n,self.before.n+len(requests)+len(self.usable))
        verified=audio._Selectors(after,self.usable)
        for old,new in ((self.before.outer32,after.outer32),(self.before.outer64,after.outer64)):
            by_key=dict((int(k),int(v)) for k,v in new)
            records=sorted((int(offset)+8,int(key)) for key,offset in old)
            for i,(offset,key) in enumerate(records):
                if offset in (self.before.pos32,self.before.pos64,self.selectors.start):
                    continue
                stop=records[i+1][0] if i+1<len(records) else self.before.end
                at=8+by_key[key]
                if result[at:at+(stop-offset)]!=self.source[offset:stop]:
                    self.fail(f"An original record for {key} changed")
        private=set()
        for model,choice in requests.items():
            voice=audio._voice(choice)
            pos=after.get(model)+8
            old=self.before.get(voice)+8
            self.assertEqual(result[pos+16:pos+108],self.source[old+16:old+108])
            if isinstance(choice,str):
                self.assertEqual(result[pos+12:pos+16],self.source[old+12:old+16])
                continue
            at=verified.reference(audio.u("I",result,pos+12))
            self.assertNotIn(at,private)
            private.add(at)
            old_table,table=self.selectors.templates[voice]
            self.assertEqual(result[at:at+8],table[:8])
            for i,(key,value) in enumerate(struct.iter_unpack("<II",table[8:])):
                current=struct.unpack_from("<II",result,at+8+i*8)
                expected=self.selectors.off if key in audio.ENGINE_FIELDS and value!=0xffffffff else value
                self.assertEqual(current,(key,expected))
            old_refs=self.before.refs[(self.before.refs>=old_table)&(self.before.refs<old_table+len(table))]
            new_refs=after.refs[(after.refs>=at)&(after.refs<at+len(table))]
            np.testing.assert_array_equal(old_refs-old_table,new_refs-at)
        self.assertEqual(len(private),len(self.usable))

    def test_shared_donor_and_mount_revalidation(self):
        donor=min(self.usable)
        choices={"native_car":donor,"synth_car":{"voice":donor,"synthesis":1}}
        raw=audio.compile_audio(self.archive,choices)
        with tempfile.TemporaryDirectory() as work, patch.object(audio.title_data,"current_archive",return_value=self.archive):
            image=Path(work)/"image"
            image.write_bytes(raw)
            self.assertEqual(audio.installed(image,choices),choices)
            with self.assertRaises(ValueError):
                audio.installed(image,["synth_car"])
            bank=audio.Bank(raw)
            offset=bank.get("synth_car")+8+12
            image.write_bytes(raw[:offset]+bytes([raw[offset]^1])+raw[offset+1:])
            with self.assertRaises(ValueError):
                audio.installed(image,choices)
