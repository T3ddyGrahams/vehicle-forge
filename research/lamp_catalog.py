"""Private native light lists for the verified merged vehicle schema.

The group owns an array of 64-byte records. The first three vectors are
position, direction and up, with X replicated in W. The last 16 bytes select
native behavior. Only direct optical comparisons can establish colour. An
unmeasured identifier is never evidence for a particular colour or power.
"""
import struct

import mmh3
import numpy as np

from late_vehicle_package import address, directory, system, u


TYPE = 0x689f5ca3
GROUP = 0x78814510
STRIDE = 64

_MAIN_HEAD = (0x92f4c1ac, 0x2c9f9d62)
MAIN_BEAM_KIND = _MAIN_HEAD[0] | (_MAIN_HEAD[1] << 32)
_AUX_HEAD = (0xe111fc4e, 0xe9e7bce0)
_DAY = (0x084a80d6, 0x7c78402d)
_TAIL = (0xb1cfc52b, 0x4a467c56)
_PLATE = (0x7f549727, 0x7b5e14be)
_TAIL_AUX = (0xb5719b70, 0xbcff8442)
TAIL_KIND = _TAIL[0] | (_TAIL[1] << 32)
TAIL_AUX_KIND = _TAIL_AUX[0] | (_TAIL_AUX[1] << 32)
PLATE_KIND = _PLATE[0] | (_PLATE[1] << 32)
_DAY_FRONT = ("drlight_lf", "drlight_rf")
_DAY_MIDDLE = ("drlight_mf", "drlight_mf1", "drlight_mf2", "drlight_mf3")
_DAY_REAR = ("drlight_lr", "drlight_rr", "drlight_mr", "drlight_mr1")
_TAIL_MIDDLE = ("taillight_m", "taillight_m1", "taillight_m2", "taillight_m3")

# Shared by the flat record locator and typed electrical circuits. Colour
# applies only to the independently switched front pair. The two measured
# variants were compared at identical power, geometry and exposure. Other
# records are valid pose anchors, with no known optical substitution.
_DAY_PRESETS = {
    0x08acb399: (_DAY_FRONT + _DAY_MIDDLE[:2], "white"),
    0x875a01c9: (_DAY_FRONT + _DAY_MIDDLE, None),
    0x20f1cded: (_DAY_FRONT, "warm"),
    0xf10a11a3: (_DAY_FRONT, None),
    0x45466e45: (_DAY_REAR, None),
}
_DAY_ANCHORS = {key:anchors for key,(anchors,_) in _DAY_PRESETS.items()}
DAYTIME_KIND = _DAY[0] | (_DAY[1] << 32)
DAYTIME_FRONT = _DAY_FRONT
DAYTIME_OPTICS = {colour:key for key,(anchors,colour) in _DAY_PRESETS.items()
                  if colour and set(_DAY_FRONT).issubset(anchors)}

# These rear variants start behind the optical anchor along their own axis.
# Only use the measured distance to look up that anchor. Retain the original
# position and both vectors when applying the joint's change of pose.
_TAIL_STANDOFF = {0x179ee099: .100, 0xce2b42de: .100, 0xfa1be4ab: .100, 0x11434323: .050}

# Exact type pairs measured across the pinned vehicle families. Match within
# the indicated joint family only. A rear projection can be closer to a reverse
# light than to its own lamp. Leave unrecognised records entirely untouched.
KINDS = {
    _MAIN_HEAD: ("headlight_l", "headlight_r"),
    _AUX_HEAD: ("headlight_m", "headlight_m1"),
    _TAIL: ("taillight_l", "taillight_r") + _TAIL_MIDDLE,
    _TAIL_AUX: ("taillight_l", "taillight_r"),
    _DAY: _DAY_FRONT + _DAY_MIDDLE + _DAY_REAR,
    _PLATE: ("platelight", "platelight1"),
    (0x8c337cb8, 0xdf538b17): ("dashglow",),
}
SUPPORTED = set().union(*KINDS.values())


