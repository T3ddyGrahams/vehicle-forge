"""On-demand structural checks on authenticated, local native resources.

These checks admit a body to a compiler trial. They cannot by themselves
assert that the compiler, the game, animations or driving have passed.
"""
import hashlib
from pathlib import Path
import struct

import component_catalog
from deformation_lattice import DamageMap
from donor_sources import TIERS, lookup
from drive_profiles import catalogue
from fragment_names import name_fields, drawable_name_field
from late_vehicle_package import directory, hash32
from reference_data import extract
from reference_fragment import ReferenceFragment
from startup_component import verify_wheel_catalog
from startup_family import extend
from startup_package import info_resource
from title_data import definitions
from wheel_fit import catalog_mounts
from wheel_topology import from_skeleton


class MemoryFile:
    """Present one authenticated stream to the normal reference reader."""

    def __init__(self, content):
        self.content = content

    def read_bytes(self):
        return self.content


def stock_tiers(archive, name):
    """Stream base first. Never write these potentially large assets to the index."""
    entries = lookup(name).fragments
    for suffix, member in reversed(tuple(zip(TIERS, entries))):
        resource = MemoryFile(member.decode(archive.with_name("levels.rpf"), fragment=True))
        yield suffix, ReferenceFragment(resource), extract(resource)


def check_sockets(bones, mounts):
    needed = {"chassis", "steeringwheel", "seat_dside_f", "wheel_turn_lf", "wheel_turn_rf"}
    missing = needed - {b["name"] for b in bones}
    if missing:
        raise ValueError("Missing driving joints " + ", ".join(sorted(missing)))
    if set(from_skeleton(bones)) != mounts.keys():
        raise ValueError("Wheel mounts in the catalogue and skeleton disagree")


def tier_contract(archive, name, mounts, result):
    for suffix, fragment, ref in stock_tiers(archive, name):
        name_fields(fragment.v)
        drawable_name_field(fragment.v)
        skeleton = ref["drawable"]["skeleton"]
        check_sockets(skeleton, mounts)
        result["tiers"].append(suffix or "base")
        if suffix:
            native = {s["name_hash"] for s in ref["drawable"]["shaders"]}
            for role, family in (("glass", "fa9cc069"), ("led", "29648098")):
                if family not in native:
                    result.setdefault("missingTemplates",{}).setdefault(role,[]).append(suffix)
        yield suffix, fragment, ref


def probe(archive, fallback, stock, name):
    """Reconstruct a single private startup record and re-read all original identities."""
    import handling_info
    archive = Path(archive)
    stream = lookup(name)
    result = dict(tiers=[], stage="metadata", status="unsupported")
    alias = "vfsample_" + format(hash32(name), "08x")
    try:
        drives, reasons = catalogue(archive)
        if name not in drives:
            result["driveError"] = reasons[name]
        result["stage"] = "components"
        catalog = component_catalog.donor_catalog(name, archive, fallback)
        mounts = catalog_mounts(catalog, name)
        result["sockets"] = list(mounts)
        info = info_resource(stream.info.decode(archive), alias, name)
        linked = component_catalog.link_donor_info(info, catalog, alias, name)
        verify_wheel_catalog(linked[16:], alias)
        result["blocks"] = len(directory(linked[16:]))
        result["stage"] = "geometry"
        DamageMap.from_tiers(tier_contract(archive, name, mounts, result))
        result["stage"] = "handling"
        if name not in drives:
            raise ValueError(reasons[name])
        data = handling_info.clone(archive, alias, name)
        handling_info.inspect_private(data, alias, name, archive=archive)
        result["stage"] = "startup"
        merged = extend(stock, alias, name, early_info=linked, own_body=True,
                        vehicle_info=alias+"_vehicleinfostr", handling={alias}, localized={alias:True},
                        donor_wheels={alias}, archive=archive, replacement_bodies={alias})
        before = definitions(stock)
        after = definitions(merged, expected=len(before)+1)
        if after.pop(alias, None) is None or before != after:
            raise ValueError("Stock definitions changed during single-body startup")
        result["stage"] = "structure"
        result["startup"] = hashlib.sha256(merged).hexdigest()
        result["status"] = "structural"
    except (ValueError, KeyError, IndexError, struct.error, OSError, OverflowError) as exc:
        result["reason"] = str(exc)
    return result
