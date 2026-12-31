"""Plan a native rig from the fitted source scene and a verified donor.

Motion itself is native. Never import an animation or infer a hinge from a
shared paint material. All decisions are made once before LOD reduction.
"""
from collections import defaultdict
from dataclasses import dataclass, field
import itertools
import re

import numpy as np

from component_hints import motion_label
from glb_geometry import rows
from panels import assignments, read_groups
from vehicle_glass import GLASS_SHADER, read_windows, breakable_record

DOORS = {"door_left": "door_dside_f", "door_right": "door_pside_f",
         "door_left_rear": "door_dside_r", "door_right_rear": "door_pside_r"}
BUMPERS = {"front_bumper": "bumper_f", "rear_bumper": "bumper_r"}
PANELS = (*DOORS, "hood", "trunk", *BUMPERS)
PANES = ("windscreen", "windscreen_r", "window_lf", "window_rf", "window_lr", "window_rr",
         "window_quarter_lr", "window_quarter_rr", "windscreen_rm")
# Exact logical names or suffixes after a node prefix. Children inherit the
# nearest named part, including trim, handles, seals and inner door cards.
ALIASES = {
    "door_left": ("door_dside_f", "door_lf", "door_fl", "door_left", "front_left_door"),
    "door_right": ("door_pside_f", "door_rf", "door_fr", "door_right", "front_right_door"),
    "door_left_rear": ("door_dside_r", "door_lr", "door_rl", "rear_left_door"),
    "door_right_rear": ("door_pside_r", "door_rr", "rear_right_door"),
    "hood": ("bonnet", "bonnet_mesh", "hood", "hood_mesh"),
    "trunk": ("boot", "boot_mesh", "tailgate", "trunk", "trunk_door", "hatch", "liftgate"),
    "front_bumper": ("bumper_f", "bumper_front", "front_bumper"),
    "rear_bumper": ("bumper_r", "bumper_rear", "rear_bumper"),
    "windscreen": ("windscreen", "windshield", "front_windshield"),
    "windscreen_r": ("windscreen_r", "windshield_r", "rear_window", "rear_windshield", "backglass"),
    "window_lf": ("window_lf", "window_fl", "front_left_window", "glass_driver"),
    "window_rf": ("window_rf", "window_fr", "front_right_window", "glass_passenger"),
    "window_lr": ("window_lr", "window_rl", "rear_left_window"),
    "window_rr": ("window_rr", "rear_right_window"),
    "window_quarter_lr": ("window_quarter_lr",),
    "window_quarter_rr": ("window_quarter_rr",),
    "windscreen_rm": ("windscreen_rm",)
}


def role_name(name):
    # Preserve word boundaries in exported scene names such as FrontLeftDoor.
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", motion_label(name))
    key = re.sub(r"__vf_\d+$", "", words.casefold())
    key = re.sub("[^a-z0-9]+", "_", key).strip("_")
    for suffix in ("_inner", "_outer", "_trim", "_handle", "_interior", "_panel"):
        key = key.removesuffix(suffix)
    matches = {role for role, aliases in ALIASES.items()
               if any(key == a or key.endswith("_"+a) for a in aliases)}
    return matches.pop() if len(matches) == 1 else None


def options(config):
    row = config.get("articulation", {})
    if not isinstance(row, dict) or set(row)-{"mode", "parts", "pivots", "collision", "colliders"}:
        raise ValueError("Invalid native component options")
    if row.get("mode", "auto") not in ("auto", "manual", "legacy"):
        raise ValueError("Choose automatic, manual or legacy component bindings")
    if row.get("collision", "fit") not in ("fit", "original"):
        raise ValueError("Choose fitted or original collision geometry")
    for field_name in ("parts", "pivots", "colliders"):
        mapping = row.get(field_name, {})
        if not isinstance(mapping, dict) or set(mapping) - set(PANELS + PANES + (("chassis",) if field_name == "colliders" else ())):
            raise ValueError("Unknown component in " + field_name)
        for key, value in mapping.items():
            if field_name == "pivots":
                if (not isinstance(value, list) or len(value) != 3 or
                        not all(type(v) in (float, int) and np.isfinite(v) and abs(v) <= 4 for v in value)):
                    raise ValueError("Expected three finite native pivot coordinates for " + key)
            elif not isinstance(value, str) or (field_name == "colliders" and not value.strip()):
                raise ValueError("Choose a source node for " + key)
    return row


def window_links(f, skeleton, records=None, *, common=None):
    if records is None:
        records = read_windows(f.v)
    if not records:
        return {}
    return _window_links(read_groups(f, skeleton), records, common)


def _window_links(groups, records, common=None):
    return {i: name for name, g in groups.items() if name in PANES
            for i in g["children"] if i in records and len(g["children"]) == 1 and breakable_record(records[i])
            and (common is None or (i, name) in common)}