def fitted(fragment, bones):
    """Export the final post-hierarchy positions, including any moved parents."""
    from physics_pose import frames
    world = frames(fragment, bones)
    targets = {}
    for bone in bones:
        name = bone["name"]
        if name not in SUPPORTED:
            continue
        i = bone["index"]
        old = np.asarray(bone["bind_matrix"]).reshape(4,4)
        delta = world[i,3,:3]-old[3,:3]
        rotation = old[:3,:3].T @ world[i,:3,:3]
        if name in targets:
            raise ValueError(f"Ambiguous lighting joint {name}")
        # Store relative changes and a correspondence point, never a copy
        # of a whole donor list. Reconstruct from the verified installation.
        targets[name] = dict(origin=old[3,:3].tolist(), offset=delta.tolist())
        if not np.allclose(rotation, np.eye(3), atol=1.e-5, rtol=0):
            if not name.startswith("headlight_"):
                raise ValueError(f"Unexpected lighting rotation at {name}")
            targets[name]["basis"] = rotation.tolist()
    return dict(revision=1, joints=targets)


def within_body(name, origin, target, archive, donor, cache):
    # Authored trucks and buses have floating-point lamp records well past
    # the compact rigid coordinate range. Only extend bounds where a pinned
    # stock skeleton AND its deformation cage confirm the longer body.
    if (np.abs(origin)<=4).all() and (np.abs(target)<=4).all():
        return True
    if not archive or not donor:
        return False
    if not cache:
        from pathlib import Path
        from donor_probe import stock_tiers
        from deformation_lattice import Lattice
        _,fragment,ref = next(stock_tiers(Path(archive),donor))
        points = Lattice.read(fragment).points
        bones = ref["drawable"]["skeleton"]
        cache.update(pivots={b["name"]:b["pivot"] for b in bones},
                     low=np.minimum(-4.,points.min(0)), high=np.maximum(4.,points.max(0)))
    return (name in cache["pivots"]
            and np.allclose(origin,cache["pivots"][name],rtol=0,atol=.00015)
            and np.all(np.minimum(origin,target)>=cache["low"]-.00015)
            and np.all(np.maximum(origin,target)<=cache["high"]+.00015))


def _validate(profile, archive=None, donor=None):
    if (not isinstance(profile,dict) or set(profile) != {"revision","joints"}
            or profile["revision"] != 1 or not isinstance(profile["joints"],dict)
            or not profile["joints"] or set(profile["joints"])-SUPPORTED):
        raise ValueError("Invalid native lamp settings")
    checked, cache = {}, {}
    for name, row in profile["joints"].items():
        if (not isinstance(row, dict) or set(row)-{"origin","offset","basis"}
                or not {"origin","offset"} <= row.keys()):
            raise ValueError("Incomplete native lamp record")
        try:
            origin = np.asarray(row["origin"],dtype=float)
            offset = np.asarray(row["offset"],dtype=float)
            basis = np.asarray(row.get("basis",np.eye(3)),dtype=float)
        except (ValueError,TypeError,OverflowError) as exc:
            raise ValueError("Invalid lamp transform") from exc
        if (origin.shape!=(3,) or offset.shape!=(3,) or basis.shape!=(3,3)
                or not np.isfinite([origin,offset]).all() or not np.isfinite(basis).all()
                or not within_body(name, origin, origin+offset, archive, donor, cache)
                or ("basis" in row and not name.startswith("headlight_"))
                or not np.allclose(basis.T @ basis,np.eye(3),atol=2.e-5,rtol=0)
                or not np.isclose(np.linalg.det(basis),1.,atol=2.e-5)):
            raise ValueError("Invalid lamp transform")
        checked[name] = origin,offset,basis
    return checked


