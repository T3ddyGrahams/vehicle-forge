"""Animation and DCC group hints. Geometry must confirm an ambiguous label."""
import re

import numpy as np


def motion_label(name):
    """Object#Material identifies a surface, not an animation group.

    Descendants of such a group still inherit the real parent. Do not
    match either a location before '#' or a shader suffix after it.
    Keep numbered labels such as door_left#3 available as hints.
    """
    text = str(name)
    return "" if "#" in text and not text.partition("#")[2].isdigit() else text


def exported(name):
    """Match complete group labels, not embedded material or vehicle names."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", motion_label(name))
    key = re.sub("[^a-z0-9]+", "_", words.casefold()).strip("_")
    stem = re.sub(r"(?:_(?:vf|animation|anim|pivot|hinge|\d+))+$", "", key)
    if re.search(r"(?:^|_)(?:tail_?gate|boot|hatch|trunk(?:_lid)?|lift_?gate|deck_?lid|luggage_(?:lid|cover)|frunk)$", stem):
        return "trunk"
    if re.search(r"(?:^|_)(?:hood|bonnet|engine_(?:lid|cover))$", stem):
        return "hood"
    door = re.search(r"(?:^|_)door_(?:(front|rear)_)?(l|r|left|right)$", stem)
    if door:
        role = "door_left" if door[2].startswith("l") else "door_right"
        return role + ("_rear" if door[1] == "rear" else "")
    return None


def extents(arrays):
    lows,highs = zip(*((pts.min(0),pts.max(0)) for pts in arrays))
    return np.array([np.min(lows,axis=0),np.max(highs,axis=0)])


def confirm(tentative, visible, resolved):
    """Keep mirrored side panels and single, central end covers only.

    Use scene-relative coordinates for raw glTF and the fitted compiler scene.
    Assess the entire parent group, including each separately exported skin.
    A numbered 'hood' can contain the whole car. A named 'door' can be a
    single handle, or even an identical piece on the opposite side.
    """
    if not tentative:
        return {}
    span = visible[1] - visible[0]
    if min(span) <= 0:
        return {}
    def relative(parts):
        return (extents(pts for _,pts in parts.values())-visible.mean(0))/span

    boxes = {role:relative(parts) for role,parts in tentative.items()
             if parts and role not in resolved}
    result = {}
    for role in ("hood","trunk"):
        if role not in boxes:
            continue
        a,b = boxes[role]
        w,length,height = b-a
        if (a[0] < 0 < b[0] and w > .32 and a[1]*b[1] > 0
                and max(abs(a[1]),abs(b[1])) > .3 and max(length,height) > .12):
            result[role] = tentative[role]

    for suffix in ("","_rear"):
        left,right = "door_left"+suffix, "door_right"+suffix
        if left not in boxes or right not in boxes:
            continue
        a = boxes[left].copy()
        a[:,0] = -boxes[left][::-1,0]
        b = boxes[right]
        if np.max(np.abs(a-b)) > .08:
            continue
        if any(lo[0] <= .1 or hi[0] < .3 or not .1 < hi[1]-lo[1] < .55
               or hi[2]-lo[2] < .3 for lo,hi in (a,b)):
            continue
        if suffix:
            # Do not let a front door or a re-export of it count twice.
            front = result.get("door_left") or resolved.get("door_left")
            if not front or relative(front)[:,1].mean() <= a[:,1].mean():
                continue
        result.update({k:tentative[k] for k in (left,right)})
    return result


def _side_surface(xyz, door, centre, side):
    # Reject handles, mirrors, thin decals and centre or mixed-side meshes.
    low, high = xyz.min(0), xyz.max(0)
    width, length, height = high-low
    door_length, door_height = (door[1]-door[0])[1:]
    if (min(length,height) <= 0 or width >= height
            or not .36*door_length <= length <= 1.1*door_length
            or not .19*door_height <= height <= .72*door_height
            or low[2] < door[0,2]+.32*door_height
            or min((low[0]-centre)*side,(high[0]-centre)*side) <= 0):
        return None
    return np.array([low, high])


def door_glass(resolved, glass, visible, controls, explicit, nodes):
    """Recognize the two upper glass openings in a matched pair of doors.

    A glTF export can keep a door shell, one or both glass skins and the
    mirror under the same animation root. Preserve the mirror and trim on
    that root. Only a near-coincident loose skin may join a resolved sheet.
    """
    if controls.get("mode","auto") != "auto" or not glass:
        return
    protected = set(explicit.values())
    for k in ("parts","colliders","pivots"):
        protected.update(controls.get(k,{}))
    centre = visible[:,0].mean()
    claimed = {key for parts in resolved.values() for key in parts}
    loose = glass.keys()-claimed
    for end, suffix in (("f",""),("r","_rear")):
        pair = [("door_left"+suffix,"window_l"+end,-1),
                ("door_right"+suffix,"window_r"+end,1)]
        if any(door not in resolved or role in resolved or role in protected or door in protected
               for door,role,_ in pair):
            continue
        choices = {}
        edges = []
        for door,role,side in pair:
            panels = resolved[door]
            opaque = [pts for key,(_,pts) in panels.items() if key not in glass]
            if not opaque:
                break
            bounds = extents(opaque)
            all_bounds = extents(pts for _,pts in panels.values())
            if np.ptp(bounds[:,2]) < .3*np.ptp(visible[:,2]):
                break
            sheets = {}
            for key in sorted(panels.keys() & glass.keys()):
                box = _side_surface(glass[key],all_bounds,centre,side)
                if box is not None:
                    sheets[key] = box
            if not sheets:
                break
            main = max(sorted(sheets),key=lambda k:np.prod(np.ptp(sheets[k],axis=0)[1:]))
            area = sheets[main]
            tolerance = .08*min(np.ptp(area,axis=0)[1:])
            if any(np.max(np.abs(box-area))>tolerance for box in sheets.values()):
                break
            root = panels[main][0]
            selected = {k:(k[0],glass[k]) for k in sorted(sheets)}
            for key in sorted(loose):
                v = glass[key]
                if (key[0] not in nodes and np.max(np.abs(np.array([v.min(0),v.max(0)])-area))<=tolerance):
                    selected[key] = key[0],v
            choices[role] = selected,root
            edges.append(area[:,1:])
        if len(choices)!=2 or np.max(np.abs(edges[0]-edges[1])) > .08*np.linalg.norm(np.ptp(edges[0],axis=0)):
            continue
        for door,role,_ in pair:
            selected,root = choices[role]
            for key in selected:
                resolved[door].pop(key,None)
                nodes.setdefault(key[0],((door,root),(door,root)))
                loose.discard(key)
            resolved[role] = selected
