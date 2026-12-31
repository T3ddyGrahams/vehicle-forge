"""Read the supported Windows RSC7 records of an authorized OPEN vehicle.

Layout references are listed in docs/GTA-V.md. Only a selected fragment and
its texture dictionaries are read. No game installation, keys or subprocess.
"""
import json
import struct
from gta5_stream import TOTAL, inflate, tick, available

import numpy as np


def page_bytes(flags):
    # Four small optional pages followed by five variable-size page runs.
    fields = ((27, 1), (26, 1), (25, 1), (24, 1), (17, 127),
              (11, 63), (7, 15), (5, 3), (4, 1))
    units = sum(((flags >> shift) & mask) << i for i, (shift, mask) in enumerate(fields))
    return units << (9 + (flags & 15))


class Resource:
    def __init__(self, source, versions):
        if len(source) < 16 or source[:4] != b"RSC7":
            raise ValueError("Select an unencrypted RSC7 vehicle resource.")
        version, system, graphics = struct.unpack_from("<III", source, 4)
        if version not in versions:
            raise ValueError("Unsupported resource version. Keep Legacy and Enhanced files separate.")
        self.enhanced = version == versions[1]
        self.system = page_bytes(system)
        size = self.system + page_bytes(graphics)
        if not self.system:
            raise ValueError("Invalid resource page sizes. Missing system data.")
        kind = "texture dictionary" if version in (5,13) else "vehicle fragment"
        self.data = inflate(memoryview(source)[16:], size, kind)
        self.budget = 500_000
        # Repeated references may share a small input but expand repeatedly
        # when converting skinned meshes or reconstructing wheel instances.
        self.indices_left = 24_000_000
        self.vertices_left = 8_000_000

    def span(self, address, length):
        self.budget -= 1
        end = self.system if address < self.system else len(self.data)
        if self.budget < 0 or address < 0 or length < 0 or address + length > end:
            raise ValueError("Invalid or overly complex vehicle resource.")
        return address

    def read(self, address, fmt):
        record = struct.Struct("<"+fmt)
        return record.unpack_from(self.data, self.span(address, record.size))

    def uint(self, address, fmt="I"):
        return self.read(address, fmt)[0]

    def ptr(self, field, *, optional=False):
        value = self.uint(field, "Q")
        if value == 0 and optional:
            return None
        page, offset = divmod(value, 1 << 28)
        if page == 5 and offset < self.system:
            return offset
        if page == 6 and offset < len(self.data) - self.system:
            return self.system + offset
        raise ValueError("Invalid resource reference. Check the vehicle files.")

    def text(self, field):
        pos = self.ptr(field)
        limit = self.system if pos < self.system else len(self.data)
        end = self.data.find(b"\0", pos, min(pos+1024, limit))
        if end < 0:
            raise ValueError("Invalid vehicle name or texture reference.")
        return self.data[pos:end].decode("utf-8", "replace")

    def pointers(self, field, count=None, *, optional=False):
        if count is None:
            count = self.uint(field+8, "H")
        if not count:
            return []
        base = self.span(self.ptr(field), count*8)
        return [self.ptr(base+i*8, optional=optional) for i in range(count)]


# DDS is only an intermediate texture container. Keep source channels intact
# until the converter selects a sampler and its colour space.
LEGACY_FORMATS = {21:87, 22:88, 32:28, 50:61, 28:65, 0x31545844:71, 0x33545844:74,
                  0x35545844:77, 0x31495441:80, 0x32495441:83, 0x20374342:98}
BLOCK = {71:8, 72:8, 74:16, 75:16, 77:16, 78:16, 80:8, 81:8, 83:16, 84:16, 98:16, 99:16}


def texture_header(r, texture):
    if r.enhanced:
        width, height = r.read(texture+24, "HH")
        fmt = r.uint(texture+31, "B")
        field = texture+56
    else:
        width, height = r.read(texture+80, "HH")
        fmt = LEGACY_FORMATS.get(r.uint(texture+88))
        field = texture+112
    return width, height, fmt, field


