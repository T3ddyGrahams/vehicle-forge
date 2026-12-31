"""Bounded linear scanline input for the viewport's latitude-longitude maps.

Implements the OpenEXR single-part scan line layout using struct and zlib.
Only RGB half/float, full-resolution channels and raw, ZIP or ZIPS chunks.
No deep/tiled files, subsampling, multipart or colour transform guessing.
"""
from io import BytesIO
import struct
import zlib

import numpy as np


def take(file, length):
    data = file.read(length)
    if len(data) != length:
        raise ValueError("Incomplete EXR header or scanline.")
    return data


def word(file):
    return int.from_bytes(take(file, 4), "little")


def name(file, limit):
    value = bytearray()
    for _ in range(limit + 1):
        byte = take(file, 1)
        if byte == b"\0":
            return bytes(value)
        value += byte
    raise ValueError("EXR attribute name is too long.")


def header(file):
    if word(file) != 20000630:
        raise ValueError("Select an OpenEXR image.")
    version = word(file)
    if version not in (2, 0x402):
        raise ValueError("Choose a single-part, flat scanline EXR.")
    limit = 255 if version & 0x400 else 31
    fields = {}
    while key := name(file, limit):
        kind = name(file, limit)
        count = word(file)
        if key in fields or file.tell() + count > 2**20 or len(fields) >= 512:
            raise ValueError("Unsupported EXR header.")
        fields[key] = (kind, take(file, count))

    def attr(key, kind, size=None):
        actual, value = fields.get(key, (None, b""))
        if actual != kind or (size is not None and len(value) != size):
            raise ValueError("EXR requires valid channels, data window and compression.")
        return value

    compression = attr(b"compression", b"compression", 1)[0]
    if compression not in (0, 2, 3):
        raise ValueError("Choose RGB EXR with ZIP, ZIPS or no compression.")
    x0, y0, x1, y1 = struct.unpack("<4i", attr(b"dataWindow", b"box2i", 16))
    width, height = x1 - x0 + 1, y1 - y0 + 1
    if not (1 <= width <= 16384 and 1 <= height <= 8192 and width*height <= 34000000):
        raise ValueError("Choose an EXR of up to 34 megapixels.")
    if b"chromaticities" in fields:
        primaries = struct.unpack("<8f", attr(b"chromaticities", b"chromaticities", 32))
        if not np.allclose(primaries, (.64,.33,.30,.60,.15,.06,.3127,.329), atol=.001):
            raise ValueError("Convert the environment to linear sRGB / Rec. 709 before import.")
    data = BytesIO(attr(b"channels", b"chlist"))
    channels = {}
    while channel := name(data, limit):
        fmt, _, xs, ys = struct.unpack("<iB3xii", take(data, 16))
        if channel in channels or len(channels) >= 8 or xs != 1 or ys != 1 or fmt not in (1, 2):
            raise ValueError("Choose full-resolution half or float EXR channels.")
        channels[channel] = np.dtype("<f2" if fmt == 1 else "<f4")
    if data.read(1) or not {b"R", b"G", b"B"} <= channels.keys():
        raise ValueError("The EXR must contain full R, G and B channels.")
    return width, height, y0, compression, channels


def expand(data, size):
    decoder = zlib.decompressobj()
    try:
        block = decoder.decompress(data, size + 1)
    except zlib.error as exc:
        raise ValueError("Invalid EXR ZIP block.") from exc
    if len(block) != size or not decoder.eof or decoder.unused_data:
        raise ValueError("Unexpected EXR scanline size.")
    code = np.frombuffer(block, dtype=np.uint8).copy()
    code[1:] -= np.uint8(128)
    np.cumsum(code, dtype=np.uint8, out=code)
    out = np.empty_like(code)
    out[::2], out[1::2] = code[:(size+1)//2], code[(size+1)//2:]
    return out


def read_exr(path):
    with path.open("rb") as file:
        w, h, first, compression, channels = header(file)
        if w != 6*h and abs(w - 2*h) > 2:
            raise ValueError("Choose a 2:1 panorama or a 6:1 cube strip.")
        if w == 6*h and h > 1024:
            raise ValueError("Choose an EXR cube strip up to 1024 pixels per face.")
        rows = 16 if compression == 3 else 1
        blocks = (h + rows - 1) // rows
        channels = sorted(channels.items())
        stride = sum(t.itemsize for _, t in channels) * w
        if stride*h > 512*1024**2:
            raise ValueError("Choose a smaller EXR or remove auxiliary channels.")
        offsets = np.frombuffer(take(file, blocks * 8), "<u8")
        start, end = file.tell(), file.seek(0, 2)
        step = max(1, (w+4095)//4096)
        if w == h*6:
            step = 2 if h > 512 and h%2 == 0 else 1
        result = np.empty(((h+step-1)//step, (w+step-1)//step, 3), "f")
        for index, offset in enumerate(offsets):
            if not start <= int(offset) <= end-8:
                raise ValueError("Invalid EXR scanline offset.")
            file.seek(int(offset))
            y, stored = struct.unpack("<iI", take(file, 8))
            y -= first
            n = min(rows, h-y)
            if y != index * rows or not 0 < stored <= n*stride:
                raise ValueError("Invalid EXR block or scanline order.")
            block = take(file, stored)
            if stored != n*stride:
                if not compression:
                    raise ValueError("Incomplete EXR channel.")
                block = expand(block, n*stride)
            # Planar channels within each row. Skip alpha and auxiliary data.
            base = 0
            for key, dtype in channels:
                if key in (b"R", b"G", b"B"):
                    plane = np.ndarray((n,w), dtype, block, offset=base, strides=(stride, dtype.itemsize))
                    result[(y+step-1)//step:(y+n+step-1)//step,:,b"RGB".index(key)] = plane[(-y)%step::step,::step]
                base += dtype.itemsize*w
        if not np.isfinite(result).all():
            raise ValueError("EXR pixels contain infinite or undefined values.")
        return np.clip(result, 0., 60000., out=result)
