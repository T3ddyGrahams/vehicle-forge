"""Synthetic readable pages. No game files or downloads required."""
from concurrent.futures import CancelledError
import io
import mmap
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

from gta5_archive import discover
from gta5_records import Resource, page_bytes
from gta5_stream import MIB, MEMBER, check_size, inflate, operation, read_stream
from test_open_vehicle import ResourceTests as _Fixtures

# Reuse the small, functional texture record without registering its test class twice.
dictionary = _Fixtures.dictionary
del _Fixtures


class LargeVehicle(unittest.TestCase):
    def test_archive_directory_and_complete_output_are_bounded(self):
        from gta5_stream import BufferReader
        from scene_output import SceneOutput
        with self.assertRaisesRegex(ValueError, "ZIP directory"):
            BufferReader(b"PK").read(1 << 30)
        with tempfile.TemporaryDirectory() as d, patch("scene_output.MAX_GEOMETRY_BYTES", 100):
            target = Path(d)/"car.glb"
            out = SceneOutput()
            out.view(b"123")
            with self.assertRaisesRegex(ValueError, "geometry and textures"):
                out.view(bytes(69))
            self.assertEqual(out.blob, b"123")
            with self.assertRaisesRegex(ValueError, "complete scene"):
                out.write(target)
            self.assertFalse(target.exists())

    def test_sizes_are_checked_before_allocation(self):
        for size in (512*MIB-1, 512*MIB, 512*MIB+1, 1024*MIB+1):
            check_size(size, "resource", 12*MIB)
        with self.assertRaises(ValueError):
            check_size(MEMBER+1, "resource")
        with self.assertRaisesRegex(ValueError, "excessively"):
            inflate(b"\0"*32, 513*MIB, "resource")
        for size in (15, 17):
            with self.assertRaises(ValueError):
                inflate(zlib.compress(bytes(16), wbits=-15), size, "resource")
        with self.assertRaises(ValueError):
            inflate(zlib.compress(bytes(16), wbits=-15)[:-1], 16, "resource")

    def test_spill_cancel_nested_archives_and_dictionary_pairs(self):
        with tempfile.TemporaryDirectory() as d, operation(folder=d), \
                patch("gta5_stream.memory_limit",return_value=1024):
            path = Path(d)/"input.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for edition in (False, True):
                    archive.writestr(str(edition)+".ytd",dictionary(edition))
                archive.writestr("unused.yft",bytes(2048))
            items = discover(path)
            for name in ("true.ytd","false.ytd"):
                r = Resource(items["input.zip/"+name], (13,5))
                self.assertIsInstance(r.data, mmap.mmap)
                self.assertEqual(r.text(296),"Trim")
                r.data.close()
            items["input.zip/unused.yft"].close()
            with operation(folder=d, cancelled=lambda: True), self.assertRaises(CancelledError):
                read_stream(io.BytesIO(bytes(2048)),2048,"input")
            self.assertEqual(list(Path(d).iterdir()),[path])

    def test_real_deflate_boundaries_in_both_editions(self):
        # The graphics page run ends just below, exactly on or just above
        # 512 MiB. The last case also exercises 64-bit mapped offsets.
        from gta5_records import Dictionaries
        import shutil
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for system, graphics, expected, enhanced in (
                    (1<<17, (127<<17)|9, 508*MIB+8192,False),
                    ((1<<17)|9, (127<<17)|9, 512*MIB,True),
                    (1<<17, (1<<4)|12, 512*MIB+8192,False),
                    (1<<17, (1<<4)|13, 1024*MIB+8192,True)):
                if shutil.disk_usage(root).free < expected+256*MIB:
                    self.skipTest("Insufficient temporary disk space for the next mapped fixture")
                self.assertEqual(page_bytes(system)+page_bytes(graphics), expected)
                packed=dictionary(enhanced)
                first=zlib.decompress(packed[16:],-15)
                encoder=zlib.compressobj(1,wbits=-15)
                stream=io.BytesIO()
                stream.write(packed[:8]+struct.pack("<II",system,graphics))
                stream.write(encoder.compress(first))
                padding=bytes(MIB)
                for i in range(len(first),expected,MIB):
                    stream.write(encoder.compress(padding[:min(MIB,expected-i)]))
                stream.write(encoder.flush())
                with self.subTest(expected=expected), operation(folder=root):
                    r=Resource(stream.getvalue(),(13,5))
                    try:
                        self.assertEqual(len(r.data),expected)
                        self.assertIsInstance(r.data,mmap.mmap)
                        textures=Dictionaries(root)
                        textures.collect(r,0,"dictionary.ytd")
                        self.assertIn("trim",textures.files)
                        (root/textures.files["trim"]).unlink()
                    finally:
                        r.data.close()
