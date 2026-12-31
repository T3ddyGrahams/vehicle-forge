"""Linear HDR, compressed EXR blocks and bounded viewport inputs."""
import io
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import numpy as np

from preview_environment import local_map
from preview_irradiance import coefficients


def attr(key, kind, value):
    return key + b"\0" + kind + b"\0" + struct.pack("<I", len(value)) + value


def exr(image, compression=3, *, zip_limit=None, dtype="<f2"):
    h, w = image.shape[:2]
    n = 16 if compression == 3 else 1
    stream = io.BytesIO()
    stream.write(struct.pack("<II", 20000630, 2))
    seq = (b"B",b"G",b"R")
    channels = b"".join(k+b"\0"+struct.pack("<iB3xii", 1 if dtype=="<f2" else 2,0,1,1) for k in seq)+b"\0"
    stream.write(attr(b"channels", b"chlist", channels))
    stream.write(attr(b"compression", b"compression", bytes([compression])))
    bounds=struct.pack("<4i",2,-8,w+1,h-9)
    for k in (b"dataWindow",b"displayWindow"):
        stream.write(attr(k,b"box2i",bounds))
    stream.write(attr(b"lineOrder",b"lineOrder",b"\0"))
    for k in (b"pixelAspectRatio",b"screenWindowWidth"):
        stream.write(attr(k,b"float",struct.pack("<f",1.)))
    stream.write(attr(b"screenWindowCenter",b"v2f",struct.pack("<ff",0.,0.)))
    stream.write(b"\0")
    start = stream.tell()
    offsets = []
    stream.write(b"\0"*(8*((h+n-1)//n)))
    for y in range(0,h,n):
        offsets.append(stream.tell())
        raw = image[y:y+n,:,::-1].transpose(0,2,1).astype(dtype).tobytes()
        if compression:
            split = np.frombuffer(raw[::2]+raw[1::2],dtype=np.uint8)
            diff = (np.diff(split.astype("i"))+128).astype("u1")
            coded = zlib.compress(raw[:1]+diff.tobytes())
            if zip_limit is not None:
                coded = zlib.compress(bytes(zip_limit))
            if len(coded)<len(raw):
                raw = coded
        stream.write(struct.pack("<iI",y-8,len(raw)))
        stream.write(raw)
    stream.seek(start)
    stream.write(np.asarray(offsets, dtype="<u8").tobytes())
    return stream.getvalue()


class SkySamples(unittest.TestCase):
    def test_exr_zip_raw_and_scanlines_linear(self):
        image = np.zeros((25,50,3), "f")
        image[:,:,0] = np.arange(25)[:,None]
        image[:,:,1] = 4.
        image[:,:,2] = .25
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"image.exr"
            for fmt in ("<f2","<f4"):
                for compression in (0,2,3):
                    path.write_bytes(exr(image,compression,dtype=fmt))
                    np.testing.assert_array_equal(local_map(path),image)

    def test_invalid_images_are_rejected(self):
        image = np.ones((24,48,3), "f")
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"image.exr"
            for data in (exr(image,4),exr(image)[:-1],exr(image,zip_limit=16000),
                         exr(image*np.inf),b"bad",exr(image)[:50]):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    local_map(path)

    def test_diffuse_probe_tracks_radiance_and_direction(self):
        rgb = np.asarray([.25,.5,2.])
        sky = np.ones((64,128,3))*rgb
        bands = coefficients(sky)
        np.testing.assert_allclose(bands[0],rgb)
        np.testing.assert_allclose(bands[1:],0,atol=.0002)
        sky[32:]=0
        up=coefficients(sky)
        self.assertTrue(np.all(up[2]>0))
        np.testing.assert_allclose(up[0],rgb*.5)


if __name__=="__main__":
    unittest.main()
