"""Read capabilities from verified title structures. No vehicle files are materialized."""
from collections import defaultdict
import re
import struct
import zlib

import numpy as np

import articulation
import collision_fit
import component_catalog
from deformation_lattice import Lattice
from donor_probe import MemoryFile
import donor_sources
import identity_text
import lamp_catalog
from late_vehicle_package import directory, hash32, system, u
import physics_pose
from reference_data import skeleton, wheel_mounts
from reference_fragment import ReferenceFragment
from resource_packer import ResourcePacker
from startup_package import info_resource
from vehicle_glass import read_windows
from wheel_fit import catalog_mounts


# Literal English labels, from the same authorized build. Missing labels retain the ID.
LABELS = (26992656, 1343296, 3866624,
          "54785f705e58d312f0347cf289413e19ffb8f150e0791b9f4b3809d522cb6c06")
DATA_ERRORS = (ValueError, KeyError, IndexError, struct.error, OverflowError, zlib.error)
SEAT = re.compile(r"seat_([dp]side)_(f|r[0-9]*)$")
LAMP = re.compile(r"(?:headlight|taillight|indicator|reversinglight|reverselight|brakelight|"
                  r"drlight|foglight|platelight|extralight|sidelight|daytime|dashglow)")
WHEEL = re.compile(r"wheel_([lr](?:f|r|m[0-9]+)(?:_inr|_out)?)$")
EXHAUST = re.compile(r"exhaust(?:_[0-9]+|[0-9]+)?$")
ROOF = re.compile(r"(?:convertible|roof_mover|roof_joint|roof_[0-9]|roof_open|roof_retract)")
SOURCES = {
    "identity": "Verified stock definition and optional local literal label",
    "resources": "Build-specific SHA-256 manifest. The compiler verifies every selected tier.",
    "joints": "Base fragment skeleton and world bind matrices",
    "wheels": "Component dimensions at skeleton or verified collision mounts, metres",
    "dimensions": "Measured drawable bounds and mount centres, static ground plane estimate",
    "panels": "Verified joint and physical group hierarchy. Opening angles are unknown.",
    "glass": "Window collision child and break map. Movement requires an associated mover.",
    "collision": "Intact transformed shapes, child groups and aggregate bounds",
    "damage": "Native deformation cells, block bounds and joint ownership",
    "lights": "Original group lists and joint anchors. Projection is separate from emission.",
    "drive": "Verified private handling stream and title drive catalogue",
    "audio": "Independent engine mapping in original audio metadata",
}


def numbers(value):
    return np.asarray(value, dtype=float).round(5).tolist()


def literal_labels(archive):
    offset, stored, length, digest = LABELS
    spec = dict(archive=archive.name, streams=[dict(
        offset=offset, stored=stored, decoded=length, sha256=digest)])
    _, (data,) = ResourcePacker.extract_streams(archive, spec)
    return data


def lamp_groups(stock):
    """Keep family variants distinct. Multiple entries may have a common owner."""
    blocks = directory(stock)
    result = defaultdict(list)
    for kind, size, ptr in blocks:
        if kind != lamp_catalog.GROUP:
            continue
        if size % 208:
            raise ValueError("Invalid native lamp family table")
        for start in range(system(ptr), system(ptr)+size, 208):
            group = stock[start:start+208]
            key = u("Q", group, 24)
            points = []
            if u("I", group, 196):
                _, data = lamp_catalog.source(stock, blocks, group)
                for pos in range(0, len(data), lamp_catalog.STRIDE):
                    tags = struct.unpack_from("<II", data, pos+48)
                    points.append(dict(point=numbers(struct.unpack_from("<3f", data, pos)),
                                       direction=numbers(struct.unpack_from("<3f", data, pos+16)),
                                       kinds=list(lamp_catalog.KINDS.get(tags, ())),
                                       tags=list(tags)))
            result[key].append(points)
    return result


def identify(key, definition, labels=None):
    original, row = definition
    model = make = None
    if labels is not None:
        model, make = (identity_text.lookup(labels, u("I", row, at)) for at in (176, 180))
    year = u("I", row, 20)
    resource = donor_sources.lookup(key)
    return dict(id=key, nativeName=original, name=model or original, make=make or "",
                labelSource="Local title" if model else "Native ID", build=donor_sources.VERSION,
                category=u("I", row, 568), modelHash=f"{hash32(key):08x}",
                ownerHash=f"{component_catalog.identity(key):016x}",
                year=year if 1800 <= year < 10000 else None,
                pins=dict(zip(("high","medium","base","info"), resource.pins)),
                levels=[suffix or "base" for suffix in donor_sources.TIERS],
                catalogueSha=resource.catalogue[-1] if resource.catalogue else None,
                dependencies=["levels.rpf", "packs.rpf", "data.rpf"])


