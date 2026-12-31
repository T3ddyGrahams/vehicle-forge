"""An add-on's native sound is metadata, independent of drive and body."""
from pathlib import Path
import os
import struct
import tempfile
import unittest
from unittest.mock import patch

import engine_audio as audio


class VoiceTests(unittest.TestCase):
    def test_default_does_not_read_audio_or_start_an_external_player(self):
        with patch.object(audio,"stock",side_effect=AssertionError):
            self.assertIsNone(audio.choice({},verify=True))
            self.assertIsNone(audio.compile_audio(Path("missing.rpf"),{}))

    def test_typed_name_and_ownership(self):
        for v in (None,False,1,{},"","bad/xx","a"*49,"UPPER"):
            with self.subTest(v=v), self.assertRaises(ValueError):
                audio.choice(dict(native_audio=v))
        self.assertEqual(audio.choice(dict(nativeAudio="motor"),manifest=True),"motor")
        with patch.object(audio,"catalogue",return_value={}), self.assertRaisesRegex(ValueError,"Unavailable"):
            audio.choice(dict(native_audio="unknown"),verify=True)

    def test_no_arbitrary_archive_or_overlong_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/"audio.rpf"
            f.write_bytes(b"not a game file")
            with self.assertRaises(ValueError):
                audio.stock(f)
        with self.assertRaises(ValueError):
            audio.Bank(struct.pack("<4I",581,9999,0,0))
        with self.assertRaises(ValueError):
            audio.words(bytes(8),7)
        with self.assertRaises(ValueError):
            audio.table(bytes(64),8,12,64)
        with self.assertRaises(ValueError):
            audio.build(b"",{"first":"second"},["second"])


def original():
    data=os.environ.get("FORGE_TEST_DATA_ARCHIVE")
    return Path(data).with_name("audio.rpf") if data else None


@unittest.skipUnless(original() and original().is_file(),"requires verified local original audio metadata")
class LocalVoices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive=original().with_name("packs.rpf")
        cls.source=audio.stock(original())
        cls.voices=audio.catalogue(cls.archive)

    def test_all_supported_voices_and_original_index_entries(self):
        self.assertEqual(len(self.voices),180)
        requests={"vf_audio_"+name:name for name in self.voices}
        new=audio.build(self.source,requests,self.voices)
        self.assertEqual(audio.build(self.source,dict(reversed(requests.items())),self.voices),new)
        start=audio.Bank(self.source)
        result=audio.Bank(new)
        self.assertEqual(len(start.map32),260)
        self.assertEqual(len(start.map64),260)
        self.assertEqual(result.n,start.n+len(requests))
        for name,donor in requests.items():
            pos=result.get(name)
            old=start.get(donor)
            self.assertIsNotNone(pos)
            self.assertIsNone(start.get(name))
            self.assertEqual(old,result.get(donor))
            self.assertEqual(self.voices[donor].affinity(self.voices[donor]),1.)
            self.assertEqual(new[8+pos+12:8+pos+108],self.source[8+old+12:8+old+108])
        # Every unmodified record, even those after the expanded indices, stays intact.
        for table,new_table in [(start.outer32,result.outer32),(start.outer64,result.outer64)]:
            mapping={int(k):int(off) for k,off in new_table}
            old=sorted([(int(off)+8,int(k)) for k,off in table])
            for i,(off,key) in enumerate(old):
                if off in (start.pos32,start.pos64):
                    continue
                stop=old[i+1][0] if i+1<len(old) else start.end
                at=8+mapping[key]
                if new[at:at+(stop-off)]!=self.source[off:stop]:
                    self.fail(f"An original record for {key} changed")
        for bad in ({"phoenix":"phoenix"},{"example":"not_found"}):
            with self.assertRaises(ValueError):
                audio.build(self.source,bad,self.voices)

    def test_real_mount_rejects_an_extra_owner_changes_and_recovers(self):
        from test_layered_vfs import LayeredVFS
        from vehicle_runtime.core import save,digest
        with patch.object(audio.title_data,"current_archive",return_value=self.archive):
            case=LayeredVFS()
            case.setUp()
            self.addCleanup(case.doCleanups)
            sounds=dict(example="phoenix",second="zorrusso")
            filename=case.provider/audio.NAME
            filename.parent.mkdir(parents=True)
            data=audio.compile_audio(self.archive,sounds)
            filename.write_bytes(data)
            case.index.update(nativeAudio=sounds)
            case.index["stagedFiles"][audio.NAME]=digest(filename)
            save(case.provider/"index.json",case.index)
            case.prepare()
            initial=(case.layer/audio.NAME).stat().st_mtime_ns
            case.prepare()
            self.assertEqual((case.layer/audio.NAME).stat().st_mtime_ns,initial)
            with self.assertRaises(ValueError):
                audio.installed(filename,["example"])
            staged=case.layer/audio.NAME
            staged.write_bytes(data[:-1]+bytes([data[-1]^1]))
            with self.assertRaises(ValueError):
                case.prepare()
            self.assertTrue(staged.exists())
            staged.write_bytes(data)
            case.publish([],[])
            case.prepare()
            self.assertFalse(staged.exists())
