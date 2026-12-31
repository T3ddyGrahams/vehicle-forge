"""Build-specific, source-controlled qualification results. No game assets.

The index cache may improve ranking but cannot promote a model. Structural
trials, compiler readback and native acceptance are distinct levels of proof.
"""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path

import donor_sources


DIGEST = "295f6d91afbcb6e419f7b2983c1852864e2c814d39b75c67d2fbe6d57f5f8be8"


@lru_cache(maxsize=1)
def _load():
    path = Path(__file__).with_name("donor-qualification.json")
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest()!=DIGEST:
        raise ValueError("Invalid native donor qualification manifest. Restore the matching sources.")
    document = json.loads(raw)
    if (document.get("build")!=donor_sources.VERSION
            or document.get("sources")!=donor_sources.INDEX_SHA
            or document.get("version")!=1):
        raise ValueError("Incompatible donor qualification revision")
    records = document["models"]
    donor_sources.verify_inventory(records)
    for name, row in records.items():
        if row["stage"] not in {"components","geometry","handling","startup","structure",
                                "compile","compiler","gameplay"}:
            raise ValueError("Unknown qualification stage for "+name)
        if row["stage"] in {"compiler","gameplay"}:
            verify_modes(row, document.get("compiler"), name)
        if row["stage"] in {"structure","compiler","gameplay"} and not donor_sources.lookup(name).catalogue:
            raise ValueError("Missing linked component source for "+name)
    return records


def verify_modes(row, code, name):
    """Only compiled modes are selectable. Index data cannot expand them."""
    import re
    wheels=row.get("wheels")
    proof=row.get("proof")
    if (not isinstance(wheels,list) or sorted(set(wheels))!=wheels
            or "native" not in wheels or not set(wheels)<={"native","imported","mixed"}
            or not isinstance(proof,dict) or set(proof)!=set(wheels)
            or set(wheels).intersection(row.get("limitations",{}))
            or row.get("mounts")!=4 and wheels!=["native"]
            or not all(isinstance(v,str) and re.fullmatch(r"[a-f0-9]{64}",v)
                       for v in (code,*proof.values()))):
        raise ValueError("Incomplete native compiler evidence for "+name)


def wheel_modes(name):
    """The original four profiles retain their measured restrictions."""
    row=evidence(name)
    if row["stage"] in {"gameplay","compiler"}:
        return frozenset(row["wheels"])
    if row["stage"]!="structure":
        return frozenset()
    # Discovery runs must not claim any new compiler qualification.
    from donor_profiles import PINS,FIXED_PROFILES
    if name not in PINS:
        return frozenset()
    return (frozenset(("native",)) if name=="deviant" or name in FIXED_PROFILES
            else frozenset(("native","imported","mixed")))


def evidence(name):
    donor_sources.lookup(name)
    return deepcopy(_load()[name])


@lru_cache(maxsize=1)
def eligible():
    return frozenset(k for k, row in _load().items() if row["stage"] in {"structure","compiler","gameplay"})


def automatic(name):
    return evidence(name)["stage"] in {"compiler","gameplay"}