def stock_windows(f, skeleton, *, base, roof=None):
    """Return normal breakable links and independent evidence for donor diagnostics."""
    records = read_windows(f.v)
    if not records:
        return {}, {}
    groups = read_groups(f, skeleton)
    if roof is not None and any(name.startswith("sunroof_") for name in groups):
        from glass_roof import placeholders
        roof.update(placeholders(groups, records, skeleton, base=base))
    links = _window_links(groups, records)
    # A direct door child is an insert only beside a separate moving pane.
    # Require the fragment parent and the skeleton to agree on the door.
    parents = {b["name"]: skeleton[b["parent"]]["name"] for b in skeleton
               if b["parent"] is not None and 0 <= b["parent"] < len(skeleton)}
    moving = defaultdict(list)
    for child, name in links.items():
        door = groups[name].get("parent")
        if (door in DOORS.values() and parents.get(name) == name + "_mover"
                and parents.get(name + "_mover") == door):
            moving[door].append((child, name))

    joints = {b["name"]: i for i, b in enumerate(skeleton)}
    inserts = {}
    for name, group in groups.items():
        door = group.get("parent")
        if (not name.startswith("window_") or len(group["children"]) != 1
                or door not in moving or len(moving[door]) != 1 or parents.get(name) != door):
            continue
        child = group["children"][0]
        # An empty sentinel is different from a missing Base entry.
        if base:
            if child in records:
                continue
        elif child not in records or not breakable_record(records[child]):
            continue
        inserts[child, name, moving[door][0]] = joints[name], joints[door]
    return links, inserts


def panel_links(skeleton, groups, owners=None):
    """Match the front and rear lids by location, including rear-engine layouts."""
    table = {b["name"]: b for b in skeleton}
    def direct(name):
        # A latch or an empty physical group is not visual ownership. A direct
        # joint must also have evidence from rigid vertices when planning a fit.
        bone = table[name]
        return (groups[name]["parent"] == "chassis" and len(groups[name]["children"]) == 1
                and (owners is None or bone["index"] in owners))

    links = {}
    for role, name in {**DOORS, **BUMPERS}.items():
        if name not in table or name not in groups:
            continue
        bone = table[name]
        parent = skeleton[bone["parent"]]["name"]
        if role in DOORS:
            if parent == "chassis" and direct(name):
                links[role] = (name, name)
            elif (parent == name.replace("door_", "door_droop_") and groups[name]["parent"] == parent
                  and parent in groups and groups[parent]["parent"] == "chassis"):
                links[role] = (name, parent)
        elif parent == "chassis" and groups[name]["parent"] == "chassis":
            links[role] = (name, name)
    lids = []
    for pivot in groups:
        if pivot.lower() not in ("bonnet", "boot") or groups[pivot]["parent"] != "chassis":
            continue
        parent = table[pivot]
        name = pivot.lower()+"_mesh"
        if name in table:
            if skeleton[table[name]["parent"]]["name"] != pivot:
                continue
        elif skeleton[parent["parent"]]["name"] == "chassis" and direct(pivot):
            name = pivot
        else:
            continue
        lids.append((float(parent["pivot"][1]), name, pivot))
    if len(lids) == 2 and max(lids)[0] > min(lids)[0]:
        links["hood"] = max(lids)[1:]
        links["trunk"] = min(lids)[1:]
    elif len(lids) == 1:
        # A single lid can be at either end. Require a verified axle pair and
        # keep ambiguous centre-mounted joints out of the automatic result.
        if "wheel_lf" in table and "wheel_lr" in table:
            front, rear = (table[n]["pivot"][1] for n in ("wheel_lf","wheel_lr"))
            y, name, pivot = lids[0]
            if front > rear and abs(y-(front+rear)/2) > (front-rear)/4:
                links["hood" if y > (front+rear)/2 else "trunk"] = (name,pivot)
    return links


def verify_links(skeleton, groups, declared, *, bind=None):
    # Classify the original pivot. Fitting a short hood may move the hinge
    # towards the middle, but must never reverse its native role. Alignment
    # below still uses the fitted skeleton supplied by the package.
    links = panel_links(skeleton if bind is None else bind, groups)
    if not isinstance(declared, dict) or any(
            key not in links or links[key][0] != name for key, name in declared.items()):
        raise ValueError("Invalid native articulation map")
    return {bone["name"]: bone for bone in skeleton}


def _fit_points(matrix, xyz):
    m = np.asarray(matrix)
    return (np.asarray(xyz) @ m[:3, :3].T + m[:3, 3])[..., [0, 2, 1]] * [1, -1, 1]


def _bounds(points):
    return np.array([points.min(axis=0), points.max(axis=0)])


def _corners(box):
    return np.array(list(itertools.product(*box.T)))


def _box(source):
    try:
        box = np.array([source["minimum"], source["maximum"]], float)
    except (ValueError, KeyError, TypeError):
        return None
    if box.shape == (2, 3) and np.isfinite(box).all() and (box[1] > box[0]).all():
        return box


def _source_hull(node, matrix, collisions):
    """GTA V bounds are bone-local in native axes, unlike glTF node pivots."""
    meta = node.get("extras", {})
    tag = meta.get("sourceJoint")
    if type(tag) is not int or "bindMatrix" not in meta:
        return None
    matches = [c for c in collisions if isinstance(c, dict) and c.get("boneTag") == tag
               and c.get("type") in ("Geometry", "GeometryBVH", "Box")]
    if len(matches) != 1:
        return None
    box = _box(matches[0])
    try:
        matrix_v = np.asarray(meta["bindMatrix"], float)
    except (TypeError, ValueError):
        return None
    if (box is None or matrix_v.shape != (3, 4) or not np.isfinite(matrix_v).all()
            or not np.allclose(matrix_v[:, :3].T @ matrix_v[:, :3], np.eye(3), atol=1.e-3)):
        return None
    world = _corners(box) @ matrix_v[:, :3].T + matrix_v[:, 3]
    return _bounds(_fit_points(matrix, world[:, [0, 2, 1]] * [1, 1, -1]))