def better_detail(low, high):
    # A companion can refine the spatial sampling, never the UV layout,
    # channel meaning or colour space. Keep single- and dual-plane maps
    # separate from colour data, especially signed normal channels.
    w, h, fmt, _ = low
    x, y, kind, _ = high
    if not w or not h or x <= w or y <= h or x*h != w*y:
        return False
    if fmt == kind:
        return fmt is not None
    return any(fmt in group and kind in group for group in
               ((28,87,74,77,98), (29,91,75,78,99), (61,80)))


def write_top_level(r, header, destination, remaining):
    width, height, fmt, field = header
    if not width or not height or width*height > 8192**2:
        raise ValueError("Invalid texture dimensions or texture over 64 megapixels.")
    if fmt in BLOCK:
        size = ((width+3)//4)*((height+3)//4)*BLOCK[fmt]
    elif fmt in (28,29,87,88,91,93,61,65):
        size = width*height*(1 if fmt in (61,65) else 4)
    else:
        return 0
    if size > remaining:
        raise ValueError("The selected vehicle has too much texture data.")
    address = r.span(r.ptr(field), size)
    pixels = memoryview(r.data)[address:address+size]
    if fmt in (87,88,91,93,61,65):
        from PIL import Image
        raw = {61:"L",65:"L",87:"BGRA",88:"BGRX",91:"BGRA",93:"BGRX"}[fmt]
        mode = {"L":"L", "BGRA":"RGBA", "BGRX":"RGB"}[raw]
        if width*height*8 > available():
            raise ValueError("Not enough available memory to decode this texture. Close other apps and retry.")
        Image.frombytes(mode, (width,height), pixels, "raw", raw).save(destination, "PNG")
    else:
        with destination.open("xb") as out:
            out.write(b"DDS ")
            pitch = size if fmt in BLOCK else width*4
            out.write(struct.pack("<7I44xII4s20xI16x", 124, 0x81007 if fmt in BLOCK else 0x100f,
                                  height, width, pitch, 0, 1, 32, 4, b"DX10", 0x1000))
            out.write(struct.pack("<5I", fmt, 3, 0, 1, 0))
            out.write(pixels)
    return size


class Dictionaries:
    def __init__(self, folder):
        self.folder = folder
        self.files = {}
        self.sources = {}
        self.remaining = TOTAL
        self.entries_left = 16384
        self.headers = {}

    def collect(self, r, base, resource, *, companion_of=None):
        entries = r.pointers(base+48, optional=True)
        self.entries_left -= len(entries)
        if self.entries_left < 0:
            raise ValueError("Too many texture entries. Select a smaller vehicle library.")
        named = {}
        for tex in entries:
            if tex is not None:
                name = r.text(tex+40).strip().lower()
                if name:
                    named.setdefault(name,[]).append(tex)
        for name, group in named.items():
            tick()
            previous = self.sources.setdefault(name,[])
            old = len(previous)
            previous.extend([resource]*len(group))
            # Never replace embedded data, duplicate keys, an unrelated
            # dictionary or a previously chosen local source.
            if old and (old != 1 or previous[0] != companion_of or len(group) != 1):
                continue
            header = texture_header(r,group[0])
            if old and (name not in self.files or not better_detail(self.headers[name],header)):
                continue
            # Never form a local path from a name embedded in an asset.
            # Write a separate file so a failed read cannot spoil the base.
            filename = "hi-"+self.files[name] if old else f"{len(self.files)}.dds"
            used = write_top_level(r, header, self.folder/filename, self.remaining)
            if used:
                if old:
                    previous.reverse()
                self.headers[name] = header
                self.files[name] = filename
                self.remaining -= used

    def finish(self):
        for filename, records in (("textures.json", self.files), ("textureSources.json", self.sources)):
            (self.folder/filename).write_text(json.dumps(records), encoding="utf-8")


# (dtype, component count) for each declaration code. Preserve colour and
# joint bytes as numbers. The fourth colour byte can select a lamp function.
FIELDS = [("<f2",i) for i in range(1,5)] + [("<f4",i) for i in range(1,5)] + [
    ("u1",4),("u1",4),("<u4",1),("<u2",1),("<u2",2),("u1",2),("<i2",2),("<i2",4)]
CHANNELS = ("Position","BlendWeights","BlendIndices","Normal","Colour0","Colour1",
            "TexCoord0","TexCoord1","TexCoord2","TexCoord3","TexCoord4","TexCoord5","TexCoord6","TexCoord7")
DXGI = {2:7, 6:6, 10:3, 16:5, 24:10, 28:9, 30:8, 34:1}
SEMANTICS = (0,16,20,4,24,25,28,29,30,31,32,33,34,35)


def channels(r, vb):
    if r.enhanced:
        n, stride = r.read(vb+8, "IH")
        start = r.ptr(vb+24)
        layout = r.ptr(vb+56)
        for i, slot in enumerate(SEMANTICS):
            kind = r.uint(layout+260+slot,"B")
            if not kind:
                continue
            if kind not in DXGI:
                raise ValueError(f"Unsupported Enhanced vertex format {kind}.")
            step = r.uint(layout+208+slot,"B") or stride
            yield i, DXGI[kind], n, start+r.uint(layout+4*slot), step
    else:
        n, stride = r.uint(vb+24), r.uint(vb+8,"H")
        start = r.ptr(vb+32, optional=True)
        if start is None:
            start = r.ptr(vb+16)
        mask, types = r.read(r.ptr(vb+48), "I4xQ")
        offset = 0
        for i in range(len(CHANNELS)):
            if mask & (1 << i):
                kind = types >> (4*i) & 15
                dtype, count = FIELDS[kind]
                offset += np.dtype(dtype).itemsize*count
                if offset > stride:
                    raise ValueError("Vertex attributes exceed the declared stride.")
                yield i, kind, n, start+offset-np.dtype(dtype).itemsize*count, stride


def streams(r, geom):
    vb, ib = r.ptr(geom+24), r.ptr(geom+56)
    count = r.uint(ib+8)
    if not r.enhanced:
        count &= 0xffffff
    elif r.uint(ib+12,"H") != 2:
        raise ValueError("Unsupported index width on an Enhanced drawable.")
    r.indices_left -= count
    if not count or count % 3 or count > 6_000_000 or r.indices_left < 0:
        raise ValueError("Invalid triangle list in vehicle geometry.")
    start = r.span(r.ptr(ib+(24 if r.enhanced else 16)), 2*count)
    faces = np.frombuffer(r.data, "<u2", count, start).astype(np.int32).reshape(-1,3)
    result = {}
    for i, kind, n, start, step in channels(r, vb):
        if i == 0:
            r.vertices_left -= n
            if r.vertices_left < 0:
                raise ValueError("Too many vertices in the selected vehicle.")
        dtype, width = FIELDS[kind]
        unit = np.dtype(dtype).itemsize
        if not 0 < n <= 65536 or step < width*unit:
            raise ValueError("Invalid vertex count or spacing.")
        r.span(start, (n-1)*step + width*unit)
        v = np.ndarray((n,width), dtype, r.data, start, (step,unit))
        if kind == 10:
            xyz = (v >> np.array([0,10,20], dtype=np.uint32)) & 1023
            signed = (xyz.astype(np.int32) ^ 512) - 512
            v = np.maximum(-1, signed/511)
        elif kind in (11,12,13):
            v = v / np.iinfo(dtype).max
        wanted = 2 if i >= 6 else 3 if i in (0,3) else 4
        if v.shape[1] < wanted or not np.isfinite(v).all():
            raise ValueError(f"Invalid {CHANNELS[i]} data in vehicle.")
        result[CHANNELS[i]] = v[:,:wanted].astype(np.float32)
    if "Position" not in result or faces.max() >= len(result["Position"]):
        raise ValueError("Invalid mesh vertex reference.")
    if ("BlendWeights" in result) != ("BlendIndices" in result):
        raise ValueError("Incomplete skeleton binding.")
    return result, faces
