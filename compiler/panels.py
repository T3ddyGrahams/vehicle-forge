"""Explicit rigid panel assignments for the Phoenix and Deviant 1.0.2.1 skeletons."""
import math
import struct

JOINTS = {
    "door_left": "door_dside_f",
    "door_right": "door_pside_f",
    "hood": "bonnet_mesh",
    "trunk": "boot_mesh",
}


# Visual joint -> parent. Only the Deviant bonnet has a pivot offset. The lids have
# separate *_mesh joints while the door joints directly own vertices.
PANELS = {
    "door_dside_f": "door_droop_dside_f",
    "door_pside_f": "door_droop_pside_f",
    "bonnet_mesh": "bonnet",
    "boot_mesh": "boot",
}
PARENTS = {"chassis": None, "interior": "chassis", **PANELS,
           **dict.fromkeys(PANELS.values(), "chassis")}
GROUPS = {"chassis": None, **dict.fromkeys(PANELS.values(), "chassis")}
for side, corner in (("dside_f", "lf"), ("pside_f", "rf")):
    door = "door_" + side
    base = "seat_base_" + corner
    mover = base + "_mover"
    recline = "seat_recline_" + corner + "_mover"
    back = "seat_back_" + corner
    PARENTS.update({"handle_" + side: door, mover: "interior", base: mover,
                    "seat_" + side: mover, recline: mover, back: recline})
    GROUPS.update({door: PANELS[door], base: "chassis", back: "chassis"})


def word(data, at, fmt="H"):
    return struct.unpack_from("<" + fmt, data, at)[0]


def read_groups(f, bones):
    """Resolve group -> joint and the reverse child -> group relation."""
    from metadata_control import hash32
    # Layout cross-check: OpenRage 5f5c0d5, headerless/fragment.rs.
    v = f.v
    groups, children = f.ptr(32), f.ptr(40)
    sets, roots, count, total = struct.unpack_from("<4H", v, 48)
    if (sets, roots) != (1, 1) or groups + 112*count > len(v) or children + 80*total > len(v):
        raise ValueError("Unsupported fragment group tables")
    table = f.ptr(f.ptr(f.draw+24)+40)
    links = {}
    names = []
    expected_parents = {0: 65535}
    cursor = 0
    for i in range(count):
        at = groups + 112*i
        joint, _, first, parent, size, start, end, stop, limit = struct.unpack_from("<9H", v, at+16)
        if joint >= len(bones):
            raise ValueError(f"Invalid joint in group {i}")
        name = bones[joint]["name"]
        key = word(v, at+8, "I")
        if key != word(v, table+80*joint+28, "I") or key != hash32(name.lower()):
            raise ValueError(f"Group {i} joint hash disagrees with {name}")
        if name in links or expected_parents.get(i) != parent:
            raise ValueError(f"Invalid group hierarchy for {name}")
        if (size and not i < first <= count-size) or (not size and first != 65535):
            raise ValueError(f"Invalid subgroup range for {name}")
        for child in range(first, first+size):
            if child in expected_parents:
                raise ValueError(f"Overlapping subgroup range for {name}")
            expected_parents[child] = i
        # Only a single contiguous child range is supported.
        if not cursor == start < end == stop == limit <= total:
            raise ValueError(f"Invalid or unsupported child range for {name}")
        for child in range(start, end):
            owner, index = struct.unpack_from("<HH", v, children+80*child+72)
            if owner != i:
                raise ValueError(f"Child {child} does not belong to {name}")
            if index != child:
                raise ValueError(f"Unexpected composite index for child {child} of {name}")
        links[name] = dict(group=i, parent=names[parent] if i else None,
                           children=list(range(start, end)))
        names.append(name)
        cursor = end
    if cursor != total:
        raise ValueError("Unclaimed fragment children")
    return links