def _compatible(box, fitted):
    if box is None:
        return False
    span = fitted[1]-fitted[0]
    shared = np.minimum(box[1], fitted[1]) - np.maximum(box[0], fitted[0])
    return ((shared > 0).all() and np.linalg.norm(box.mean(0)-fitted.mean(0)) < np.linalg.norm(span)/3
            and np.linalg.norm(box[1]-box[0]) < np.linalg.norm(span)*1.6)


def _hinge(role, fitted, source, native):
    lo, hi = fitted
    span = hi-lo
    centre = fitted.mean(0)
    if role in DOORS:
        if (("left" in role) != (centre[0] < 0)) or span[1] < span[2]*.55:
            return None, "Ambiguous side or door dimensions"
    if role in BUMPERS:
        # The donor origin can be at an arbitrary end of the contact hull.
        # Do not replace it with a differently authored bumper's local origin.
        return native, "Native bumper anchor"
    rear_edge = role == "hood"
    edge = lo[1] if rear_edge else hi[1]
    if source is not None:
        gap = np.linalg.norm(source - np.clip(source, lo, hi))
        if gap <= .22*span[1] and abs(source[1]-edge) < .4*span[1]:
            return source, "Source hinge"
    if span[1] <= 0 or np.linalg.norm(centre-native) > 1.6*np.linalg.norm(span):
        return None, "No supported hinge at this end"
    # Anonymous glTF origins often refer to the scene centre. Constrain the
    # hinge to the observed edge nearest the native pivot.
    guess = np.clip(native, lo, hi)
    guess[1] = edge
    if role not in DOORS:
        guess[0], guess[2] = centre[0], hi[2]
    return guess, "Measured panel edge"


@dataclass
class Rig:
    joints: dict = field(default_factory=dict)
    selected: dict = field(default_factory=dict)
    panes: dict = field(default_factory=dict)
    positions: dict = field(default_factory=dict)
    targets: dict = field(default_factory=dict)
    hidden: set = field(default_factory=set)
    static_vertices: dict = field(default_factory=dict)
    fixed_glass: dict = field(default_factory=dict)
    contact_panes: dict = field(default_factory=dict)
    pane_layers: dict = field(default_factory=dict)
    static_panes: set = field(default_factory=set)
    pane_traces: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    pane_lenses: dict = field(default_factory=dict)
    guides: list = field(default_factory=list)
    cabin: dict = field(default_factory=dict)

    def report(self):
        report = dict(parts=self.details, warnings=self.warnings,
                    handles={k: v.tolist() for k, v in self.positions.items() if k.startswith("handle_")},
                    collisionBounds={k: v.tolist() for k, v in self.targets.items()})
        if self.cabin:
            from collections import Counter
            report["recognisedGlass"] = [
                dict(node=i,primitive=j,vertices=dict(Counter(tags.values())))
                for (i,j),tags in sorted(self.cabin.items())]
        return report

    def apply(self, fragment, skeleton, lamps=None):
        from joint_pose import translate
        translate(fragment, skeleton, {**self.positions, **(lamps or {})}, allow_child=lambda parent, child: True)
        if self.guides:
            from window_guide import apply
            apply(fragment,skeleton,self.guides)


def _source_nodes(doc, config, placement, controls):
    from vehicle_scene import affine, compose
    from component_hints import exported
    parts = controls.get("parts", {})
    colliders = controls.get("colliders", {})
    requested = {}
    for key, name in itertools.chain(parts.items(), colliders.items()):
        if not name:
            continue
        if name in requested:
            raise ValueError(f"{name} cannot be both a visual part and another binding")
        requested[name] = key
    manual = controls.get("mode") == "manual"
    body = {}
    collision = {}
    matrices = {}
    found = set()
    hints = {}

    def walk(i, parent, owner=None, outer=None, collider=None, hint=None):
        node = doc["nodes"][i]
        matrix = compose(parent, affine(node))
        if i in matrices:
            raise ValueError("An articulated component needs an unambiguous node instance")
        matrices[i] = matrix
        name = node.get("name")
        if name in requested:
            if name in found:
                raise ValueError(f"Ambiguous source component {name}")
            found.add(name)
            role = requested[name]
            if colliders.get(role) == name:
                collider = role
                role = None
        else:
            role = None if manual else role_name(name)
            if role in parts:
                role = None
            if not manual and not role and hint is None:
                suggested = exported(name)
                if suggested and suggested not in parts:
                    if owner is None:
                        hint = suggested, i
                    elif (suggested in ("hood", "trunk") and owner[0] == suggested
                          and ("translation" in node or "matrix" in node
                               or "pivot" in node.get("extras", {}))):
                        # A collection and its nested moving lid can both
                        # describe the same end. Use the actual lid origin.
                        role = suggested
        if role:
            if role in PANELS:
                outer = (role, i)
            owner = (role, i)
        if collider is not None:
            collision[i] = collider
        elif owner is not None:
            body[i] = owner, outer
        elif hint is not None:
            hints[i] = hint
        for child in node.get("children", ()):
            walk(child, matrix, owner, outer, collider, hint)

    start = compose(placement, affine({"rotation": config["orientation"]}))
    for i in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(i, start)
    if found != set(requested):
        raise ValueError("Component nodes no longer present: " + ", ".join(sorted(set(requested)-found)))
    return body, collision, matrices, hints


