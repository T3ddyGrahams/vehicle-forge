"""Use the native component type of each wheel part, including fixed presets.

The three shared resources are peers of the title vehicle catalogue. These
1.0.2.1 stream descriptors carry no geometry or player-specific data.
"""
from functools import lru_cache
import struct
import zlib

from late_vehicle_package import directory, hash32, system
from resource_packer import ResourcePacker
from title_data import stamp

PART = 0x0caef606
WHEEL_GROUPS = {hash32(family + suffix):family for family in
                ("rims","tyres","brakediscs","calipers") for suffix in ("","_rear","_front")}
COMPLETE = hash32("wheels")
SHARED = (
    (155140112,127303,458752,"9c4fe3981db43ba8e656fddb73a5f5709c9e48d86adc3ab34b9efe4652f40fd8"),
    (145870864,5097,9856,"f0fd0ff2a191a7a99bd50f21aad9bcbecc56a60d6e4522b2daa99b8dd6dfc451"),
    (145924112,20006,23792,"0c5d476f97879edfbefec1db82261a8f253f0d6346483255eb85eb5216c8a1d8"),
)


def parts(body, table):
    for kind, length, ptr in table:
        if kind != PART:
            continue
        start = system(ptr)
        if length%72 or start+length>len(body):
            raise ValueError("Invalid vehicle component records")
        for offset in range(start,start+length,72):
            key,group = struct.unpack_from("<II",body,offset+8)
            if group in WHEEL_GROUPS or group==COMPLETE:
                yield key,group


@lru_cache(maxsize=3)
def _shared(source):
    archive = source[0]
    records = []
    for offset,stored,decoded,digest in SHARED:
        spec = dict(streams=[dict(offset=offset,stored=stored,decoded=decoded,sha256=digest)])
        try:
            _, (data,) = ResourcePacker.extract_streams(archive, spec)
        except (zlib.error, ValueError) as exc:
            raise ValueError("Unsupported or damaged native wheel parts catalogue") from exc
        records.extend(parts(data,directory(data)))
    if stamp(archive)!=source:
        raise ValueError("Vehicle component archive changed during inspection")
    return tuple(records)


def verified_parts(archive, stock, table):
    if not archive:
        raise ValueError("Prepare original wheel component resources before importing wheels")
    return _shared(stamp(archive))+tuple(parts(stock,table))


def wheel_choices(groups, records=()):
    """Classify by actual type, never by position in a preset or a guessed filename."""
    families = {key:set() for key in WHEEL_GROUPS.values()}
    reserved = set(groups.get(COMPLETE,()))
    for group, family in WHEEL_GROUPS.items():
        families[family].update(groups.get(group, ()))
    for key, group in records:
        if group==COMPLETE:
            reserved.add(key)
        else:
            families[WHEEL_GROUPS[group]].add(key)
    null = hash32("null")
    others = set().union(*(v for k,v in groups.items() if k not in WHEEL_GROUPS))
    others.discard(null)
    for selections in families.values():
        selections.discard(null)
        if selections & (others | reserved):
            raise ValueError("Ambiguous native wheel component choices")
        others.update(selections)
    families["complete"] = reserved - {null}
    return families


def separable(installed, families):
    return (families["complete"].isdisjoint(installed)
            and all(families[key].intersection(installed) for key in ("rims","tyres")))
