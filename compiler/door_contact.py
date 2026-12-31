"""Fit inferred door contacts without stretching them over mirrors and glass."""
import numpy as np


def lower_shell(points, pane, native_door, native_pane):
    """Measure the solid part of a door and preserve the donor's frame type.

    A door collection often contains the mirror, seals and a decorative frame.
    A single convex hull spanning them would turn a protrusion into the
    thickness of the whole door. The independently movable glass is a better
    reference for the beltline than a percentage of the body height.
    """
    base = pane[0, 2]
    box = np.array([points.min(0), points.max(0)])
    lower = points[points[:, 2] <= base]
    span = box[1]-box[0]
    height = pane[1, 2]-base
    original = native_pane[1, 2]-native_pane[0, 2]
    if (len(lower) < 3 or min(span) <= 0 or height <= 0 or original <= 0
            or not box[0, 2] < base < box[1, 2]
            or np.ptp(lower[:, 1]) < .5*span[1]
            or np.ptp(lower[:, 0]) < 1.e-5
            or np.ptp(lower[:, 2]) < .5*(base-box[0, 2])):
        return None
    # The donor mesh can include the window frame, or end just above
    # the beltline. Keep its overlap with the separate glass in pane units.
    reach = (native_door[1, 2]-native_pane[0, 2])/original
    if reach < .5:
        top = base + np.clip(reach, 0, .5)*height
        box[1, 2] = min(box[1, 2], top)
        solid = lower
    else:
        # Keep the header of a framed door, including the inward slope.
        header = points[points[:, 2] >= base + height*.5]
        solid = np.concatenate((lower, header))
    box[:, 0] = solid[:, 0].min(), solid[:, 0].max()
    return box


def limit_sweep(shape, native, old_hinge, new_hinge):
    """Keep the contact at the latch inside the original hinge's reach.

    On a donor with an independent door contact, the assembly's visual box
    can extend into the next panel. Only trim the free end. The opposite
    edge can include the hinge wrap, and a shorter skin must not grow.
    """
    distance = np.abs(native[:, 1]-old_hinge[1])
    end = int(np.argmax(distance))
    if distance[end] <= 0 or distance[1-end] >= .5*distance[end]:
        return shape
    reach = native[end, 1]-old_hinge[1]
    if reach*(2*end-1) <= 0:
        return shape
    limit = new_hinge[1]+reach
    fitted = shape.copy()
    fitted[end, 1] = min(shape[end, 1],limit) if end else max(shape[end, 1],limit)
    if fitted[1, 1] <= fitted[0, 1]:
        return shape
    return fitted


def fit(fragment, skeleton, rig, inferred):
    """Restrict the fallback to a door and its verified sliding glass child."""
    from physics_pose import _physical_parts, _world_box, _box

    _, _, frames, shapes, groups = _physical_parts(fragment, skeleton)

    def contact(name):
        children = groups[name]["children"]
        if len(children) != 1:
            return None
        index = children[0]
        if fragment.v[shapes[index]+16] != 4:
            return None
        return _world_box(_box(fragment, shapes[index]), frames[index])

    pivots = {b["name"]: b["pivot"] for b in skeleton}
    for role, points in inferred.items():
        detail = rig.details[role]
        door = detail["joint"]
        panes = [name for name in rig.contact_panes if name in rig.targets
                 and name in groups and groups[name]["parent"] == door
                 and rig.details.get(name, {}).get("anchor") == name+"_mover"]
        if len(panes) != 1:
            continue
        name, = panes
        native, glass = contact(door), contact(name)
        if native is None or glass is None:
            continue
        shape = lower_shell(points, rig.targets[name], native, glass)
        if shape is None:
            continue
        anchor = detail["anchor"]
        supported = limit_sweep(shape, native, pivots[anchor], rig.positions[anchor])
        if not np.allclose(supported, rig.targets[door], atol=1e-5, rtol=0):
            rig.targets[door] = supported
            detail["collision"] = "Lower door shell and native glass overlap"
            if supported is not shape:
                gap = float(np.max(np.abs(supported[:, 1]-shape[:, 1])))
                if gap > 1e-5:
                    detail["latchLimitMetres"] = round(gap, 6)
