"""Sample the game's own primary paint choices without importing a colour list."""
from functools import lru_cache
from statistics import median
import struct

from late_vehicle_package import address, directory, hash32, system


def _colour(rgb):
    if (not isinstance(rgb,(list,tuple)) or len(rgb)!=3
            or not all(type(c) is int and 0<=c<=255 for c in rgb)):
        raise ValueError("Invalid vehicle paint colour")
    return tuple(rgb)


def distance(a,b):
    # Work in sRGB for comparable dark and light swatches. Preserve hue when
    # the chosen paint is more saturated than the available factory samples.
    # Estimate hue in the plane orthogonal to the grey axis. When one
    # swatch is nearly neutral the direction carries little information.
    from math import dist, sqrt
    x = tuple(c - sum(a)/3 for c in a)
    y = tuple(c - sum(b)/3 for c in b)
    p,q = (sqrt(sum(c*c for c in v)) for v in (x,y))
    cosine = sum(u*v for u,v in zip(x,y))/(p*q) if p*q else 0
    return dist(a,b)**2 + (2*(p-q))**2 + (10*min(p,q))**2*(1-cosine)


@lru_cache(maxsize=1)
def swatches(stock):
    """The caller has already checked the complete original startup digest.

    No positional assumption about the paint item's index in a model kit.
    Build a typed set from the factory option groups and learn their typical
    linear body colours from the matching fixed appearances. Exclude ambiguous
    aliases, uninitialised colours and appearances with multiple primaries.
    """
    from native_materials import srgb
    from startup_family import component_choices
    t=directory(stock)
    groups=component_choices(stock,t)
    key=hash32("paint1_colour")
    ids=groups.get(key,set())-{0,hash32("null")}
    for k,options in groups.items():
        if k!=key:
            ids.difference_update(options)
    samples={k:[] for k in ids}
    for kind,length,p in t:
        if kind!=0x51019114:
            continue
        if length%144:
            raise ValueError("Incomplete vehicle appearance record")
        start=system(p)
        for offset in range(start,start+length,144):
            cap,n,items=struct.unpack_from("<IIQ",stock,offset+32)
            if not n or stock[offset+107]!=255:
                continue
            tag,pos=address(items,t,cap*4)
            if tag!=0x4a or n>cap:
                raise ValueError("Invalid vehicle appearance choices")
            linked=ids.intersection(struct.unpack_from(f"<{n}I",stock,pos))
            if len(linked)==1:
                samples[next(iter(linked))].append(stock[offset+104:offset+107])
    return frozenset(ids),tuple((item,tuple(srgb(median(ch)/255) for ch in zip(*palette)))
                                for item,palette in sorted(samples.items()) if palette)


def select(keys, requested, palette):
    """Replace only a proven primary paint item. Never guess a body or trim slot."""
    rgb=_colour(requested)
    known,samples=palette
    indexes=[i for i,k in enumerate(keys) if k in known]
    if len(indexes)!=1 or not samples:
        return None
    index=indexes[0]
    key,estimate=min(samples,key=lambda item:(distance(rgb,item[1]),item[0]))
    keys[index]=key
    return list(estimate)