def _reference(tags, point, direction):
    """Match the original record to a stock pivot, even if its parent moved."""
    kind = tags[:2]
    variant, reserved = tags[2:]
    names = KINDS[kind]
    if kind == _AUX_HEAD:
        if reserved or variant not in (0x2ffc0e58, 0x512221ba, 0x3fd7f01b, 0x4e019e39):
            names = ()
        return names, point, .001
    if kind == _DAY:
        # A separate middle light or case can be within 125 mm of a side
        # light. Verified daylight records coincide with the pivot to <1 mm.
        names = () if reserved else _DAY_ANCHORS.get(variant, ())
        return names, point, .001
    if kind == _TAIL:
        if variant in _TAIL_STANDOFF:
            probe = point + _TAIL_STANDOFF[variant] * direction
            return (() if reserved else _TAIL_MIDDLE), probe, .001
        names = ("taillight_l", "taillight_r", "taillight_m")
    return names, point, .125


def transform(data, profile, *, archive=None, donor=None):
    joints = _validate(profile, archive, donor)
    if not data or len(data)%STRIDE:
        raise ValueError("Invalid native light list")
    result = bytearray(data)
    for at in range(0,len(data),STRIDE):
        tags = struct.unpack_from("<4I",data,at+48)
        if tags[:2] not in KINDS:
            continue
        matrix = np.frombuffer(result,"<f4",12,at).reshape(3,4)
        point = matrix[0,:3].astype(float)
        names, probe, limit = _reference(tags, point, matrix[1,:3].astype(float))
        choices = sorted((np.linalg.norm(probe-joints[k][0]),k) for k in names if k in joints)
        # Match only independently observed local relationships. Preserve
        # the small intentional standoff at tail, plate and interior lights.
        if not choices or choices[0][0] > limit or (len(choices)>1 and choices[1][0]-choices[0][0]<1.e-5):
            continue
        if (not np.isfinite(matrix).all() or not np.allclose(matrix[:,3],matrix[:,0],atol=2.e-5)):
            raise ValueError("Incompatible light coordinate layout")
        origin,offset,basis = joints[choices[0][1]]
        if np.max(np.abs(offset)) < 1.e-6 and np.array_equal(basis,np.eye(3)):
            continue
        matrix[0,:3] = (point-origin) @ basis + origin + offset
        if not np.array_equal(basis,np.eye(3)):
            matrix[1:,:3] = matrix[1:,:3] @ basis
        matrix[:,3] = matrix[:,0]
    return bytes(result)


def source(body, blocks, group):
    capacity,count,ptr = struct.unpack_from("<IIQ",group,192)
    if not count or count != capacity or ptr & 0xff000:
        raise ValueError("Inconsistent donor light allocation")
    kind,start = address(ptr,blocks,STRIDE*count)
    if kind != TYPE or (ptr>>20)%STRIDE:
        raise ValueError("Unexpected native light pool")
    return ptr & 0xfff, body[start:start+STRIDE*count]


def clone(stock, blocks, group, profile, add, *, archive=None, donor=None):
    pool,raw = source(stock,blocks,group)
    updated = transform(raw,profile, archive=archive, donor=donor)
    pointer = add(pool,updated)
    if pointer == u("Q",group,200):
        raise ValueError("Private lamp list aliases the donor")
    struct.pack_into("<Q",group,200,pointer)
    return pointer, updated


def verify(body, blocks, name, expected):
    identity = mmh3.hash64(name.encode(),signed=False)[0]
    groups = []
    for kind,n,p in blocks:
        if kind != GROUP:
            continue
        if n%208:
            raise ValueError("Invalid native vehicle group pool")
        groups.extend(body[a:a+208] for a in range(system(p),system(p)+n,208)
                      if u("Q",body,a+24)==identity)
    if (len(groups)!=1 or u("Q",groups[0],200)!=expected[0]
            or source(body,blocks,groups[0])[1]!=expected[1]):
        raise ValueError("Native light list readback failed for "+name)
