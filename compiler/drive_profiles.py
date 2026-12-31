"""Title-scoped discovery of compatible native car handling dependencies.

Structural data, handling and sound have independent identities. Keep the
unmodified catalogue and archive members in the user's own game directory.
"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import struct
from types import MappingProxyType

from late_vehicle_package import directory, hash32, system, u
import title_data


# Authenticated compressed vehicle metadata extent for build 1.0.2.1. Member
# offsets, identities and sizes are discovered, never inferred from neighbours.
EXTENT = (154000000, 49000000, "1a3902875d0279924867be5a1e905159a3f1b9619f8004c4ea0b2111421f5e8a")
SINGLE = ((257,1056), (0xb027d799,32), (259,14880), (7,8), (0xd25ffb01,184))
# Only complete, measured sets of the same linked record are accepted.
LAYOUTS = {SINGLE[:2]+((259,SINGLE[2][1]*count),)+SINGLE[3:]: count for count in (1,2,4)}
SUSPENSION_COUNTS = frozenset((1,2,3))
BASE = frozenset((65,86,93,96,111))
OPTIONAL = frozenset((9,20,21,31,45,51,58,63,71,76,77,78,81,104,112))
ROAD = frozenset((*range(8),9,12,17,18,20,29))
DRIVE_CLASSES = ROAD | {10,11,19,28}
MAPS = {76: ((23,976), (25,1808)), 77: ((38,1040), (40,1296))}
# Component fields used below have a specific type and byte offset.
MEASUREMENTS = {
    65: (("fMass",8),), 86: (("fSteeringLock",8), ("fDriveBias",96), ("fBrakeForce",180)),
    93: (("fEngineInertia",24),), 105: (("fSuspensionRaise",156),)
}
# Indirect read-only arrays. Suspension axles additionally need private copies.
ARRAYS = {31: ((8,56,4),), 76: ((56,56,4),(72,56,4),(88,56,4)),
          78: ((16,46,4),(32,46,4),(48,46,4),(64,46,4),(128,92,64)),
          81: ((296,56,4),(360,56,4),(440,94,256)),
          93: ((200,88,8),), 96: ((8,105,240),), 111: ((184,16,4),(200,16,4),(224,11,4))}


@dataclass(frozen=True)
class Stream:
    offset: int
    stored: int
    size: int
    sha256: str


@dataclass(frozen=True)
class Profile:
    name: str
    category: int
    mass: float
    steering: float
    bias: float
    brake: float
    inertia: float
    ratios: int
    components: tuple
    member: Stream


def entries(body, *, private=False):
    """Validate all owner, group, slot and 0x103 links before selecting a payload."""
    tables = directory(body)
    layout = tuple((kind, n) for kind, n, _ in tables)
    if layout not in LAYOUTS:
        raise ValueError("Unsupported linked handling map or owner count")
    start = system(tables[0][2])
    if (start != 96 + tables[2][1] or system(tables[2][2]) != 96
            or system(u("Q", body, 56)) != start + 1248):
        raise ValueError("Unexpected handling map layout")
    owner = system(tables[1][2])
    count = 1 if private else LAYOUTS[layout]
    if struct.unpack_from("<IIQ", body, owner+16) != (2, count, 1):
        raise ValueError("Unexpected handling map count or link")
    occupied, links = {}, set()
    for group in range(2):
        at = start + group*528
        for i in range(16):
            control = body[at+i]
            slot = at+16+i*32
            if control == 128 and not any(body[slot:slot+32]):
                continue
            key, pad, kind, size, ref, active, end = struct.unpack_from("<IIIIQII", body, slot)
            if (not key or (key>>7)&1 != group or control != key&127
                    or (pad, kind, size, end) != (0, 2, 6, 0) or active not in (0, 1)
                    or ref & 0xfffff != 3 or (ref>>20) % 14880 or ref>>20 >= tables[2][1]
                    or ref in links or key in occupied):
                raise ValueError("Invalid handling owner, bucket or value link")
            links.add(ref)
            occupied[key] = (slot, active)
    if len(occupied) != count:
        raise ValueError("Inconsistent handling map population")
    return occupied


def selected_slot(body, key, *, private=False):
    match = entries(body, private=private).get(key)
    if match is None or match[1] != 1:
        raise ValueError("No active handling link matches the original vehicle owner")
    return match[0]


def single_entry(body):
    occupied = entries(body)
    if len(occupied) != 1 or not next(iter(occupied.values()))[1]:
        raise ValueError("Expected one native handling owner")
    return next(iter(occupied))


@lru_cache(maxsize=1)
def original_keys():
    import mmh3
    from donor_sources import identities
    models = identities()
    by_owner = {mmh3.hash64(name.encode("ascii"), signed=False)[0]: hash32(name) for name in models}
    if len(by_owner) != len(models) or len(set(by_owner.values())) != len(models):
        raise ValueError("Ambiguous native handling identities")
    return MappingProxyType(by_owner)


def members(archive):
    offset, count, digest = EXTENT
    with archive.open("rb") as src:
        src.seek(offset)
        chunk = src.read(count)
    if len(chunk)!=count or hashlib.sha256(chunk).hexdigest()!=digest:
        raise ValueError("Incompatible original handling metadata. Verify the selected game files.")
    found = {}
    for at, size, body in title_data.resource_entries(chunk,limit=65536):
        if len(body)<14976:
            continue
        try:
            tables = directory(body)
            if tuple((kind,n) for kind,n,_ in tables) not in LAYOUTS:
                continue
            owner = u("Q", body, system(tables[1][2])+8)
            key = original_keys().get(owner)
            if key is None:
                continue
            selected_slot(body, key)
        except ValueError:
            continue
        stream = Stream(offset+at,size,len(body),hashlib.sha256(body).hexdigest())
        found[key] = stream if key not in found else None
    return found


def sizes(stock):
    """Verify type references, extents and measured fields before any copy."""
    schema = {t:(stride,fields) for t,stride,fields in title_data.schema(stock)}
    result = {}
    for pool in BASE | OPTIONAL | {79,105}:
        kind,length = struct.unpack_from("<2I",stock,8+16*(pool-1))
        stride,fields = schema.get(kind,(0,()))
        if not stride or length%stride:
            raise ValueError(f"Unknown handling component layout in pool {pool}")
        for name,offset in MEASUREMENTS.get(pool,()):
            if (hash32(name),offset,0x21,0) not in fields:
                raise ValueError(f"Unexpected {name} field in handling pool {pool}")
        result[pool] = stride
    return result


def _maps(blocks, pool, rec):
    for i, (target, stride) in enumerate(MAPS.get(pool, ())):
        groups, used, ref = struct.unpack_from("<IIQ", rec, 8+i*16)
        start = ref >> 20
        if (not groups or groups & (groups-1) or used > groups*16 or ref & 0xfffff != target
                or start % stride or start + groups*stride > len(blocks[target])):
            raise ValueError(f"Invalid handling map extent in component {pool}")
        actual = sum(x != 128 for at in range(start, start + groups*stride, stride)
                     for x in blocks[target][at:at+16])
        if actual != used:
            raise ValueError(f"Incorrect handling map population in component {pool}")


def components(blocks, root, strides):
    n,used,child = struct.unpack_from("<IIQ",root,16)
    start = child>>20
    if (n!=used or not len(BASE)<=n<=len(BASE)+len(OPTIONAL) or child&0xfffff!=7 or
            start%8 or start+8*n>len(blocks[7])):
        raise ValueError("Unsupported donor handling children")
    result = {}
    for ref in struct.unpack_from(f"<{n}Q",blocks[7],start):
        pool,off = ref&0xfffff,ref>>20
        if pool in result or pool not in BASE | OPTIONAL:
            raise ValueError(f"Unsupported or duplicate handling component {pool}")
        stride = strides[pool]
        if off%stride or off+stride>len(blocks[pool]):
            raise ValueError("Invalid handling component extent")
        rec = blocks[pool][off:off+stride]
        _maps(blocks,pool,rec)
        if pool==76:
            cap,count,ptr = struct.unpack_from("<IIQ",rec,40)
            if (not count or count>cap or ptr&0xfffff!=56 or (ptr>>20)%4
                    or (ptr>>20)+4*cap>len(blocks[56])):
                raise ValueError("Invalid secondary handling array")
        for field,target,step in ARRAYS.get(pool,()):
            ptr,count,capacity = struct.unpack_from("<QHH",rec,field)
            if not (ptr or count or capacity) and pool!=96:
                continue
            if (ptr&0xfffff!=target or count>capacity or (ptr>>20)%step
                    or (ptr>>20)+capacity*step>len(blocks[target])):
                raise ValueError(f"Invalid handling array in component {pool}")
            # Some originals have a single suspension table shared by both
            # ends. Never infer the actual wheel/socket count from this field.
            if pool==96 and (capacity!=count or count not in SUSPENSION_COUNTS):
                raise ValueError("Unsupported suspension profile count")
        result[pool] = rec
    if not BASE<=result.keys():
        raise ValueError("Incomplete car handling component layout")
    return result


def discover(archive, stock):
    import handling_catalog
    if hashlib.sha256(stock).hexdigest()!=handling_catalog.STOCK:
        raise ValueError("Unsupported native handling catalogue")
    blocks = handling_catalog.split(stock)
    strides = sizes(stock)
    assets = members(archive)
    keys = [u("I",blocks[79],i+8) for i in range(0,len(blocks[79]),strides[79])]
    counts = Counter(keys)
    profiles, failures = {}, {}
    for name,(original,row) in title_data.vehicles(archive).items():
        key = u("I",row,172)
        category = u("I",row,568)
        try:
            if category not in DRIVE_CLASSES:
                raise ValueError("Non-road handling class")
            if key!=hash32(name) or counts[key]!=1:
                raise ValueError("Shared, missing or ambiguous handling identity")
            if not assets.get(key):
                raise ValueError("No unique active handling link for this owner")
            start = keys.index(key)*strides[79]
            items = components(blocks,blocks[79][start:start+strides[79]],strides)
            mass = u("f",items[65],8)
            lock,bias,brake = [u("f",items[86],i) for i in (8,96,180)]
            inertia = u("f",items[93],24)
            gears = u("H",items[111],192)
            if (not all(math.isfinite(x) and x>0 for x in (mass,lock,brake,inertia))
                    or not 0<=bias<=1 or not gears):
                raise ValueError("Invalid native drive coefficients")
            profiles[name] = Profile(name,category,mass,lock,bias,brake,inertia,gears,
                                     tuple(sorted(items)),assets[key])
        except ValueError as exc:
            failures[name] = str(exc)
    return MappingProxyType(profiles), MappingProxyType(failures)


@lru_cache(maxsize=3)
def _load(archive, stamp, data, data_stamp):
    import handling_catalog
    result = discover(archive,handling_catalog.original(data))
    if title_data.stamp(archive)[1]!=stamp or title_data.stamp(data)[1]!=data_stamp:
        raise ValueError("Game resources changed during handling discovery")
    return result


def catalogue(archive=None):
    if archive is None:
        archive = title_data.current_archive()
    return _load(*title_data.stamp(archive), *title_data.stamp(Path(archive).with_name("data.rpf")))


def require(profile, archive=None):
    if not isinstance(profile,str) or not profile.isascii() or not profile.isidentifier():
        raise ValueError("Invalid native handling selection")
    eligible,excluded = catalogue(archive)
    if profile not in eligible:
        raise ValueError(f"{profile}: "+excluded.get(profile,"Unknown native handling selection"))
    return eligible[profile]


def choice(row, donor, *, manifest=False):
    key, private = (("handlingProfile","privateHandlingInfo") if manifest
                    else ("handling_profile","private_handling_info"))
    if key not in row:
        return donor
    selected = row[key]
    if (row.get(private) is not True or not isinstance(selected,str) or not selected.isascii()
            or not selected.isidentifier() or len(selected)>64):
        raise ValueError("An independent handling selection requires a valid private profile")
    return selected
