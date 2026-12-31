"""Native optical areas for rigid, electrically switched light surfaces.

A supported skeleton property list pairs joint indices with positive areas.
Measure the final rigid switch mesh across the LODs in this fragment. This
does not estimate radiance, create a circuit, or prove that a lamp is visible.
"""
from collections.abc import Mapping
from typing import NamedTuple
import math
import struct

import numpy as np

from meshlet_buffer import decode_triangles
from panels import word
from position_buffer import decode_positions
from reference_fragment import PHYSICAL, VIRTUAL, append
from signal_lamps import FAMILY

# The native two-array property layout. The item at +100 is opaque and private.
_JOINTS = 0xdb82b1cc
_AREAS = 0xfae1878f
_START = 184
_LED = int(FAMILY,16)


class _Properties(NamedTuple):
    skeleton: int
    start: int
    values: dict


def _require(test, why):
    if not test:
        raise ValueError("Invalid native lamp areas: " + why)


def _properties(f):
    v = f.v
    sk = f.ptr(f.draw+24)
    _require(sk+110 <= len(v), "short skeleton")
    if not word(v,sk+80,"Q"):
        return None
    q = f.ptr(sk+80)
    _require(q%8==0 and q+_START<=len(v), "short property header")
    h = struct.unpack_from("<46I",v,q)
    count = h[34]
    n = word(v,sk+108)
    end = q+_START+8*count
    _require(0<count<=n and end<=len(v), "bad array dimensions")
    _require(h[:10]==(0,0,0,0,0,0,1,1,8,0) and h[10:22]==(0,0,0,0,0,0,1,0,2,2,40,0)
             and f.ptr(q+88)==q and h[24]==0xffff0001 and h[26:30]==(_JOINTS,0,0,0)
             and h[30:38]==(_JOINTS,0xffff0018,0,0,count,count,40,0)
             and h[38:]==(_AREAS,0xffff0017,0,0,count,count,8+4*count,0),
             "unknown property layout or self link")
    joints = struct.unpack_from(f"<{count}I",v,q+_START)
    data = struct.unpack_from(f"<{count}f",v,q+_START+4*count)
    _require(len(set(joints))==count and max(joints)<n, "ambiguous or invalid joint")
    _require(all(math.isfinite(x) and x>0 for x in data), "non-positive or non-finite area")
    return _Properties(sk,q,dict(zip(joints,data)))


def read(fragment):
    """Read the active table in its original order, including unmapped entries."""
    properties = _properties(fragment)
    return properties.values if properties is not None else {}


def _targets(f, bindings):
    """Resolve switch decisions using primary electrical names, never old aliases."""
    if isinstance(bindings,Mapping):
        bindings = [row.get("contact") or row.get("joint") for row in bindings.values()
                    if isinstance(row,Mapping) and row.get("mode")=="switch"]
    v = f.v
    sk = f.ptr(f.draw+24)
    n = word(v,sk+108)
    selected, wanted = set(), set()
    for item in bindings:
        if isinstance(item,str):
            wanted.add(item)
        elif type(item) is int and 0<=item<n:
            selected.add(item)
    if wanted:
        desc = f.ptr(sk+40)
        _require(desc+80*n<=len(v), "short joint descriptors")
        matches = {}
        for i in range(n):
            pos = f.ptr(desc+80*i+48)
            end = v.find(b"\0",pos,pos+128)
            _require(end>pos, "invalid joint string")
            name = bytes(v[pos:end]).decode("ascii")
            if name in wanted:
                _require(name not in matches, "ambiguous joint name")
                matches[name] = i
        selected.update(matches.values())
    return selected


def _sections(f):
    """Visit only native switching materials, leaving glass and trim alone."""
    v = f.v
    group = f.ptr(f.draw+16)
    shaders = f.ptr(group+16)
    size = word(v,group+24)
    _require(shaders+8*size<=len(v), "short material table")
    leds = {i for i in range(size) if word(v,f.ptr(shaders+8*i),"I")==_LED}
    if not leds:
        return
    seen = set()
    for lod in range(4):
        field = f.draw+80+8*lod
        if not word(v,field,"Q"):
            continue
        level = f.ptr(field)
        models = f.ptr(level)
        for i in range(word(v,level+8)):
            model = f.ptr(models+8*i)
            slots = f.ptr(model+32)
            geometries = f.ptr(model+8)
            count = word(v,model+16)
            _require(slots+count*2<=len(v) and geometries+count*8<=len(v), "short section table")
            for j in range(count):
                slot = word(v,slots+2*j)
                _require(slot<size, "unknown material")
                if slot in leds:
                    geom = f.ptr(geometries+8*j)
                    _require(geom not in seen, "duplicate signal section")
                    seen.add(geom)
                    yield geom


def _stream(f, buffer):
    start = word(f.v,buffer+24,"Q")-PHYSICAL
    length = word(f.v,buffer+8,"I")*4
    _require(0<=start and 0<length<=len(f.p)-start, "bad GPU section")
    return start,length