def _locate_lids(by_role, visible, controls, explicit):
    """Distinguish a front luggage cover from a rear hatch by fitted geometry.

    Luggage and engine names describe usage. The native panel roles describe
    position. Only reassign a complete, unambiguous set and keep children on
    their owning skin. Never reinterpret an override or an excluded part.
    """
    lids = {"hood", "trunk"}
    if (controls.get("mode", "auto") != "auto" or lids.intersection(explicit.values())
            or any(lids.intersection(controls.get(field, {})) for field in ("parts", "pivots", "colliders"))):
        return
    centre = float(visible[:, 1].mean())
    result = {}
    for role in ("hood", "trunk"):
        parts = by_role.get(role)
        if not parts:
            continue
        core = [points for (i, _), (owner, points) in parts.items() if i == owner]
        points = np.vstack(core or [points for _, points in parts.values()])
        lo, hi = _bounds(points)[:, 1]
        if lo >= hi or lo <= centre <= hi:
            return
        end = "hood" if lo > centre else "trunk"
        if end in result:
            return
        result[end] = parts
    if result:
        for role in ("hood", "trunk"):
            by_role.pop(role, None)
        by_role.update(result)


def _bounds_by_part(doc, data, instances, materials, nodes, colliders, explicit, controls, hints, subsets=None, *, pane_lenses=None, cabin=None, matrices=None, recovery=None):
    from component_hints import confirm, door_glass
    from pane_parts import auxiliary_side, rear_quarters, cabin_ends, separate_lenses
    by_role = defaultdict(dict)
    unowned = defaultdict(dict)
    tentative = defaultdict(dict)
    loose = {}
    glass = {}
    emitters = set()
    helpers = defaultdict(list)
    hull = []
    for i, transform, wheel in instances:
        if wheel:
            if i in colliders:
                raise ValueError("A wheel cannot also be a collision guide")
            continue
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        index = mesh.get("_source_primitives", range(len(mesh["primitives"])))
        for j, part in zip(index, mesh["primitives"], strict=True):
            raw = rows(doc, data, part["attributes"]["POSITION"], "VEC3", (5126,))
            xyz = _fit_points(transform, raw)
            if not np.isfinite(xyz).all():
                raise ValueError("Invalid source component bounds")
            if i in colliders:
                helpers[colliders[i]].append(_bounds(xyz))
                continue
            hull.append(_bounds(xyz))
            key = i, j
            material = materials[part["material"]]
            if material["shader"] == f"{GLASS_SHADER:08x}":
                glass[key] = xyz
            elif material.get("role")=="light" and any(material.get("emission") or ()):
                emitters.add(key)
            if key in explicit:
                by_role[explicit[key]][key] = (i, xyz)
            elif i in nodes:
                (role, root), outer = nodes[i]
                if role in PANES and materials[part["material"]]["shader"] != f"{GLASS_SHADER:08x}":
                    if outer is None:
                        continue
                    role, root = outer
                by_role[role][key] = (root, xyz)
            elif i in hints:
                role, root = hints[i]
                tentative[role][key] = (root, xyz)
            else:
                loose[key] = xyz,materials[part["material"]].get("role")
                side = auxiliary_side(doc["nodes"][i].get("name"))
                if side and materials[part["material"]]["shader"] == f"{GLASS_SHADER:08x}":
                    unowned[side][key] = (i,xyz)
    lenses = separate_lenses(by_role,PANES,nodes,emitters,controls,explicit)
    if pane_lenses is not None:
        pane_lenses.update(lenses)
    by_role.update(rear_quarters(unowned,by_role,controls,explicit))
    visible = _bounds(np.vstack(hull)) if hull else None
    if visible is not None:
        confirmed = confirm(tentative, visible, by_role)
        for role, parts in confirmed.items():
            for i, _ in parts:
                nodes[i] = hints[i], hints[i]
        by_role.update(confirmed)
        door_glass(by_role, glass, visible, controls, explicit, nodes)
        _locate_lids(by_role, visible, controls, explicit)
        from door_shells import recover
        if subsets is None:
            subsets = {}
        cabin_ends(by_role,glass,visible,controls,explicit,nodes,doc,data,subsets)
        recover(by_role,loose,visible,controls,explicit,doc,data,subsets)
        from lid_recovery import recover as recover_lids
        recover_lids(by_role,loose,visible,controls,explicit,nodes,matrices,doc,data,
                     subsets,{} if recovery is None else recovery)
        if cabin is not None:
            import cabin_panes
            cabin.update(cabin_panes.recover(by_role,glass,visible,controls,explicit,nodes,
                                             doc,data,subsets,materials=materials))
    return by_role, {k: _bounds(np.vstack(v)) for k, v in helpers.items()}, visible


def _pivot(node, matrix):
    point = node.get("extras", {}).get("pivot")
    if point is None:
        point = [0, 0, 0]
    if not isinstance(point, (tuple, list)) or len(point) != 3 or not all(
            isinstance(x, (float, int)) and np.isfinite(x) for x in point):
        return None
    return _fit_points(matrix, point)


