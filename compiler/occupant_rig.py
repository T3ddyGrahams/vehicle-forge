"""Fit supported cabin assemblies without changing seat routes or native IK."""
import numpy as np


TARGETS = {"rear_left": "seat_dside_r", "rear_right": "seat_pside_r",
           "accelerator": "gas_mover", "brake": "brake_mover"}
FRONT = {"left": ("lf", "dside"), "right": ("rf", "pside")}


def options(cfg):
    value = cfg.get("cabin", {})
    if not isinstance(value, dict) or set(value) - (set(TARGETS) | {"mode"}):
        raise ValueError("Invalid native cabin settings")
    if value.get("mode", "auto") not in ("auto", "original", "legacy"):
        raise ValueError("Choose automatic, original or legacy cabin anchors")
    for key in set(value) & set(TARGETS):
        target = value[key]
        if (value.get("mode", "auto") != "auto" or not isinstance(target, list) or len(target) != 3
                or not all(type(x) in (float, int) and abs(x) <= 4. for x in target)):
            raise ValueError("Choose automatic fitting and a finite native position for " + key)
    return value


def _branch(bones, table, root, allowed, required):
    # A renamed or unsupported layout must not move nearby controls.
    base = table.get(root)
    if base is None or base.get("parent") is None or bones[base["parent"]]["name"].casefold() not in {"interior", "chassis"}:
        return False
    indices = {base["index"]}
    found = set()
    for b in bones:
        if b.get("parent") in indices:
            if b["name"] not in allowed:
                return False
            indices.add(b["index"])
            found.add(b["name"])
    return found | {root} if required <= found else set()


def front_joints(bones, side):
    """Return only independent front seat targets, never translate a shared bench twice."""
    corner, role = FRONT[side]
    marker, base = f"seat_{role}_f", f"seat_base_{corner}"
    found = [b for b in bones if b["name"]==marker]
    rails = [b for b in bones if b["name"]==base]
    if len(found)!=1 or len(rails)>1:
        return ()
    seat = found[0]
    parent = seat.get("parent")
    if parent is None or any(b.get("parent")==seat["index"] for b in bones):
        return ()
    if (rails and rails[0].get("parent")==parent
            and not any(b.get("parent")==rails[0]["index"] for b in bones)):
        return seat, rails[0]
    # The body can own an independent leaf instead of a paired seat base.
    # Require an unambiguous chain through seat hardware to a fixed cabin.
    by_id={b["index"]:b for b in bones}
    if len(by_id)!=len(bones):
        return ()
    seen=set()
    while parent in by_id and parent not in seen:
        seen.add(parent)
        part=by_id[parent]
        if part["name"].casefold() in {"chassis","interior"}:
            return (seat,)
        if part["name"] not in {"seat_base_lf_mover","seat_base_rf_mover","seat_base_lf","seat_base_rf"}:
            break
        parent=part.get("parent")
    return ()


def fit(bones, cfg, details, offsets, steering, anchors):
    controls = options(cfg)
    mounts = {}
    if controls.get("mode", "auto") != "auto" or "cabin" not in details:
        return mounts
    table = {bone["name"]: bone for bone in bones}
    lower, upper = np.asarray(details["cabin"])
    middle = (upper[0]+lower[0])*.5
    limit = min(details["wheelbase"]/4, details["track"]/2)
    warnings = details["warnings"]
    source = details.get("auxiliaryMarkers", {})
    driver = table.get("seat_dside_f")

    def origin(name):
        return np.asarray(table[name]["pivot"])

    def valid(role, name, target):
        if (np.any(target < lower) or np.any(target > upper)
                or np.linalg.norm(target-origin(name)) > limit):
            return False
        if role.startswith("rear_"):
            front = "seat_dside_f" if role == "rear_left" else "seat_pside_f"
            side = role.removeprefix("rear_")
            return (front in table and (target[0] < middle) == (origin(name)[0] < middle)
                    and target[1] < (origin(front)+offsets.get(side, 0))[1])
        return (driver is not None and (target[0] < middle) == (origin(driver["name"])[0] < middle)
                and target[1] > (origin(driver["name"])+offsets.get("left", 0))[1])

    if steering is not None:
        wheel = origin("steeringwheel")
        column = {"steer_reach_mover", "steer_rake_mover", "steeringcolumn", "steeringwheel"}
        if _branch(bones, table, "steer_parent", column, {"steeringwheel", "steeringcolumn"}):
            delta = np.asarray(steering)-wheel
            target = origin("steer_parent")+delta
            if (target >= lower).all() and (target <= upper).all():
                mounts["steer_parent"] = target.tolist()
            else:
                warnings.append("Steering column origin outside cabin. Only the wheel pivot follows the source.")
            details["steeringDisplacement"] = delta.tolist()

    if not anchors:
        if controls.keys() & TARGETS.keys():
            raise ValueError("Enable seat fitting before editing cabin anchors")
        return mounts
    for side, delta in offsets.items():
        corner, role = FRONT[side]
        root = f"seat_base_{corner}_mover"
        required = {f"seat_base_{corner}", f"seat_{role}_f"}
        children = required | {f"mod_seat_{role}_f_attach", f"seat_recline_{corner}_mover",
                               f"seat_back_{corner}"}
        if hardware := _branch(bones, table, root, children, required):
            # The title replays seat travel on the mover joints. A shift in
            # their bind transforms disappears as soon as the seat is used.
            # Keep those animation tracks native. Move each fixed child in
            # its parent space once, including the trim and backrest anchors.
            # seat_group already supplies the independent marker/base pair.
            direct = {part["name"] for part in front_joints(bones, side)}
            for name in sorted(hardware - direct):
                if not name.endswith("_mover"):
                    mounts[name] = (origin(name) + delta).tolist()
        else:
            if len(front_joints(bones,side))==1:
                warnings.append(f"{side}: independent seat marker. Shared or separate seat hardware stays native.")
            else:
                warnings.append(f"{side}: seat rail hierarchy unavailable. Using verified sibling joints.")

    for role, name in TARGETS.items():
        manual = role in controls
        rear = role.startswith("rear_")
        targets = source.get(name, [])
        if rear:
            supported = _branch(bones, table, name, set(), set())
        else:
            pedals = {"gas"} if role == "accelerator" else {"brake", "break"}
            supported = (_branch(bones, table, name, pedals, set()) and
                         any(b["name"] in pedals and b["parent"] == table[name]["index"] for b in bones))
        if not supported:
            if manual:
                raise ValueError(f"No compatible native cabin joint for {role}")
            if targets:
                warnings.append(f"{role}: no matching native anchor in this layout.")
            continue
        if manual:
            pos = np.asarray(controls[role], float)
        elif len(targets) == 1:
            pos = np.asarray(targets[0], float)
        elif targets:
            warnings.append(f"{role}: ambiguous source markers. Kept native position.")
            continue
        elif not rear and "left" in offsets and driver and origin(driver["name"])[0] < middle:
            # Preserve the measured seat-to-foot relationship if neither
            # pedal nor a separate foot anchor was exported.
            pos = origin(name) + offsets["left"]
        else:
            continue
        if not valid(role, name, pos):
            if manual:
                raise ValueError(f"{role}: position outside this native cabin or seating row")
            warnings.append(f"{role}: incompatible marker. Kept native position.")
            continue
        mounts[name] = pos.tolist()
    return mounts
