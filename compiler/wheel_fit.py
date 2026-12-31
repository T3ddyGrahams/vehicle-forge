"""Private wheel fits derived from the native mount table, in metres."""
import math
import struct
from typing import NamedTuple

from wheel_assembly import CORNERS


class Mount(NamedTuple):
    wheel_width: float
    wheel_radius: float
    rim_width: float
    rim_radius: float
    disc_width: float
    disc_radius: float


def dimensions(payload):
    """Read the fields described by the catalogue, never an approximate LOD lip."""
    from late_vehicle_package import hash32

    from wheel_topology import from_table
    keys = {hash32("wheel_"+c):c for c in from_table(payload)}
    result = {}
    for key,*values in struct.iter_unpack("<I6f",payload):
        item = Mount(*values)
        if not (all(math.isfinite(x) and x>0 for x in item[:4]) and item.wheel_radius>item.rim_radius):
            raise ValueError(f"{keys[key]} has invalid native wheel or rim dimensions")
        # Some native stations have no rotor measurements. Both values are
        # then zero. A missing half of the pair is not an authored dimension.
        if not ((item.disc_width,item.disc_radius)==(0.,0.) or
                (0<item.disc_width<=item.wheel_width and 0<item.disc_radius<item.rim_radius)):
            raise ValueError(f"{keys[key]} has invalid native brake dimensions")
        result[keys[key]] = item
    return result


def fields(catalog, tag):
    """Find a single native type in a little-endian field directory."""
    start = struct.unpack_from(">I",catalog,4)[0]
    if catalog[start:start+4]!=b"LSCH":
        raise ValueError("Missing linked wheel schema")
    end = start+struct.unpack_from(">I",catalog,start+4)[0]
    if end>len(catalog):
        raise ValueError("Truncated linked wheel schema")
    at = start+8
    types = []
    while at+32<=end and catalog[at+16:at+24]==b"\xaa"*8:
        types.append(struct.unpack_from("<I26xH",catalog,at))
        at += 32
    result = None
    for kind,n in types:
        if at+16*n>end:
            raise ValueError("Truncated native component fields")
        if kind==tag:
            if result is not None:
                raise ValueError("Repeated native component schema")
            result = tuple(struct.iter_unpack("<4I",catalog[at:at+16*n]))
        at += n*16
    if end!=at or not result:
        raise ValueError("Missing native component fields")
    return result


def catalog_mounts(catalog, donor):
    from component_catalog import identity
    from late_vehicle_package import hash32
    from startup_component import WHEEL_HEADER, WHEEL_DATA
    names = ("wheelBone", "wheelWidth", "wheelRadius", "rimWidth", "rimRadius",
             "brakediscWidth", "brakediscRadius")
    expected = [(hash32(name),4*i,0x21 if i else 0x4a) for i,name in enumerate(names)]
    if [r[:3] for r in fields(catalog,WHEEL_DATA)] != expected:
        raise ValueError("Unsupported native wheel fields")
    end = struct.unpack_from(">I",catalog,4)[0]
    if catalog[:4]!=b"PSIN" or end>len(catalog):
        raise ValueError("Invalid vehicle component catalogue")
    descriptors = []
    pos = 8
    while pos+16<=end and catalog[pos+8:pos+16]==b"\xaa"*8:
        descriptors.append(struct.unpack_from("<II",catalog,pos))
        pos += 16
    pos = (pos+15)&~15
    groups = []
    matches = []
    for kind,size in descriptors:
        if pos+size>end:
            raise ValueError("Truncated native wheel pool")
        groups.append((kind,pos,size))
        if kind==WHEEL_HEADER:
            if size%56:
                raise ValueError("Incompatible wheel descriptor")
            for j in range(pos,pos+size,56):
                if struct.unpack_from("<Q",catalog,j+8)[0]==identity(donor):
                    matches.append(struct.unpack_from("<IIQ",catalog,j+16))
        pos += (size+15)&~15
    if pos!=end or len(matches)!=1:
        raise ValueError("Expected one native wheel mount table")
    capacity,count,ref = matches[0]
    slot,offset = ref & 0xfffff,ref >> 20
    if capacity!=count or not 4<=count<=12 or not 1<=slot<=len(groups):
        raise ValueError("Incompatible native wheel count or pool")
    kind,start,n = groups[slot-1]
    if kind!=WHEEL_DATA or offset%28 or offset+count*28>n:
        raise ValueError("Invalid wheel record range")
    return dimensions(catalog[start+offset:start+offset+count*28])


def mixed_fit(assembly, mounts):
    """Keep the original joints and tyre. Size the imported rim around its measured hub."""
    if "rims" not in assembly.components or "tyres" in assembly.components:
        return assembly
    scales = {}
    diagnostics = {}
    for corner in sorted(CORNERS):
        entry = assembly.diagnostics[corner]
        rim = entry["families"].get("rims")
        native = mounts[corner]
        if not rim or not (rim["radius"]>0 and rim["width"]>0):
            raise ValueError(f"{corner} needs separate, three-dimensional rims to retain native tyres")
        radial = native.rim_radius / rim["radius"]
        # A face plate does not represent the whole barrel. Never stretch it
        # to fill the tyre. Only contract excess width, around the same pivot.
        axial = min(radial,native.rim_width / rim["width"])
        scales[corner] = (axial,radial,radial)
        diagnostics[corner] = dict(entry,nativeWheel=native._asdict(),fittedScale=list(scales[corner]))
    return assembly._replace(scales=scales,diagnostics=diagnostics)