def panel_pivot(doc, matrices, roots, fitted):
    """Use a shared authored origin for separately exported panel skins."""
    origins = [_pivot(doc["nodes"][i], matrices[i]) for i in sorted(roots)]
    if not origins or any(point is None for point in origins):
        return None
    if len(origins) == 1:
        return origins[0]
    # Compare in scene units. Ambiguous hinges must still use the fitted
    # edge, never a midpoint between two different pivots.
    if np.linalg.norm(np.ptp(origins, axis=0)) > 1e-4*np.linalg.norm(fitted[1]-fitted[0]):
        return None
    return np.mean(origins, axis=0)


def _pane_centre(xyz):
    # Exclude tiny disconnected mirror or indicator inclusions when finding
    # the movable pane plane. Plane fitting is refined in vehicle_glass.
    low, high = np.quantile(xyz, [.02, .98], axis=0)
    return (low+high)*.5


def _window_parent(name, table, skeleton):
    bone = table[name]
    parent = skeleton[bone["parent"]]
    return parent["name"] if parent["name"] == name+"_mover" else name


def _collision_target(role, fitted, source, guides, default):
    if role in guides:
        if not _compatible(guides[role], fitted):
            raise ValueError(f"The selected {role} collision guide does not overlap its visual part")
        return guides[role], "Selected collision mesh bounds"
    if _compatible(source, fitted):
        # Reject huge padding from exported collision primitives. An outer
        # limit on each axis prevents non-contact parts catching a scrape.
        box = np.clip(source, fitted[0], fitted[1])
        if role in BUMPERS:
            # Thin or incomplete source hulls can stop inside the grille.
            # The independent spring cage follows the outer moving skin.
            # Retain the hull on the other five sides. Explicit guides win.
            end = int(role == "front_bumper")
            box[end, 1] = fitted[end, 1]
            return box, "Source collision bounds with outer skin contact"
        return box, "Source collision bounds"
    return default, "Visual bounds"


def _split_door(role, parts, visible, rig, doc, data):
    """Keep disconnected centre trim and opposite-side islands off an automatic door."""
    from glb_geometry import primitive_streams
    from vehicle_glass import _components
    sign = -1 if "left" in role else 1
    inner = (visible[1, 0] - visible[0, 0]) * .1
    result = {}
    detached = 0
    for key, (root, points) in parts.items():
        lateral = points[:, 0]*sign
        if not (lateral < inner).any():
            result[key] = root, points
            continue
        i, j = key
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        index = list(mesh.get("_source_primitives", range(len(mesh["primitives"])))).index(j)
        faces = primitive_streams(doc, data, mesh["primitives"][index])[-1]
        stationary, moving = set(), set()
        for triangles in _components(points, faces):
            (stationary if max(lateral[triangles]) < inner else moving).update(triangles)
        if stationary:
            detached += len(stationary)
            if moving:
                rig.static_vertices[key] = stationary
        if moving:
            result[key] = root, points[sorted(moving)]
    if detached:
        rig.warnings.append(f"{role}: {detached} isolated centre or opposite-side vertices left on body.")
    return result


def _panel_subset(parts, role, visible, explicit, warnings):
    """A child with full-body geometry does not belong to a small moving part."""
    core = [points for (i, _), (owner, points) in parts.items() if i == owner]
    if not core or role not in PANELS or explicit:
        return parts
    box = _bounds(np.vstack(core))
    length = visible[1, 1] - visible[0, 1]
    result = {}
    for key, (root, points) in parts.items():
        low, high = _bounds(points)[:, 1]
        if (key[0] != root and (high-low) > length*.65
                and (high-low) > 2*(box[1, 1]-box[0, 1])):
            warnings.append(f"{role}: body-sized trim kept on the chassis.")
            continue
        result[key] = (root, points)
    return result


def _fit_ends(f, rig, table, links, visible, controls):
    """Translate bumper cages and children together using actual contact limits."""
    from collision_fit import read_envelope
    envelope = read_envelope(f)[1]
    length = envelope[1, 1]-envelope[0, 1]
    for role, name in BUMPERS.items():
        if role not in links or role in controls.get("pivots", {}):
            continue
        end = int(role == "front_bumper")
        target = rig.targets.get(name, visible)
        delta = target[end, 1] - envelope[end, 1]
        if abs(delta) >= length*.2:
            rig.warnings.append(f"{role}: no compatible end contact. Original bumper origin retained.")
            continue
        pivot = np.array(table[name]["pivot"])
        pivot[1] += delta
        rig.positions[name] = pivot
        if role in rig.details:
            rig.details[role].update(pivot=pivot.tolist(), basis="Longitudinal contact edge")
        else:
            rig.details[role] = dict(anchor=name, pivot=pivot.tolist(), primitives=0,
                                     basis="Contact only, no detachable source skin")


def _manual(role, pivot, bounds):
    if np.linalg.norm(pivot - np.clip(pivot, *bounds)) > .3 * np.linalg.norm(bounds[1]-bounds[0]):
        raise ValueError(f"{role}: pivot lies outside the selected panel")
    return pivot, "Explicit pivot"


