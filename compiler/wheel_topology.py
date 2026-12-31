"""Cross-check wheel sockets without imposing car wheel counts on native trucks."""
from collections import Counter
import re
import struct

from late_vehicle_package import hash32


PRIMARY = frozenset(("lf", "rf", "lr", "rr"))
_AXLE = re.compile(r"wheel_([lr])(f|m[1-9][0-9]*|r)(_inr|_out)?$")
_NAMES = {hash32("wheel_"+side+axle+ext): side+axle+ext
          for axle in ("f", "m1", "m2", "r") for side in "lr" for ext in ("", "_inr", "_out")}


def source_extra(name):
    """Recognize only explicit intermediate and dual wheel roots, never a body mesh."""
    key = re.sub(r"__vf_\d+_*$", "", name or "", flags=re.I)
    match = _AXLE.fullmatch(re.sub(r"[ .-]+", "_", key.casefold()))
    if match:
        corner = "".join(match.groups(""))
        if corner not in PRIMARY:
            return corner
    return None


def source_assembly(name):
    """Include standalone brake and rim siblings on explicit secondary stations."""
    key = re.sub(r"__vf_\d+_*$", "", name or "", flags=re.I)
    match = re.fullmatch(r"(?:hub|(?:brake[_ ]?)?(?:caliper|calliper|dis[ck]|rotor)|brakediscguard|"
                         r"rim|tyre|tire)[ ._-]+([lr](?:f|r|m\d+)(?:_inr|_out)?)", key.casefold())
    if match:
        return source_extra("wheel_"+match[1])
    return source_extra(key)


def sockets(corners):
    """Only symmetric pairs, with a matching outer or inner wheel per station."""
    counts = Counter(corners)
    if (not PRIMARY.issubset(counts) or not counts.keys() <= set(_NAMES.values())
            or any(n != 1 for n in counts.values())):
        raise ValueError("Unexpected or repeated donor wheel mount")
    if "lm2" in counts and "lm1" not in counts:
        raise ValueError("Second middle axle has no first middle axle")
    for corner in counts:
        base, _, suffix = corner.partition("_")
        if (("l" if corner[0]=="r" else "r")+corner[1:] not in counts or base not in counts
                or (suffix=="inr" and base+"_out" in counts)):
            raise ValueError("Missing or conflicting paired donor wheel mount")
    return tuple(counts)


def from_skeleton(bones):
    return sockets(b["name"][6:] for b in bones if _AXLE.fullmatch(b["name"]))


def from_table(payload):
    if len(payload)%28:
        raise ValueError("Truncated donor wheel mount")
    try:
        return sockets(_NAMES[key] for key, in struct.iter_unpack("<I24x", payload))
    except KeyError as exc:
        raise ValueError("Unknown donor wheel mount") from exc