def axial_fit(assembly, placement, reference):
    """Align the tread with its source arch by sliding a complete set along its spin axis.

    All positions here are in native XYZ except source diagnostics (oriented glTF).
    The mechanical station, including the native steering radius, stays untouched.
    A donor brake or tyre could not travel with an imported offset, so mixed sets
    must remain centred on their original attachment.
    """
    import numpy as np
    from wheel_assembly import FAMILIES
    from vehicle_scene import point
    if (set(assembly.components)!=FAMILIES or not assembly.render_joints
            or assembly.scales or not assembly.diagnostics):
        return assembly
    mounts = {m["bone"][6:]:np.asarray(m["centre"]) for m in reference["wheel_mounts"]}
    bones = {b["name"]:b for b in reference["drawable"]["skeleton"]}
    scale = placement[1][1]

    def measure(c):
        row = assembly.diagnostics[c]
        tyre = row["families"].get("tyres")
        rim = row["families"].get("rims")
        if not tyre or not rim or "rims+tyres" in row["families"]:
            return None
        # The observed tyre needs a complete, centred tread in the radial plane.
        # Reject a plate, detached strip, or a guide too far from the actual axle.
        rad = tyre["radius"]
        wall = (rad-rim["radius"])*scale
        if wall<=0 or not np.allclose(np.asarray(tyre["bounds"])[:,1:],
                                       [[-rad,-rad],[rad,rad]],atol=0,rtol=.03):
            return None
        # Preserve the measured rest pose, including toe and camber. A pure
        # world-X translation would orbit the original joint on a tilted axle.
        joint = bones[assembly.render_joints[c]]
        if "bind_matrix" not in joint:
            return None
        basis = np.asarray(joint["bind_matrix"]).reshape(4,4)[:3,:3]
        axis = basis[np.argmax(abs(basis[:,0]))]
        if not np.isfinite(axis).all() or abs(axis[0])<=np.linalg.norm(axis[1:]):
            return None
        x,y,z = point(placement,row["center"])
        expected = np.array([x,-z,y])
        delta = (x-mounts[c][0])*(axis/axis[0])
        # Do not trade a visibly misplaced axle for an ill-supported correction.
        # Both hubs must still lie inside the original barrel and tread. A
        # radial mismatch larger than a sidewall needs a different donor.
        if (not np.isfinite(delta).all() or np.linalg.norm(delta[1:])>=wall
                or np.linalg.norm((expected-mounts[c]-delta)[1:])>=wall):
            return None
        for part in (tyre,rim):
            lo,hi = np.asarray(part["bounds"])[:,0]*scale
            if abs(delta[0])>=min(-lo,hi):
                return None
        return delta

    offsets = {}
    for axle in ("f","r"):
        pair = {"l"+axle:measure("l"+axle),"r"+axle:measure("r"+axle)}
        # A track difference moves opposite sides in opposite directions.
        # A one-sided discrepancy may be a bad pivot or a misplaced source.
        left,right = pair.values()
        if left is not None and right is not None and left[0]*right[0]<0:
            offsets.update({k:v.tolist() for k,v in pair.items()})
    return assembly._replace(axial_offsets=offsets) if offsets else assembly


def resolve(doc, data, config, donor, reference, paths=None, *, source_preview=False):
    """Use identical selection, mount and clearance checks in Studio and the writer."""
    from wheel_assembly import plan, bind_render_joints, FAMILIES
    skeleton=reference["drawable"]["skeleton"]
    from wheel_topology import from_skeleton
    if len(from_skeleton(skeleton))!=4:
        raise ValueError("This vehicle has additional axle or twin mounts. Choose Donor Wheels to keep all native wheels.")
    assembly = bind_render_joints(plan(doc,data,config),skeleton)
    assembly = fitted(assembly, donor, paths, source_preview=source_preview)
    if config.get("wheel_source","imported")!="imported" or set(assembly.components)!=FAMILIES:
        return assembly
    from complex_drawable import scene_instances
    placement = scene_instances(doc,config,reference,placement_only=True)
    return axial_fit(assembly,placement,reference)


def fitted(assembly, donor, paths=None, *, source_preview=False):
    mixed = "rims" in assembly.components and "tyres" not in assembly.components
    # The source viewport draws imported primitives only. A complete wheel
    # needs no donor brake dimensions there. Mixed rim/tyre fits and actual
    # compiled brake replacements still require the measured catalogue.
    if not mixed and (source_preview or {"brakediscs","calipers"} <= set(assembly.components)):
        return assembly
    from pathlib import Path
    from component_catalog import donor_catalog
    if paths is None:
        from project import HOME, environment
        paths = environment(HOME, compile_only=True)
    table = donor_catalog(donor,Path(paths["archive"]),Path(paths["catalog"]))
    mounts = catalog_mounts(table,donor)
    return mixed_fit(assembly._replace(mounts=mounts), mounts)