def _handle(rig, name, fitted, doc, nodes, matrices, table):
    """Use a matching handle only on its owning door, never an opposite-side prop."""
    handle = name.replace("door_", "handle_")
    bone = table.get(handle)
    if not bone or bone["parent"] != table[name]["index"]:
        return
    matches = []
    for i, (_, outer) in nodes.items():
        node = doc["nodes"][i]
        label = re.sub(r"__vf_[0-9]+$", "", node.get("name", "").lower())
        if not outer or DOORS.get(outer[0]) != name or label != handle:
            continue
        point = _pivot(node, matrices[i])
        if point is None or point[0]*bone["pivot"][0] <= 0:
            continue
        if np.linalg.norm(point - np.clip(point, *fitted)) <= np.linalg.norm(fitted[1]-fitted[0])*.1:
            matches.append(point)
    if len(matches) == 1:
        rig.positions[handle] = matches[0]
    elif len(matches) > 1:
        rig.warnings.append(f"{handle}: ambiguous. Retained native door-relative grip.")


def _pane_slider(rig, grid, skeleton, bone, role, inherited):
    """Leave the native lift at its animated rest transform, fit its free pane.

    The game re-applies the original local lift translation when the window
    state is initialized. Moving that joint moves even a correctly skinned
    closed sheet out of the aperture. A passive trim child follows the pane.
    Independently attached descendants or more than one sheet on a rail
    need the existing constrained fit instead.
    """
    name, j = bone["name"], bone["index"]
    if (role not in PANES or not role.startswith("window_") or name!=role+"_mover" or
            name not in rig.positions or role in rig.positions or role in rig.static_panes or
            rig.details[role].get("joint")!=role or grid.bones[j,4]==0xffff):
        return
    children = [b for b in skeleton if b["parent"]==j]
    if len(children)!=1 or children[0]["name"]!=role:
        return
    leaf = children[0]["index"]
    if grid.bones[leaf,4]!=0xffff:
        return
    for extra in skeleton:
        if extra["parent"]!=leaf:
            continue
        i = extra["index"]
        if (tuple(grid.bones[i,1:5])!=(leaf,0xffff,0xffff,0xffff)
                or extra["name"] in rig.positions or extra["name"] in rig.targets
                or any(b["parent"]==i for b in skeleton)):
            return
    region = int(grid.bones[j,2])
    if not 0<=region<len(grid.blocks):
        return
    supported = grid.decode(grid.project(region, inherited[None]))[0]
    if not np.isfinite(supported).all() or np.linalg.norm(supported-inherited)>.001:
        return
    # Positions are absolute. Keeping the parent implicit preserves its local
    # pose even under a translated door, intermediate door card or body.
    rig.positions[role] = rig.positions.pop(name)
    rig.details[role]["liftRest"] = inherited.tolist()


def _constrain_anchors(rig, grid, skeleton, controls):
    """Keep automatic pivots representable after damage.

    Shared body cells are immovable. A tall vehicle on a low donor can
    need the closest supported attachment, especially for a hatch. Preserve
    local window geometry by keeping its unlinked leaf at the requested pose.
    """
    override = controls.get("pivots", {})
    by_anchor = {d["anchor"]: role for role, d in rig.details.items() if "anchor" in d}
    deltas = {}
    for bone in skeleton:
        name, j, parent = bone["name"], bone["index"], bone["parent"]
        if name not in rig.positions and parent not in deltas:
            continue
        origin = np.asarray(bone["pivot"])
        inherited = origin + deltas.get(parent, 0)
        if name in by_anchor and name.endswith("_mover"):
            _pane_slider(rig, grid, skeleton, bone, by_anchor[name], inherited)
        target = rig.positions.get(name, inherited)
        data = grid.bones[j]
        if data[4] != 0xffff and (name in by_anchor or name.startswith(("mirror_", "handle_"))):
            region = int(data[2])
            # Independent regions are translated later, so only consider
            # anchors on the body or a door that shares its corners.
            owner = skeleton[grid.blocks[region, 6]]["name"]
            if region == 0 or owner.startswith("door_"):
                nearest = grid.decode(grid.project(region, target[None]))[0]
                error = np.linalg.norm(nearest-target)
                if error > .001:
                    role = by_anchor.get(name)
                    if role in override:
                        raise ValueError(f"{role}: pivot lies outside the native damage region")
                    rig.warnings.append(f"{name}: fitted to nearest native damage cell ({error*100:.1f} cm). "
                                        "Review the pivot or choose a closer donor.")
                    if role is not None:
                        rig.details[role].update(pivot=nearest.tolist(), requestedPivot=target.tolist(),
                                                 limitMetres=round(float(error), 6))
                        if name == role+"_mover":
                            rig.positions[role] = target
                    target = rig.positions[name] = nearest
        deltas[j] = target - origin