def dimensions(bounds, wheels):
    low, high = np.asarray(bounds, float)
    width, length, height = high-low
    if (not np.isfinite(bounds).all() or min(width,length,height) <= 0):
        raise ValueError("Invalid measured bounds")
    result = dict(width=width, length=length, height=height, aspect=length/width,
                  height_ratio=height/length)
    if {"lf","rf","lr","rr"} <= wheels.keys():
        lf, rf, lr, rr = (np.array(wheels[c]["centre"], float) for c in ("lf","rf","lr","rr"))
        front, rear = (lf[1]+rf[1])/2, (lr[1]+rr[1])/2
        if front > rear and lf[0] < rf[0] and lr[0] < rr[0]:
            result.update(wheelbase=front-rear, front_track=rf[0]-lf[0], rear_track=rr[0]-lr[0],
                          front_overhang=high[1]-front, rear_overhang=rear-low[1])
    return {k:round(float(v),5) for k,v in result.items()}


def ground_clearance(chassis_low, wheels):
    """Static ride only. Loaded suspension and terrain are not encoded here."""
    bottom = [w["centre"][2]-w["wheel_radius"] for w in wheels.values()
              if w.get("wheel_radius",0)>0]
    if len(bottom) == len(wheels) and bottom and chassis_low is not None:
        return round(float(chassis_low - np.median(bottom)),5)


def anchors(bones):
    """Only treat actual seating joints as occupant anchors, never the seat back or mover."""
    links, seats, lights, exhausts, mounts = {}, {}, {}, {}, {}
    points = {}
    for bone in bones:
        name, parent = bone["name"], bone["parent"]
        point = points[name] = numbers(bone["pivot"])
        links[name] = bones[parent]["name"] if parent is not None and 0 <= parent < len(bones) else None
        if SEAT.fullmatch(name):
            seats[name] = point
        if LAMP.match(name) and not name.endswith(("_glass","_mesh")):
            lights[name] = point
        if EXHAUST.fullmatch(name):
            exhausts[name] = point
        wheel = WHEEL.fullmatch(name)
        if wheel:
            mounts[wheel[1]] = dict(centre=point)
    return dict(joints=points, parents=links, seats=seats, lights=lights, wheels=mounts,
                steering=points.get("steeringwheel"), driver=seats.get("seat_dside_f"),
                engine=points.get("engineblock",points.get("engine")), exhausts=exhausts,
                entry={k:v for k,v in points.items() if k.startswith(("entry_","enter_"))},
                roofJoints=[k for k in points if ROOF.match(k)],
                suspension=[k for k in points if k.startswith(("suspension","spring_","shock_",
                                                               "camber_","wheel_turn_","hub_"))])


def count_axles(wheels):
    return len({c[1:].split("_")[0] for c in wheels}) if wheels else None


def enter_motion(f, bones, groups):
    from donor_deformation import rigid_samples
    owners = set()
    for ids, _, _ in rigid_samples(f, 0):
        owners.update(np.unique(ids).tolist())
    links = articulation.panel_links(bones, groups, owners)
    world = {b["name"]:numbers(b["pivot"]) for b in bones}
    panels = {key:world[pivot] for key, (_,pivot) in links.items()}
    moving = {}
    parents = {b['name']:bones[b['parent']]['name'] for b in bones
               if b['parent'] is not None and 0 <= b['parent'] < len(bones)}
    for key in world:
        if not LAMP.match(key):
            continue
        parent = key
        for _ in range(len(bones)):
            match = next((role for role,pair in links.items() if parent in pair), None)
            if match:
                moving[key] = match
                break
            if parent not in parents:
                break
            parent = parents[parent]
    return dict(panels=panels, bindings={role:list(values) for role,values in links.items()},
                doors=[role for role in links if role in articulation.DOORS], movingLights=moving)


def damage_blocks(f, bones):
    grid = Lattice.read(f)
    blocks = []
    for row in grid.blocks:
        n, i, nc, _, joint = map(int, row[2:7])
        p = grid.points[i:i+n]
        blocks.append(dict(joint=bones[joint]["name"], nodes=n, cells=nc,
                           bounds=numbers([p.min(0),p.max(0)])))
    return dict(blocks=blocks, nodes=len(grid.points), cells=len(grid.corners),
                bounds=numbers([grid.lo.min(0),grid.hi.max(0)]))