def mapping(bones, groups, donor="phoenix"):
    by_name = {b["name"]: b for b in bones}
    if len(by_name) != len(bones):
        raise ValueError("Duplicate joint names")
    result = {}
    for name, expected in PARENTS.items():
        if name not in by_name:
            raise ValueError(f"Missing joint {name}")
        b = by_name[name]
        parent = b["parent"]
        if (bones[parent]["name"] if parent is not None else None) != expected:
            raise ValueError(f"Unexpected parent for {name}, expected {expected}")
        offset = (0, .006163, .00035298) if donor=="deviant" and name=="bonnet_mesh" else (0,0,0)
        if name in PANELS and math.dist(b["pivot"], [x+d for x,d in zip(bones[parent]["pivot"],offset)]) > 1e-5:
            raise ValueError(f"Displaced bind pivot for {name}")
        if name in GROUPS and (name not in groups or groups[name]["parent"] != GROUPS[name]):
            raise ValueError(f"Missing or inconsistent fragment group for {name}")
        result[name] = dict(index=b["index"], parent=expected, pivot=b["pivot"],
                            fragment=groups.get(name))
    return result


def assignments(doc, config, instances):
    """Resolve only the named mesh instances, never a material or shared mesh."""
    panels = config.get("panels", {})
    if not isinstance(panels, dict) or panels.keys() - JOINTS.keys():
        raise ValueError("Choose panel roles from " + ", ".join(JOINTS))
    if not panels:
        return {}
    nodes = {}
    for i, _, corner in instances:
        node = doc["nodes"][i]
        nodes.setdefault(node.get("name"), []).append((i, corner))
    result = {}
    for role, selectors in panels.items():
        if not isinstance(selectors, list) or not selectors:
            raise ValueError(f"{role} needs at least one panel assignment")
        for spec in selectors:
            if not isinstance(spec, dict) or spec.keys() - {"node", "primitive"}:
                raise ValueError(f"Specify a node and optional primitive for {role}")
            name = spec.get("node")
            if not isinstance(name, str) or not name.strip() or len(nodes.get(name, [])) != 1:
                raise ValueError(f"{role} panel node missing, excluded or ambiguous: {name!r}")
            i, corner = nodes[name][0]
            if corner:
                raise ValueError(f"{role} panel {name} belongs to wheel {corner}")
            mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
            indices = mesh.get("_source_primitives", range(len(mesh["primitives"])))
            if "primitive" in spec:
                p = spec["primitive"]
                if type(p) is not int or p not in indices:
                    raise ValueError(f"{role} panel {name} has no surface primitive {p!r}")
                indices = [p]
            if not indices:
                raise ValueError(f"{role} panel {name} has no surface primitives")
            for p in indices:
                if (i, p) in result:
                    raise ValueError(f"Duplicate panel assignment for {name} primitive {p}")
                result[i, p] = role
    return result


def section_owners(sections, count, roles=JOINTS):
    """Read a tier's declared source ownership independently of its vertex IDs."""
    if not isinstance(sections, dict) or not sections or sections.keys() - roles.keys():
        raise ValueError("Invalid panel section map")
    owners = {}
    for role, indices in sections.items():
        if not isinstance(indices, list) or not indices:
            raise ValueError(f"No geometry for panel {role}")
        for index in indices:
            if type(index) is not int or not 0 <= index < count or index in owners:
                raise ValueError(f"Invalid or duplicate {role} panel section {index!r}")
            owners[index] = role
    return owners


def alignment(role, pivot, boxes):
    """Static check in fitted vehicle axes. X points right and Y points forward."""
    lo = tuple(map(min, zip(*(box[0] for box in boxes))))
    hi = tuple(map(max, zip(*(box[1] for box in boxes))))
    if not all(map(math.isfinite, (*lo, *hi, *pivot))) or hi[1] <= lo[1]:
        raise ValueError(f"{role} has invalid fitted panel bounds")
    x = (lo[0]+hi[0])/2
    if role in ("front_bumper","rear_bumper"):
        return 0., 0.
    if (role.startswith("door_left") and x >= 0) or (role.startswith("door_right") and x <= 0):
        raise ValueError(f"{role} is on the wrong side of the vehicle")
    # Doors and trunk hinge at the front. The hood hinges at the rear.
    edge, free = (lo[1], hi[1]) if role == "hood" else (hi[1], lo[1])
    offset = abs(edge-pivot[1])
    # A gap between disconnected pieces can disappear in their combined bounds.
    gap = min(math.dist(pivot, [min(max(p, a), b) for p, a, b in zip(pivot, low, high)])
              for low, high in boxes)
    if offset >= abs(free-pivot[1]) or gap > (hi[1]-lo[1])/2:
        raise ValueError(f"{role} hinge misses the expected end of the panel "
                         f"(bounds gap {gap:.4f}, edge offset {offset:.4f}). Check the assignment and fit.")
    return gap, offset