def plan(doc, data, config, ref, f, materials, damage, *, rear_contact=None):
    from complex_drawable import scene_instances
    controls = options(config)
    if controls.get("mode") == "legacy" or config.get("retain_donor_windows"):
        return None
    rig = Rig()
    skeleton = ref["drawable"]["skeleton"]
    table = {bone["name"]: bone for bone in skeleton}
    groups = read_groups(f, skeleton)
    links = panel_links(skeleton, groups, damage.regions)
    shared = getattr(damage, "windows", None)
    windows = {name: key for key, name in window_links(f, skeleton, common=shared).items()}
    if rear_contact is not None:
        # Only reuse an existing physical child after
        # checking its matching Medium and High fracture maps. No user option.
        rear_group = groups.get("windscreen_r")
        if (not rear_group or rear_group["parent"] != "chassis"
                or rear_group["children"] != [rear_contact] or rear_contact in read_windows(f.v)
                or "windscreen_r" in windows):
            raise ValueError("Invalid fixed rear contact")
        windows["windscreen_r"] = rear_contact
    stationary = {}
    inferred_doors = {}
    instances = scene_instances(doc, config, ref, with_nodes=True)
    explicit = assignments(doc, config, instances)
    placement = scene_instances(doc, config, ref, placement_only=True)
    nodes, guides, matrices, hints = _source_nodes(doc, config, placement, controls)
    subsets = {}
    recovery = {}
    by_role, boxes, visible = _bounds_by_part(doc, data, instances, materials, nodes, guides, explicit,
                                              controls, hints, subsets, pane_lenses=rig.pane_lenses, cabin=rig.cabin,
                                              matrices=matrices, recovery=recovery)
    from pane_parts import native_support, rear_support
    rear = rear_support(by_role,nodes,visible)
    stationary_subsets = {}
    rig.hidden.update(guides)
    if set(controls.get("colliders", {})) != boxes.keys():
        raise ValueError("Every collision guide must contain a mesh")
    collisions = doc.get("extras", {}).get("collisionBounds", [])
    if not isinstance(collisions, list):
        collisions = []
    fitting = controls.get("collision", "fit") == "fit"
    if fitting and visible is not None:
        hulls = [_source_hull(doc["nodes"][i], matrix, collisions)
                 for i, matrix in matrices.items() if doc["nodes"][i].get("name", "").lower() == "chassis"]
        source = hulls[0] if len(hulls) == 1 else None
        body, reason = _collision_target("chassis", visible, source, boxes, visible)
        # A shell hull often stops short of the end caps. Preserve the
        # source lateral/vertical padding but include the visible bumpers.
        if "chassis" not in boxes:
            body[:, 1] = visible[:, 1]
        rig.targets["chassis"] = body
        rig.details["chassis"] = dict(collision=reason)
    supports, leaves, tracks = {}, {}, {}
    for role, parts in by_role.items():
        supplied = role in explicit.values() or any(role in controls.get(k, {}) for k in ("parts", "pivots", "colliders"))
        parts = _panel_subset(parts, role, visible, supplied, rig.warnings)
        pane = role in PANES
        root_ids = {i for i, _ in parts.values()}
        if (pane and role not in windows) or (not pane and role not in links):
            if supplied:
                raise ValueError(f"Selected donor has no matching native joint for {role}")
            if pane:
                for key in parts:
                    outer = nodes.get(key[0], (None,None))[1]
                    if role=="windscreen_r" and rear=="trunk":
                        ids = subsets.get((role,key))
                        if ids is None:
                            stationary[key] = rear
                        else:
                            stationary_subsets[key] = rear,ids
                    elif outer is not None:
                        stationary[key] = outer[0]
            rig.warnings.append(f"{role}: no compatible native part. Kept on its enclosing panel or body.")
            continue
        name, anchor = ((role, _window_parent(role, table, skeleton)) if pane else links[role])
        if role == "windscreen_r" and rear and not supplied:
            support = native_support(role,groups,links)
            if support and support != rear:
                # A rear-deck hinge can sweep a vertical cabin pane through
                # the body and break it as soon as the player opens the lid.
                rig.static_panes.add(role)
                if rear == "trunk":
                    for key in parts:
                        ids = subsets.get((role,key))
                        if ids is None:
                            stationary[key] = rear
                        else:
                            stationary_subsets[key] = rear,ids
                rig.warnings.append(f"{role}: native glass belongs to {support}. Kept with the source {rear}.")
                continue
        if (role.startswith("window_quarter_") and not supplied
                and all(i not in nodes for i in root_ids)
                and groups[name]["parent"] != "chassis"):
            rig.static_panes.add(role)
            rig.warnings.append(f"{role}: body pane cannot follow the donor door. Kept on the body.")
            continue
        bone = table[name]
        if bone["index"] not in damage.regions:
            if supplied:
                raise ValueError(f"No native damage mapping for {name}")
            rig.warnings.append(f"{role}: missing deformation region. Retained static geometry.")
            continue
        if role in DOORS and not supplied:
            parts = _split_door(role, parts, visible, rig, doc, data)
            if not parts:
                rig.warnings.append(f"{role}: no geometry on the specified side.")
                continue
            root_ids = {i for i, _ in parts.values()}
        from pane_parts import separate, bind_fixed
        parts,fixed = separate(role,parts,doc,data,supplied,subsets)
        if fixed:
            root_ids = {i for i, _ in parts.values()}
        xyz = np.vstack([v for _, v in parts.values()])
        fitted = _bounds(xyz)
        pivot = panel_pivot(doc, matrices, root_ids, fitted)
        source = None
        if len(root_ids) == 1:
            i, = root_ids
            source = _source_hull(doc["nodes"][i], matrices[i], collisions)
        if role in controls.get("pivots", {}):
            pivot = np.array(controls["pivots"][role], float)
        native = np.array(table[anchor]["pivot"])
        if pane:
            target = _pane_centre(xyz)
            reason = "Fitted pane"
            if role in controls.get("pivots", {}):
                target, reason = _manual(role, pivot, fitted)
            if role.startswith("window_") and (("_l" in role) != (target[0] < 0)):
                target, reason = None, "Pane side disagrees with source geometry"
        else:
            target, reason = _hinge(role, fitted, pivot, native)
            if role in controls.get("pivots", {}) and target is not None:
                target, reason = _manual(role, pivot, fitted)
        if target is None or np.linalg.norm(target-native) > np.linalg.norm(visible[1]-visible[0])*.25:
            if supplied:
                raise ValueError(f"{role}: invalid pivot. Review its mesh, origin and selected donor")
            rig.warnings.append(f"{role}: {reason}. Review the native pivot before enabling movement.")
            continue
        for key in parts:
            used = subsets.get((role,key))
            if used is not None:
                # A paint, trim or glass primitive can span several openings.
                # Partition complete islands on the original vertex indices.
                owners = rig.fixed_glass.setdefault(key,{})
                if any(i in owners for i in used):
                    raise ValueError("A source vertex has more than one native owner")
                owners.update(dict.fromkeys(used.tolist(),name))
            elif pane:
                rig.panes[key] = name
            else:
                rig.selected[key] = role
        if fixed:
            rig.fixed_glass.update(bind_fixed(anchor, table, skeleton, damage.regions, fixed))
            # The original whole-panel hull also included these inserts.
            source = None
        if not pane:
            rig.joints[role] = name
        if role not in BUMPERS or role in controls.get("pivots", {}):
            rig.positions[anchor] = target
        detail = dict(joint=name, anchor=anchor, pivot=target.tolist(), basis=reason, primitives=len(parts))
        if role in recovery:
            detail["ownership"] = recovery[role]
        if fixed:
            detail["fixedGlassVertices"] = sum(len(rows) for rows in fixed.values())
            detail["fixedGlassJoints"] = sorted({joint for key in fixed for joint in rig.fixed_glass[key].values()})
        if fitting:
            owner = name if pane or role in DOORS else anchor
            box, origin = _collision_target(role, fitted, source, boxes, fitted)
            if pane and role not in boxes:
                # The source collider may have been exported only for the
                # exposed part of a roll-up sheet. Align the actual glass,
                # keeping explicit, independently selected guides intact.
                from pane_parts import contact_sheet
                sheet = contact_sheet(parts)
                rig.contact_panes[name] = sheet
                rig.pane_layers[name] = xyz
                origin = "Imported pane surface"
                box = _bounds(sheet)
            if (box[1]-box[0] > 1.e-5).all():
                rig.targets[owner] = box
                detail["collision"] = origin
                if role in DOORS and not supplied and origin == "Visual bounds":
                    inferred_doors[role] = xyz
        if role in DOORS:
            _handle(rig, name, fitted, doc, nodes, matrices, table)
        rig.details[role] = detail
        if not supplied and controls.get("mode", "auto") == "auto":
            if role in DOORS:
                opaque = []
                tracks[role] = {}
                for (i, j), (_, xyz_part) in parts.items():
                    mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
                    indices = list(mesh.get("_source_primitives", range(len(mesh["primitives"]))))
                    mat = materials[mesh["primitives"][indices.index(j)]["material"]]
                    if mat["shader"] != f"{GLASS_SHADER:08x}" and mat.get("role") != "light":
                        opaque.append(xyz_part)
                        tracks[role][i,j] = parts[i,j]
                if opaque:
                    supports[role] = np.vstack(opaque)
            elif pane and role.startswith("window_"):
                from pane_parts import contact_sheet
                leaves[role] = contact_sheet(parts)
                tracks[role] = parts
    if controls.get("mode","auto") == "auto":
        for role in ("hood","trunk"):
            if role in links and role not in by_role and role not in controls.get("parts",{}):
                rig.warnings.append(f"{role}: no independent source skin confirmed. "
                                    "Check the component root or separate the panel in the source model.")
    from pane_parts import frame_modes
    frame_modes(rig, supports, leaves)
    # Do not let the geometric fallback put unowned glass on an
    # independently opening, invisible donor panel. Explicit assignments
    # above and panes with an actual moving source owner take precedence.
    for name in windows:
        owner = native_support(name,groups,links)
        if name not in rig.details and owner in links and owner not in rig.joints:
            rig.static_panes.add(name)
    for key,(owner,ids) in stationary_subsets.items():
        if owner in rig.joints:
            rig.fixed_glass.setdefault(key,{}).update(dict.fromkeys(ids.tolist(),rig.joints[owner]))
    for key, owner in stationary.items():
        if owner in rig.joints and key not in rig.panes:
            rig.selected[key] = owner
    for role in PANELS + PANES:
        if (controls.get("parts", {}).get(role) or role in controls.get("pivots", {})
                or role in boxes or role in explicit.values()) and role not in rig.details:
            raise ValueError(f"Missing or incompatible source geometry for {role}")
    if fitting and visible is not None and controls.get("mode", "auto") == "auto":
        _fit_ends(f, rig, table, links, visible, controls)
        from end_contacts import fit as fit_contacts
        fit_contacts(f,skeleton,rig,controls)
    from pane_parts import bind_printed_grids
    bind_printed_grids(rig,doc,data,materials,matrices,explicit,controls)
    _constrain_anchors(rig, damage.grid, skeleton, controls)
    if fitting and tracks:
        import window_guide
        window_guide.plan(doc,data,f,skeleton,rig,groups,damage,tracks,subsets,windows)
    if inferred_doors:
        from door_contact import fit
        fit(f, skeleton, rig, inferred_doors)
    return rig
