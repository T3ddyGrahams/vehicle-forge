"""Native meshlet index encoding for triangle-list geometry.

Adapted from OpenRage's MIT-licensed geometry_encode.rs. See OpenRage-LICENSE.txt.
"""
import math
import operator
import struct


def sphere_fields(points):
    center = [(min(axis) + max(axis)) / 2 for axis in zip(*points)]
    for exponent in range(16):
        step = 2 ** (exponent-4)
        fields = [2048 + math.floor(c / step) for c in center]
        if all(0 <= n < 4096 for n in fields):
            break
    else:
        raise ValueError("meshlet center outside the representable range")
    center = [(n-2048)*step for n in fields]
    radius = max(math.dist(point,center) for point in points)
    if radius > 65504:
        raise ValueError("meshlet radius exceeds half-float range")
    encoded = struct.pack("<e",radius)
    bits = int.from_bytes(encoded,"little") + int(struct.unpack("<e",encoded)[0] < radius)
    x,y,z = fields
    return bits, x | y << 12 | exponent << 28, z


def triangle_word(group,a,b,c):
    return group<<21 | c<<14 | b<<7 | a


def encode_meshlets(positions, indices, *, joint_width=1):
    """Emit the OpenRage original-geometry layout with padded 16-byte boundaries."""
    # The mesh shader addresses slot 8 from the index header, independently
    # of the vertex declaration. Bits 0..16 count meshlets. Bit 17 supplies
    # the byte-address shift (0 for u8, 1 for u16) for our rigid layout.
    if joint_width not in (1, 2):
        raise ValueError("unsupported meshlet joint width")
    header = 0x80000000 | ((joint_width - 1) << 17)
    groups = []
    remap, triangles = {}, []
    if not len(indices) or len(indices) % 3:
        raise ValueError("incomplete triangle list")
    for start in range(0,len(indices),3):
        triangle = tuple(operator.index(i) for i in indices[start:start+3])
        if len(set(triangle)) != 3 or any(not 0 <= i < min(len(positions),65536) for i in triangle):
            raise ValueError("degenerate or unaddressable triangle")
        if len(triangles) == 128 or len(remap) + len(set(triangle)-remap.keys()) > 128:
            groups.append((remap,triangles))
            remap, triangles = {}, []
        triangles.append(tuple(remap.setdefault(i,len(remap)) for i in triangle))
    groups.append((remap,triangles))
    entries = sum(len(r) for r,_ in groups)
    if entries > 65535 or len(groups) > 2048:
        raise ValueError("meshlet layout exceeds index field capacity")
    output = bytearray(struct.pack("<III",header | len(groups),len(indices)//3,entries))
    words, vertex_ids = bytearray(),bytearray()
    for group,(remap,triangles) in enumerate(groups):
        if len(words)//4 > 65535:
            raise ValueError("meshlet triangle offset exceeds u16")
        radius,xy,z = sphere_fields([positions[i] for i in remap])
        counts = len(remap)-1 | (len(triangles)-1)<<7
        output.extend(struct.pack("<IHHII",counts | radius<<16,len(vertex_ids)//2,len(words)//4,xy,z))
        for a,b,c in triangles:
            words.extend(struct.pack("<I",triangle_word(group,a,b,c)))
        for i in remap:
            vertex_ids.extend(struct.pack("<H",i))
    output.extend(words)
    output.extend(vertex_ids)
    output.extend(bytes(-len(output)%16))
    return bytes(output)


def decode_triangles(data, count):
    """Recover global triangle IDs from Forge's rigid GPU meshlets."""
    import numpy as np
    if len(data) < 12:
        raise ValueError("Truncated meshlet header")
    header, faces, entries = struct.unpack_from("<III", data)
    groups = header & 0x1ffff
    words = 12 + groups*16
    remap = words + faces*4
    if not (0 < groups <= 2048 and 0 < faces <= groups*128 and
            0 < entries <= 65535 and remap+entries*2 <= len(data)):
        raise ValueError("Invalid meshlet extents")
    start = np.frombuffer(data,"<u2",groups*8,12).reshape(-1,8)
    sizes = ((start[:,0,None] >> [0,7]) & 127)+1
    if (not np.array_equal(start[:,2:4], sizes.cumsum(axis=0)-sizes)
            or tuple(sizes.sum(axis=0)) != (entries, faces)):
        raise ValueError("Invalid meshlet ranges")
    links = np.frombuffer(data,"<u2",entries,remap)
    packed = np.frombuffer(data,"<u4",faces,words)
    group = packed >> 21
    if not np.array_equal(group, np.repeat(np.arange(groups), sizes[:,1])):
        raise ValueError("Invalid meshlet group")
    local = (packed[:,None] >> [0,7,14]) & 127
    if (local >= sizes[group,:1]).any() or links.max() >= count:
        raise ValueError("Invalid meshlet vertex index")
    return links[start[group,2:3]+local]