def collision(f, bones):
    count, bound, drawable = collision_fit.read_envelope(f)
    _, _, frames, shapes, groups = physics_pose._physical_parts(f, bones)
    parts = {}
    for key, group in groups.items():
        ids = group["children"]
        if not ids:
            continue
        boxes = np.array([physics_pose._world_box(physics_pose._box(f,shapes[i]),frames[i])
                          for i in ids])
        parts[key] = dict(bounds=numbers([boxes[:,0,:].min(0),boxes[:,1,:].max(0)]),
                          shapes=[f.v[shapes[i]+16] for i in ids])
    return dict(count=count, bounds=numbers(bound), drawable=numbers(drawable), parts=parts), groups


def glass(f, bones):
    entries = articulation.window_links(f,bones,read_windows(f.v))
    table = {b["name"]:b for b in bones}
    result = {}
    for child, name in entries.items():
        bone = table[name]
        parent = bone["parent"]
        mover = parent is not None and 0 <= parent < len(bones) and bones[parent]["name"] == name+"_mover"
        result[name] = dict(child=child, pivot=numbers(bone["pivot"]), mover=mover)
    return result


def geometry(body):
    """Preserve partial measurements on incompatible aircraft, trailers and other families."""
    f = ReferenceFragment(MemoryFile(body))
    bones = skeleton(f)
    result = anchors(bones)
    errors = result["unavailable"] = {}
    result["axles"] = count_axles(result["wheels"])
    result["sectionBytes"] = [len(f.v),len(f.p)]
    try:
        parts, groups = collision(f,bones)
        result["collision"] = parts
        result["bounds"] = parts["drawable"]
        result["groups"] = groups
        result.update(enter_motion(f,bones,groups))
    except DATA_ERRORS as exc:
        errors["collision"] = str(exc)
    if "bounds" not in result:
        result["bounds"] = numbers([struct.unpack_from("<3f",f.v,f.draw+at) for at in (48,64)])
    result["wheelOrigin"] = "Skeleton"
    try:
        centres = wheel_mounts(f,bones)
        for mount in centres:
            result["wheels"][mount["bone"][6:]] = dict(centre=numbers(mount["centre"]))
        if centres:
            result["wheelOrigin"] = "Verified mounts"
    except DATA_ERRORS as exc:
        errors["mounts"] = str(exc)
    result["dimensions"] = dimensions(result["bounds"],result["wheels"])
    for key, process in (("damage",damage_blocks),("windows",glass)):
        try:
            result[key] = process(f,bones)
        except DATA_ERRORS as exc:
            errors[key] = str(exc)
    if "trunk" in result.get("bindings",{}):
        pivot = result["bindings"]["trunk"][1]
        extent = result["collision"]["parts"].get(pivot)
        if extent:
            # Angular limits and secondary lid motors are not inferable from a bounding box.
            result["lidSpan"] = numbers(np.diff(extent["bounds"],axis=0)[0])
    return result


def component_data(name, pack, fallback, catalogs):
    resource = donor_sources.lookup(name)
    data = resource.info.decode(pack)
    result = dict(infoBlocks=len(directory(data)), infoBytes=len(data))
    try:
        source = component_catalog.source_for(name)
        if source not in catalogs:
            catalogs[source] = component_catalog.donor_catalog(name,pack,fallback)
        native = catalogs[source]
        result["sizes"] = {k:{field:round(value,6) for field,value in m._asdict().items()}
                           for k,m in catalog_mounts(native,name).items()}
        alias = "vfprobe_"+format(hash32(name),"08x")
        info = info_resource(data,alias,name)
        profile, _ = component_catalog.measure(native,info[16:],name,alias,source)
        result["layout"] = dict(roots=profile.roots, parts=profile.parts,
                                slots=profile.slots, groups=profile.groups, info=list(profile.info),
                                pools=[f"{t:08x}" for t in profile.layout.types])
    except DATA_ERRORS as exc:
        result["unsupported"] = str(exc)
    return result


def assemble(row, geom, components, families, drive, voice):
    row.update(geom)
    row["families"] = families
    row["components"] = components
    if drive:
        row["drive"] = dict(mass=drive.mass, steering=drive.steering, bias=drive.bias,
                            brake=drive.brake, ratios=drive.ratios, inertia=drive.inertia,
                            pools=list(drive.components), stream=drive.member.sha256)
    if voice:
        row["audio"] = dict(layers=len(voice.layers), key=voice.name)
    wheels = row.get("wheels",{})
    for k,mount in wheels.items():
        mount.update(components.get("sizes",{}).get(k,{}))
    chassis = row.get("collision",{}).get("parts",{}).get("chassis")
    if chassis:
        gap = ground_clearance(chassis["bounds"][0][2], wheels)
        if gap is not None:
            row["dimensions"]["clearance"] = gap
    return row