def _measure(f, selected, *, optical=()):
    if not selected:
        return {}
    v = f.v
    result = {}
    for g in _sections(f):
        vb = f.ptr(g+8)
        decl = f.ptr(vb+64)
        _require(decl+320<=len(v), "short signal declaration")
        count = word(v,decl+312,"Q") >> 10
        start,length = _stream(f,vb)
        joint = word(v,decl+4*20,"I")
        width = v[decl+208+20]
        _require(width in (1,2) and count and 128<=joint<=length-width*count, "unsupported signal binding")
        ids = np.frombuffer(f.p,"u1" if width==1 else "<u2",count,start+joint)
        i = int(ids[0])
        _require(bool((ids==i).all()), "signal section has several owners")
        if i not in selected:
            continue
        offset,size = _stream(f,f.ptr(f.ptr(g+64)))
        triangles = decode_triangles(memoryview(f.p)[offset:offset+size],count)
        points = decode_positions(f.p,start,length,count)[triangles]
        edges = points[:,1:] - points[:,:1]
        vectors = np.cross(edges[:,0],edges[:,1]) * .5
        areas = np.linalg.norm(vectors,axis=1)
        _require(np.isfinite(areas).all(), "non-finite mesh area")
        area = areas.sum()
        if i in optical:
            # Thin switched housings often include recessed sides. Integrate
            # their cosine-weighted flux over the outward half-space. Per
            # triangle this is A*(1+dot(n,axis))/2. With the direction of the
            # summed area vector the expression simplifies as below. Keep
            # both faces of closed shells from cancelling to zero.
            area = (area + np.linalg.norm(vectors.sum(axis=0))) * .5
        result.setdefault(i,[]).append(float(area))
    sums = {}
    for i,parts in result.items():
        total = math.fsum(parts)
        _require(0<total<=np.finfo(np.float32).max, "empty or unrepresentable emission")
        sums[i] = float(np.float32(total))
        _require(sums[i]>0, "area underflow")
    return sums


def measure(fragment, bindings):
    """Sum emitted triangle areas by joint in square metres across active levels."""
    return _measure(fragment,_targets(fragment,bindings))


def _exclusive(v, table):
    """Only the skeleton and the standard self link may own the active data."""
    first = VIRTUAL + table.start
    last = first + _START + 8*len(table.values)
    pointers = np.frombuffer(v,"<u8",len(v)//8)
    hits = np.flatnonzero((pointers>=first)&(pointers<last))*8
    _require(set(hits.tolist())=={table.skeleton+80,table.start+88}, "shared or interior reference")


def update(fragment, bindings, *, missing_only=False, remeasure=()):
    """Update only a compiled private fragment, before finish().

    bindings is a compiler switch map or an iterable of exact joint names/indices.
    Missing tables and unresolved bindings are left alone. All rows unrelated to
    this measurement retain their values, identities and relative ordering.
    Return only changed joints, with previous and measured square metres.
    """
    table = _properties(fragment)
    if table is None:
        return {}
    selected = _targets(fragment,bindings)
    refresh = _targets(fragment,remeasure) if remeasure else set()
    if missing_only:
        selected.difference_update(table.values.keys()-refresh)
    measured = _measure(fragment,selected,optical=refresh)
    changes = {i: (table.values.get(i),area) for i,area in sorted(measured.items())
               if table.values.get(i)!=area}
    if not changes:
        return {}
    v = fragment.v
    _exclusive(v,table)
    q = table.start
    expected = dict(table.values)
    expected.update((i,value) for i,(_,value) in changes.items())
    size = len(expected)
    original = len(v)
    old = bytes(v[q:q+_START+8*len(table.values)])
    try:
        if size==len(table.values):
            # The existing list has precisely the desired ownership.
            for j,i in enumerate(table.values):
                if i in changes:
                    struct.pack_into("<f",v,q+_START+4*(size+j),expected[i])
        else:
            # Keep all old allocations intact. Move both arrays as one property.
            data = bytearray(old[:_START])
            for offset in (136,168):
                struct.pack_into("<II",data,offset,size,size)
            struct.pack_into("<Q",data,176,8+4*size)
            data.extend(struct.pack(f"<{size}I{size}f",*expected,*expected.values()))
            _require(original+len(data)+15<1<<28, "virtual section limit")
            pos = append(v,data)
            fragment.link(pos+88,pos)
            fragment.link(table.skeleton+80,pos)
        _require(list(read(fragment).items())==list(expected.items()), "area readback mismatch")
    except Exception:
        if len(v)>original:
            struct.pack_into("<Q",v,table.skeleton+80,VIRTUAL+q)
            del v[original:]
        else:
            v[q:q+len(old)] = old
        raise
    return changes

def complete(fragment, switches):
    """Give each new switched socket a finite aperture in this fragment.

    Even a live electrical contact produces no light on the surface without
    an area entry. Each tier can carry a different set of rigid LODs. Keep
    donor calibrations except where imported optics have been measured.
    A manual or unmeasured surface sharing that socket protects its calibration.
    """
    if not any(row.get("mode") == "switch" for row in switches.values()):
        return {}
    measured, reserved = set(),set()
    for row in switches.values():
        if row.get("mode")=="switch":
            socket = row.get("contact") or row.get("joint")
            (measured if row.get("measuredOptics") else reserved).add(socket)
    added = update(fragment,switches,missing_only=True,remeasure=measured-reserved)
    return {str(index): area for index, (_, area) in added.items()}
