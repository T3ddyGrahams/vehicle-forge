"""Voice browsing and bounded engine-effect listening with a memory sink only."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QScrollArea

import main  # bootstrap Studio path conventions
import drive_profiles
import drive_selection as drive
import engine_audio
from engine_panel import imported_sound_details
from engine_sound import references as audio


def _clip(root, name="engine", *, rate=24000, samples=1200, value=8192, width=2):
    target = root/(name+".wav")
    with wave.open(str(target),"wb") as stream:
        stream.setparams((1,width,rate,samples,"NONE",""))
        stream.writeframes(value.to_bytes(width,"little",signed=width!=1)*samples)
    return audio.inspect(target)[0]


def _effect(pcm, codec=0, flags=0xFF020001):
    """One synthetic, unstreamed mono effect record."""
    info = bytearray(32)
    struct.pack_into("<IIH",info,0,len(pcm)//2,0,48000)
    info[28] = codec
    head = struct.pack("<4sIIII",b"ADAT",flags,1,36,(2<<29)|17)
    head += struct.pack("<QQ", (0x76<<56)|(32<<28)|36,(0x55<<56)|(len(pcm)<<28)|68)
    return head+info+pcm


class Effects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_scoped_profile_and_subdirectory_only(self):
        _clip(self.root,"test_drive")
        _clip(self.root,"test_driven")
        folder = self.root/"test_drive"
        folder.mkdir()
        _clip(folder,"start")
        _clip(folder,"intake")
        (folder/"readme.md").write_text("no effect")
        rows,warnings = audio.library(self.root,"test_drive")
        self.assertFalse(warnings)
        self.assertEqual({row.title for row in rows},{"test drive","start","intake"})
        for key in ("test","test_drive/..","..","start",""):
            self.assertEqual(audio.library(self.root,key),((),()))

    def test_pcm_mono_resampling_8_16_24_and_32_bit(self):
        for width,value in ((1,160),(2,-8192),(3,2**21),(4,-2**29)):
            clip = _clip(self.root,width=width,value=value)
            result = audio.decode(clip)
            self.assertEqual(result.shape,(2400,2))
            self.assertEqual(result.dtype,np.float32)
            np.testing.assert_array_equal(result,.25 if value>0 else -.25)

    def test_pcm_bank_no_external_tool_or_game_data(self):
        bank = self.root/"idle.awc"
        bank.write_bytes(_effect(struct.pack("<hhh",0,-32768,16384)))
        with patch("subprocess.Popen",side_effect=AssertionError):
            clip, = audio.inspect(bank)
            self.assertFalse(clip.compressed)
            np.testing.assert_array_equal(audio.decode(clip),[[0.,0.],[-1.,-1.],[.5,.5]])
        for malformed in (b"ADAT", _effect(b"\0\0",flags=1), _effect(b"\0\0",codec=66),
                          _effect(b"\0\0")[:-1], _effect(b"\0"*2,codec=5)):
            bank.write_bytes(malformed)
            with self.assertRaises(ValueError):
                audio.inspect(bank)

    def test_opus_pages_duration_crc_and_final_trim(self):
        # Only the packet framing is under test. No encoded recordings or player.
        stop = threading.Event()
        frames = 1001
        pkt = bytes([31<<3])+bytes(254)  # 20 ms, exact Ogg lacing boundary.
        sound = (struct.pack("<H",len(pkt))+pkt)*2
        wrapped = audio._wrap_opus(sound,frames,stop)
        pages = []
        while wrapped:
            head = struct.unpack_from("<4sBBQIIIB",wrapped)
            self.assertEqual(head[:2],(b"OggS",0))
            segments = wrapped[27:27+head[-1]]
            length = 27 + len(segments) + sum(segments)
            page,wrapped = wrapped[:length],wrapped[length:]
            crc = 0
            for b in page[:22]+bytes(4)+page[26:]:
                crc ^= b << 24
                for _ in range(8):
                    crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
            self.assertEqual(crc,head[6])
            pages.append((head,page[27+len(segments):],segments))
        self.assertEqual([x[0][5] for x in pages],[0,1,2,3])
        self.assertEqual([x[0][2] for x in pages],[2,0,0,4])
        self.assertEqual([x[0][3] for x in pages],[0,0,960,frames+312])
        self.assertEqual(pages[0][1][:8],b"OpusHead")
        self.assertEqual(pages[1][1][:8],b"OpusTags")
        self.assertEqual(pages[2][2],bytes([255,0]))
        self.assertEqual(pages[3][1],pkt)

    def test_invalid_or_cancelled_opus_does_not_invoke_a_decoder(self):
        stop = threading.Event()
        for packet in (b"", b"\x03", b"\x03\x00", b"\xfb\x07"):
            with self.assertRaises(ValueError):
                audio._opus_frames(packet)
        for data,frames in ((b"",0),(b"",31*48000),(b"\x01",960),(b"\x02\0\xf8",960),
                            (b"\x01\0\xf8",961)):
            with self.assertRaises(ValueError):
                audio._wrap_opus(data,frames,stop)
        stop.set()
        with self.assertRaisesRegex(ValueError,"stopped"):
            audio._wrap_opus(b"\x01\0\xf8",480,stop)

    def test_trust_and_xma_header(self):
        bank = self.root/"rev.awc"
        bank.write_bytes(_effect(bytes(2048),codec=5))
        clip, = audio.inspect(bank)
        self.assertTrue(clip.compressed)
        packed = audio._xma_wave(clip,bytes(2048))
        self.assertEqual(packed[:4],b"RIFF")
        self.assertEqual(struct.unpack_from("<I",packed,4)[0],len(packed)-8)
        self.assertEqual(struct.unpack_from("<IHHI",packed,16),(52,0x166,1,48000))
        self.assertEqual(packed[72:76],b"data")
        with self.assertRaises(ValueError):
            audio._xma_wave(replace(clip,frames=0),b"")
        exe = self.root/"ffmpeg.exe"
        exe.write_bytes(b"test data")
        with patch("subprocess.Popen",side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,"changed"):
                audio.decode(clip,(str(exe),"wrong"))
            with self.assertRaisesRegex(ValueError,"Audio settings"):
                audio.decode(clip)
            with self.assertRaisesRegex(ValueError,"Expected Ogg Opus"):
                audio.decode(replace(clip,encoding="Opus"),(str(exe),audio.decoder_id(exe)))

    def test_pcm_limits_edits_and_cancellation(self):
        clip = _clip(self.root,rate=8000,samples=8000*(audio.MAX_SECONDS+1))
        with self.assertRaisesRegex(ValueError,"30 seconds"):
            audio.decode(clip)
        clip.file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"changed"):
            audio.decode(clip)
        with self.assertRaisesRegex(ValueError,"PCM WAV"):
            audio.decode(audio.inspect(clip.file)[0])
        session = audio.Playback([clip],gain=.1)
        with patch.object(audio,"Output",side_effect=AssertionError):
            session.cancel()
            session.start()
            session.thread.join(1)
            self.assertFalse(session.thread.is_alive())
            self.assertFalse(session.error)

    def test_worker_mix_gain_and_end(self):
        a,b = _clip(self.root,"intake"), _clip(self.root,"motor",value=16384)
        blocks = []
        session = audio.Playback([a,b],gain=.5)
        with patch.object(audio,"Output") as device:
            stream = device.return_value
            stream.queued.return_value = 0
            stream.ready.return_value = True
            stream.write.side_effect = lambda samples:blocks.append(samples.copy())
            session.start()
            session.thread.join(2)
            self.assertEqual(session.error,"")
            self.assertFalse(session.thread.is_alive())
            self.assertEqual(session.levels.status,"ended")
            self.assertEqual(session.frames,session.position)
            self.assertEqual(len(blocks),5)
            np.testing.assert_array_equal(blocks[1],.1875)
            self.assertEqual(session.levels.frames,session.frames)
            stream.close.assert_called_once()

    def test_short_loop_then_stop_without_device_leak(self):
        session = audio.Playback([_clip(self.root,samples=36)],gain=.2,loop=True)
        started = threading.Event()
        with patch.object(audio,"Output") as device:
            stream = device.return_value
            state = {"ready":True}
            def write(block):
                state["ready"]=False
                started.set()
            stream.write.side_effect = write
            stream.ready.side_effect = lambda:state["ready"]
            stream.queued.return_value=0
            session.start()
            self.assertTrue(started.wait(1))
            try:
                session.paused=True
                limit=time.monotonic()+1
                while session.levels.status!="paused" and time.monotonic()<limit:
                    time.sleep(.005)
                self.assertEqual(session.levels.status,"paused")
                self.assertLess(session.position,session.frames)
            finally:
                session.close()
                session.thread.join(1)
            self.assertEqual(session.levels.status,"stopped")
            stream.close.assert_called_once()


class VoiceSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.project=dict(template="frame",fit=dict(vehicle_class="SPORT",handling_profile="second",
            handling_overrides={"fMass":1544}),gta5=dict(vehicle=dict(audioNameHash="third"),
            sourceHandling=dict(fDriveBiasFront=0.,nInitialDriveGears=6,fDriveInertia=.2)))
        def voice(name, gears, route, refs):
            d=drive_profiles.Profile(name,6,1500,.7,0.,.5,.2,gears,(),None)
            return engine_audio.Voice(name,6,refs,d,route)
        self.voices={
            "third":voice("third",6,("engine","turbo"),(4,5)),
            "first":voice("first",10,("electricengine",),(6,)),
            "second":voice("second",8,("engine","electricengine","intake"),(4,7))}
        self.matches=drive.rank(self.project,self.voices,sound=True)

    def test_only_sound_evidence_and_no_fake_engine_details(self):
        self.assertEqual(self.matches[0].profile.name,"third")
        self.assertIn("audio links shared",str(self.matches[1].reasons))
        self.assertNotIn("%",str([m.reasons for m in self.matches]))
        facts=imported_sound_details(self.project,{})
        self.assertIn("third",facts)
        self.assertNotIn("cylinders",facts)
        self.assertNotIn("wheelbase",facts)
        data = {"extras":{"engine":{"cylinders":8,"redlineRPM":6730}}}
        self.assertIn("8 cylinders",imported_sound_details(self.project,data))
        self.assertIn("6730 RPM",imported_sound_details(self.project,data))
        self.assertEqual(drive.sound_kind(self.voices["second"]),"Dual")
        self.assertIn("Effect routes",drive.sound_facts(self.voices["third"]))
        self.assertNotIn("turbocharged",drive.sound_facts(self.voices["third"]).lower())
        dims={"length":8000,"wheelbase":90,"height":3}
        other=drive.rank(self.project,self.voices,sound=True,dimensions=dims,
                         measurements={"first":dims})
        self.assertEqual(other,self.matches)

    def test_sort_filter_select_and_reset_keep_other_choices(self):
        original=deepcopy(self.project)
        dialog=drive.DriveDialog(None,self.project,{},b"",sound=True,comparison=(self.matches,0))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.resize(804,390)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.current(),self.matches[0])
        self.assertTrue(dialog.preview.compact)
        self.assertFalse(dialog.preview.play.isEnabled())
        self.assertIn("no recording",dialog.preview.notice.text())
        self.assertFalse(dialog.preview.scope.isVisible())
        self.assertFalse(dialog.preview.transport.isVisible())
        self.assertTrue(dialog.preview.browse.isVisible())
        self.assertEqual(dialog.count.text(), '3 profiles')
        dialog.more.click()
        self.assertIn('Audio links', dict(dialog.preview.facts))
        self.assertTrue(dialog.preview.spec.isVisible())
        dialog.more.click()
        self.assertNotIn('Audio links', dict(dialog.preview.facts))
        dialog.table.sortItems(3,Qt.DescendingOrder)
        self.assertEqual(dialog.table.item(0,0).text(),"first")
        dialog.family.setCurrentText("Electric")
        dialog.table.sortItems(0,Qt.DescendingOrder)
        self.app.processEvents()
        shown=[i for i in range(3) if not dialog.table.isRowHidden(i)]
        self.assertEqual(len(shown),1)
        dialog.table.selectRow(shown[0])
        self.assertEqual(dialog.current().profile.name,"first")
        dialog.filter.setText("unavailable")
        self.assertIsNone(dialog.current())
        self.assertFalse(dialog.ok.isEnabled())
        dialog.recommend()
        self.assertEqual(dialog.current().profile.name,"third")
        dialog.table.sortItems(0,Qt.AscendingOrder)
        dialog.table.selectRow(0)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.ok.click()
        self.assertEqual(dialog.selection["fit"]["native_audio"],"first")
        self.assertEqual(drive.select(dialog.selection,None,sound=True),original)
        self.assertEqual(self.project,original)

    def test_profile_samples_and_manual_clips_remain_private_to_the_comparison(self):
        from voice_preview import QFileDialog
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sample = _clip(folder, "third")
        other = _clip(folder, "manual", value=1024)
        dialog = drive.DriveDialog(None,self.project,{},b"",sound=True,comparison=(self.matches,0))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        voice = dialog.preview
        voice.directory = str(folder)
        voice.select(None)
        voice.select(self.matches[0])
        def receive():
            deadline = time.monotonic()+2.
            while voice.job is not None and time.monotonic()<deadline:
                self.app.processEvents()
                time.sleep(.005)
            self.assertIsNone(voice.job)
        receive()
        self.assertEqual(voice.current(),("third",(sample,)))
        voice.pin.click()
        second = self.matches[1]
        voice.select(second)
        receive()
        self.assertIsNone(voice.current())
        with patch.object(QFileDialog,"getOpenFileNames",return_value=([str(other.file)],"")):
            voice.browse.click()
        receive()
        self.assertEqual(voice.pinned,("third",(sample,)))
        self.assertEqual(voice.current(),(second.profile.name,(other,)))
        self.assertTrue(voice.a.isEnabled() and voice.b.isEnabled())
        self.assertFalse(voice.a.isHidden())
        self.assertTrue(voice.play.isHidden())
        self.assertFalse(voice.transport.isHidden())
        voice.pin.click()
        self.assertIsNone(voice.pinned)
        self.assertTrue(voice.a.isHidden() and voice.b.isHidden())
        self.assertFalse(voice.play.isHidden())
        self.assertEqual(voice.current(),(second.profile.name,(other,)))
        selection = drive.select(self.project,second.profile,sound=True)
        self.assertNotIn(str(other.file),str(selection))
        self.assertNotIn(str(sample.file),str(selection))
        self.assertEqual(selection["template"],"frame")
        dialog.reject()
        self.assertIsNone(voice.pool)
        self.assertIsNone(voice.worker)
        self.assertFalse(voice.read.isActive() or voice.ticker.isActive())

    def test_compare_does_not_read_scene_or_donor_measurements(self):
        with patch("title_data.current_archive",return_value="local"), \
             patch("title_data.vehicles",return_value=self.voices), \
             patch.object(engine_audio,"catalogue",return_value=self.voices), \
             patch.object(drive_profiles,"catalogue",return_value=({},())), \
             patch.object(drive,"measurements",side_effect=AssertionError):
            rows,count=drive.compare(self.project,{},b"",sound=True)
        self.assertEqual(count,0)
        self.assertEqual(len(rows),3)
        self.assertIsNone(rows[0].profile.drive)
        self.assertNotIn("gears",drive.sound_facts(rows[0].profile))
