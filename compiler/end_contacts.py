"""Fit retained peripheral contacts to an imported vehicle's closed shell.

The hinge translates with the source pivot. A latch, plate, lock and cargo
opening belong to the opposite edge. Preserve their native offsets there.
"""
import re

import numpy as np


def edge_shift(old, new, end, length):
    """Align the longitudinal closure edge while preserving its depth."""
    delta = new[end,1] - old[end,1]
    if abs(delta) >= .2*length:
        return None
    return float(delta)


def clearance(native, fitted, hull, end):
    """Only take up lost clearance. Never extend a pipe or enlarge a boot."""
    sign = 2*end-1
    inset = max(0.,sign*(native[end,1]-hull[end,1]))
    extension = sign*(hull[end,1]-fitted[end,1]) + inset
    return -sign*max(0.,extension)


def _merge(boxes):
    if not boxes:
        return None
    return np.array([np.min([b[0] for b in boxes],0),np.max([b[1] for b in boxes],0)])


def offsets(pivots, parents, contacts, envelope, body, panels, manual):
    """Calculate absolute shifts from the native pose, not from a moved parent."""
    length = envelope[1,1]-envelope[0,1]
    centre = envelope[:,1].mean()
    changes = {}

    def shift(key, delta):
        if key in pivots and delta is not None and abs(delta)<length*.2:
            changes[key] = delta

    for lid in ("boot","bonnet"):
        if lid in manual or lid not in contacts:
            continue
        native = contacts[lid]
        end = int(native[:,1].mean()>centre)
        # Native labels can be reversed on rear- and mid-engine cars.
        if lid in panels:
            target = panels[lid]
            if (target[:,1].mean()>centre)!=end:
                continue
        else:
            # Even without a separate source lid, a retained cargo socket
            # can sit beyond the new body. Keep its original bumper inset.
            target = native.copy()
            target[:,1] += clearance(envelope,body,native,end)
        delta = edge_shift(native,target,end,length)
        if delta is None:
            continue
        for key in (lid+"_lock",lid+"_latch",lid+"_breakin"):
            if parents.get(key) in (lid,"chassis"):
                shift(key,delta)
        for key,owner in parents.items():
            if owner==lid and re.fullmatch(r"plate_[fr]|platelight[0-9]*",key):
                shift(key,delta)
        if lid=="boot" and "cargo_volume" in contacts:
            # This volume is fixed to the chassis. Maintain its separation
            # from the moving lid, including cars with a front luggage bay.
            amount = clearance(native,target,contacts["cargo_volume"],end)
            for key in ("cargo_volume","body_storage","ik_trunk_handle"):
                if parents.get(key)=="chassis" and amount:
                    shift(key,amount)

    # Move a detachable tailpipe as a unit. Do not move the engine,
    # suspension, or any intermediate section that crosses the wheelbase.
    branches = {}
    for key,box in contacts.items():
        if not key.startswith("exhaust_pipe") or box[1,1]>=centre:
            continue
        root = key
        visited = set()
        while parents.get(root,"").startswith("exhaust_pipe"):
            if root in visited:
                raise ValueError("Invalid tailpipe parent")
            visited.add(root)
            root = parents[root]
        branches.setdefault(root,[]).append(box)
    for root,boxes in branches.items():
        shape = _merge(boxes)
        if shape[0,1]<body[0,1] and root not in manual:
            shift(root,float(body[0,1]-shape[0,1]))
    return changes


_END_TRIM = re.compile(r"plate_[fr]|wing(?:_[lr][fr])?|spoiler|splitter_[fr]")


def _trim_target(name, box, parents, reserved, envelope, body):
    """Refit a single uncovered end contact, leaving hinges and lamps alone.

    A retained fender, wing or plate can be mounted on the chassis itself.
    Fitting the bumper then leaves a second contact beyond the entire import.
    Never fit a second time under a moved or explicitly assigned ancestor.
    """
    owner = name
    seen = set()
    while owner != "chassis":
        if owner in seen or owner in reserved or owner not in parents:
            return
        seen.add(owner)
        owner = parents[owner]
    centre = envelope[:, 1].mean()
    if box[0, 1] <= centre <= box[1, 1]:
        return
    end = int(box[0, 1] > centre)
    delta = edge_shift(box, body, end, envelope[1, 1] - envelope[0, 1])
    if delta is None or (2*end - 1)*delta >= -1.e-5:
        return
    # Keep the inboard edge of a wide overlapping contact where it is.
    # A thin plate outside the import needs its full thickness, not a cut.
    fitted = box.copy()
    if name.startswith("plate_"):
        fitted[:, 1] += delta
    else:
        fitted[end, 1] += delta
        if fitted[0, 1] >= fitted[1, 1]:
            return
    return fitted


def fit(fragment, skeleton, rig, controls):
    from physics_pose import _physical_parts, _box, _world_box

    _,envelope,frames,shapes,groups = _physical_parts(fragment,skeleton)
    contacts = {}
    for name,g in groups.items():
        if name not in ("bonnet","boot","cargo_volume") and not name.startswith("exhaust_pipe"):
            continue
        box = _merge([_world_box(_box(fragment,shapes[i]),frames[i])
                      for i in g["children"] if fragment.v[shapes[i]+16]==4])
        if box is not None:
            contacts[name] = box
    pivots = {b["name"]:np.asarray(b["pivot"],float) for b in skeleton}
    parents = {b["name"]:skeleton[b["parent"]]["name"] for b in skeleton if b["parent"] is not None}
    manual = {rig.details[role]["anchor"] for role in controls.get("pivots",{})
              if "anchor" in rig.details.get(role,{})}
    adjustments = offsets(pivots,parents,contacts,envelope,rig.targets["chassis"],rig.targets,manual)
    for name,delta in adjustments.items():
        if name not in rig.positions:
            pos = pivots[name].copy()
            pos[1] += delta
            rig.positions[name] = pos

    if "chassis" in controls.get("colliders", {}):
        return
    reserved = (set(rig.positions) | set(rig.targets) | set(rig.joints.values()) | manual)
    for name, group in groups.items():
        if not _END_TRIM.fullmatch(name) or len(group["children"]) != 1:
            continue
        i, = group["children"]
        # The longitudinal interval must be independently adjustable.
        basis = frames[i, :3]
        if (fragment.v[shapes[i]+16] != 4 or
                not np.allclose(basis, np.rint(basis), atol=1.e-5, rtol=0)):
            continue
        box = _world_box(_box(fragment, shapes[i]), frames[i])
        fitted = _trim_target(name, box, parents, reserved, envelope, rig.targets["chassis"])
        if fitted is not None:
            rig.targets[name] = fitted
