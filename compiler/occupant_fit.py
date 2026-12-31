"""Source-space front seat fitting for the native marker/base joint pairs.

Oriented glTF coordinates are X right, Y up, Z rear. All safety checks and
the diagnostic pose use fitted vehicle metres (X right, Y forward, Z up).
"""
import re
import numpy as np

from vehicle_scene import affine
from glb_geometry import rows


PAIRS = {"left": ("seat_dside_f", "seat_base_lf"),
         "right": ("seat_pside_f", "seat_base_rf")}
AXES = np.array([[1.,0,0], [0,0,-1.], [0,1.,0]])
JOINT = re.compile(r"seat_(?:[dp]side_f|[lr]f)|(?:driver|passenger)_seat(?:_anchor)?")
# Stable GTA V skeleton tags identify renamed front marker nodes.
SEAT_TAGS = {20012:"seat_dside_f",59562:"seat_pside_f"}
CUSHION = re.compile(r"(?:^|_)(?:seat|seats|cushion)(?:_|$)")
REAR = re.compile(r"(?:^|_)(?:rear|backseat|belt|[dp]side_r|[lr]r)(?:_|$)")


def _xyz(value):
    point = np.asarray(value, dtype=float)
    if point.shape != (3,) or not np.isfinite(point).all():
        raise ValueError("Invalid occupant coordinates")
    return point


def _scene(doc, cfg):
    # Some source dummies have no mesh. Walk the selected scene just like
    # scene_nodes, retaining the orientation of parents and empty nodes.
    active = set()
    def visit(i, parent, names=""):
        if i in active:
            raise ValueError("Cycle in occupant hierarchy")
        active.add(i)
        node = doc["nodes"][i]
        matrix = parent @ affine(node)
        yield node, matrix, names
        for child in node.get("children", ()):
            yield from visit(child, matrix, names+"_"+_label(node.get("name","")))
        active.remove(i)
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        yield from visit(i, np.asarray(affine({"rotation":cfg["orientation"]})))


def _label(name):
    return re.sub("[^a-z0-9]+","_",name.lower()).strip("_")


AUXILIARY = {
    "seat_dside_r": "seat_dside_r", "seat_pside_r": "seat_pside_r",
    "seat_lr": "seat_dside_r", "seat_rr": "seat_pside_r",
    "rear_left_seat": "seat_dside_r", "rear_right_seat": "seat_pside_r",
    "brake_pedal": "brake_mover", "pedal_brake": "brake_mover", "brake_mover": "brake_mover",
    "accelerator_pedal": "gas_mover", "gas_pedal": "gas_mover", "gas_mover": "gas_mover"}


def _interior(doc, data, cfg, frame, cabin, warnings, auxiliary):
    joints, seats, interior = [], [], []
    for node, transform, ancestors in _scene(doc,cfg):
        label = _label(node.get("name",""))
        extra = node.get("extras")
        extra = extra if isinstance(extra,dict) else {}
        tag = extra.get("sourceJoint")
        if type(tag)==int:
            label = SEAT_TAGS.get(tag,label)
        if JOINT.fullmatch(label) or label in AUXILIARY:
            # Forge GTA V exports bake each source bone into its vertices.
            # pivot is the converted marker. bindMatrix still uses Z up.
            pivot = extra.get("pivot")
            if pivot is None and "mesh" not in node:
                pivot = (0.,0.,0.)
            if pivot is not None:
                try:
                    raw = _xyz(pivot)
                    if "sourceJoint" in extra and "bindMatrix" in extra:
                        bind = np.asarray(extra["bindMatrix"],dtype=float)
                        if bind.shape != (3,4) or not np.allclose(AXES @ raw,bind[:,3],atol=1e-5):
                            raise ValueError("inconsistent GTA V seat bind")
                    oriented = (transform @ np.r_[raw,1.])[:3]
                    if label in AUXILIARY:
                        fitted = (frame @ np.r_[oriented,1.])[:3]
                        auxiliary.setdefault(AUXILIARY[label], []).append(fitted.tolist())
                    else:
                        joints.append((label,raw,oriented))
                except (ValueError,TypeError):
                    warnings.append(f"Ignored malformed source joint {label}")
        if "mesh" not in node:
            continue
        mesh = doc["meshes"][node["mesh"]]
        name = ancestors+"_"+label+"_"+_label(mesh.get("name",""))
        candidate = CUSHION.search(name) and not REAR.search(name)
        world = frame @ transform
        for prim in mesh["primitives"]:
            pts = np.asarray(rows(doc,data,prim["attributes"]["POSITION"],"VEC3",(5126,)))
            native = pts @ world[:3,:3].T + world[:3,3]
            inside = native[np.all((native >= cabin[0]) & (native <= cabin[1]),axis=1)]
            if len(inside):
                interior.append(inside)
                if candidate:
                    seats.append(inside)
    return joints, seats, np.vstack(interior) if interior else np.empty((0,3))


def _seat_geometry(seats, pivot, track, span, mid):
    # Require a labelled, laterally separated cushion cluster. Reject belts,
    # narrow accessories and a cloud combining both front and rear rows.
    if not seats:
        return None
    pts = np.vstack(seats)
    pts = pts[(np.sign(pts[:,0]-mid)==np.sign(pivot[0]-mid)) & (abs(pts[:,1]-pivot[1]) < span/4)]
    if len(pts)<20:
        return None
    low, high = np.percentile(pts,[3,97],axis=0)
    width, length, height = high-low
    if not (track/8 < width < track/2 and span/16 < length < span/3 and height > 0):
        return None
    # Same lower-cushion segmentation as the Studio estimate. Take its
    # upper surface instead of placing the root inside the cushion.
    cushion = pts[pts[:,2] <= low[2]+.38*height]
    if len(cushion)<10:
        return None
    result = np.median(cushion,axis=0)
    result[2] = np.percentile(cushion[:,2],90)
    return result


def _manual(entry, candidates, enabled):
    if not entry:
        return False
    confidence = entry.get("confidence","")
    if confidence == "Source seat joint":
        # Old editor builds preserved this tag even after an XYZ edit.
        # A preview never enabled for compilation isn't an active override.
        # A rotated raw pivot is still a generated marker.
        return enabled and bool(candidates) and not any(
            np.allclose(_xyz(entry["position"]), xyz, atol=1e-5, rtol=0)
            for _, raw, oriented in candidates for xyz in (raw, oriented))
    return not confidence.startswith(("Estimated","Low","Automatic"))


def _offline(record, role, vehicle, doc, center, frame, steering, interior, track):
    """Report estimates from an existing layout clip. Never rewrite game IK."""
    if vehicle is None:
        return
    try:
        from offline_passenger import load
        result = load(vehicle,doc,role)
        if result is None:
            return
        style, points = result
        joints = {k:center+frame[:3,:3] @ _xyz(v) for k,v in points.items()}
    except (ImportError, OSError, TypeError, KeyError, ValueError, IndexError, np.linalg.LinAlgError):
        return  # Offline animation references are optional.
    sample = record["referenceClip"] = {"style":style,"role":role}
    for key in ("Head","L_Foot","R_Foot","L_Hand","R_Hand"):
        at = joints.get("SKEL_"+key)
        if at is None:
            continue
        if key.endswith("Hand"):
            if role=="driver" and steering is not None:
                sample[key+"ToWheelCenter"] = float(np.linalg.norm(at-steering))
            continue
        column = interior[np.max(abs(interior[:,:2]-at[:2]),axis=1) < track/10]
        if len(column):
            if key=="Head":
                sample["headJointToUpperSurface"] = float(np.max(column[:,2])-at[2])
            else:
                sample[key+"ToLowerSurface"] = float(at[2]-np.min(column[:,2]))

def automatic_seats(doc, data, cfg, reference, *, steering=None, vehicle=None):
    """Return editable seats plus build diagnostics. Never change input data."""
    from complex_drawable import scene_instances
    from seat_group import steering_position
    from occupant_rig import front_joints
    placement = np.asarray(scene_instances(doc,cfg,reference,placement_only=True))
    frame = placement.copy()
    frame[:3,:] = AXES @ placement[:3,:]
    inverse = np.linalg.inv(frame)
    def fitted(pos):
        return (frame @ np.r_[_xyz(pos),1.])[:3]
    mounts = {m["bone"]:_xyz(m["centre"]) for m in reference["wheel_mounts"]}
    left = np.mean([mounts["wheel_l"+k] for k in "fr"], axis=0)
    right = np.mean([mounts["wheel_r"+k] for k in "fr"], axis=0)
    front = np.mean([mounts["wheel_"+k+"f"] for k in "lr"], axis=0)
    rear = np.mean([mounts["wheel_"+k+"r"] for k in "lr"], axis=0)
    track = min(mounts["wheel_r"+k][0]-mounts["wheel_l"+k][0] for k in "fr")
    span = front[1]-rear[1]
    if min(track,span)<=0:
        raise ValueError("Invalid native axle envelope for occupant fitting")
    # These are rejection boundaries, never offsets applied to a seat.
    # An automatic adjustment may not jump across an axle or a seat row.
    limit = float(min(span/4,track/2))
    mid = (right[0]+left[0])/2
    cabin = np.array([[left[0],rear[1],min(front[2],rear[2])-track/2],
                      [right[0],front[1],max(front[2],rear[2])+track]])
    warnings, limits, sides, preview = [], {}, {}, {}
    report = dict(sides=sides, warnings=warnings, limits=limits, cabin=cabin.tolist(),
                  wheelbase=float(span),track=float(track), drivingSide="unknown")
    auxiliary = report["auxiliaryMarkers"] = {}
    joints, seats, interior = _interior(doc,data,cfg,frame,cabin,warnings,auxiliary)
    if len(interior):
        report["interiorBounds"] = [interior.min(0).tolist(), interior.max(0).tolist()]
    def side_for(x):
        return "left" if x < mid else "right"
    skeleton = reference["drawable"]["skeleton"]
    def find(name):
        matches = [bone for bone in skeleton if bone["name"]==name]
        return matches[0] if len(matches)==1 else None
    def in_cabin(target):
        return (np.all(target>=cabin[0]) and np.all(target<=cabin[1])
                and (not len(interior) or interior[:,2].min() <= target[2] <= interior[:,2].max()))
    if steering is None:
        steering = steering_position(doc,data,cfg,reference)
    wheel = find("steeringwheel")
    if steering is not None:
        steering = _xyz(steering)
        report["steeringTarget"] = steering.tolist()
        report["drivingSide"] = side_for(steering[0])
    else:
        drivers = [fitted(p) for name,_,p in joints if name in ("seat_dside_f","driver_seat","driver_seat_anchor")]
        if len(drivers)==1:
            report["drivingSide"] = side_for(drivers[0][0])
    driver = find("seat_dside_f")
    native_driver = side_for(_xyz(driver["pivot"])[0]) if driver else None
    mismatch = report["drivingSide"] not in (native_driver,"unknown")
    if mismatch:
        auxiliary.clear()
        warnings.append("Source driving side differs from native layout. Native seat routing retained.")
    verified_wheel = (steering is not None and wheel and not mismatch
                      and in_cabin(steering) and np.linalg.norm(steering-wheel["pivot"])<=limit)
    if verified_wheel and "steering_target" not in cfg:
        limits["steering"] = limit
    if steering is not None and not verified_wheel:
        warnings.append("Steering target is outside the compatible native cabin or layout.")
    for side in sorted(PAIRS,key=lambda key:key!=native_driver):
        record = sides[side] = {"method":"donor"}
        group = front_joints(skeleton,side)
        if not group:
            warnings.append(f"{side}: expected seat marker and base as sibling leaves or a verified independent cabin marker")
            continue
        record["joints"] = [part["name"] for part in group]
        donor = _xyz(group[0]["pivot"])
        record["donor"] = donor.tolist()
        candidates = [j for j in joints if side_for(fitted(j[2])[0])==side]
        edit = cfg.get("seat_preview",{}).get(side)
        manual = _manual(edit,candidates,cfg.get("apply_seat_anchors",False))
        if manual:
            chosen, method = fitted(edit["position"]), "manual"
        elif mismatch or side_for(donor[0])!=side:
            continue
        else:
            chosen, method = None, None
            if len(candidates)==1:
                chosen,method = fitted(candidates[0][2]),"joint"
                if not in_cabin(chosen) or np.linalg.norm(chosen-donor)>limit:
                    warnings.append(f"{side}: source seat marker outside cabin or fit envelope")
                    chosen = None
            elif len(candidates)>1:
                warnings.append(f"{side}: ambiguous source seat joints")
            if chosen is None:
                chosen,method = _seat_geometry(seats,donor,track,span,mid),"cushion"
            if chosen is None and not candidates and verified_wheel and side==native_driver and len(interior):
                # Translate the existing donor seat-to-steering relation only
                # if the source cabin actually surrounds the predicted seat.
                estimate = donor + steering - _xyz(wheel["pivot"])
                nearby = interior[np.max(abs(interior[:,:2]-estimate[:2]),axis=1)<track/8]
                if len(nearby) and nearby[:,2].min()<estimate[2]<nearby[:,2].max():
                    chosen,method = estimate,"steeringEstimate"
            if (chosen is None and not candidates and side!=native_driver
                    and sides.get(native_driver,{}).get("method")=="steeringEstimate"):
                from grip_regions import companion
                other = companion(doc,data,cfg,frame,sides[native_driver]["target"])
                if other is not None and side_for(other[0][0])==side:
                    chosen, record["supportPair"] = other
                    method = "pairedCushion"
            if chosen is None or not in_cabin(chosen) or np.linalg.norm(chosen-donor)>limit:
                warnings.append(f"{side}: no reliable front seat target. Keeping native seat.")
                continue
            if side==native_driver and verified_wheel:
                reach = steering-chosen
                record["seatToWheel"] = reach.tolist()
                if not (abs(reach[0]) < track/8 and 0 < reach[1] < span/3 and 0 < reach[2] < track/2):
                    warnings.append(f"{side}: inconsistent driver seat and steering reach. Keeping native seat.")
                    continue
            limits[side] = limit
        record.update(method=method,target=chosen.tolist(),delta=(chosen-donor).tolist())
        if manual:
            preview[side] = dict(edit)
        else:
            preview[side] = dict(position=(inverse@np.r_[chosen,1.])[:3].tolist(),
                                 yaw=(edit or {}).get("yaw",0),confidence="Automatic "+method)
        role = "driver" if side==native_driver else "passenger"
        _offline(record,role,vehicle,doc,chosen,frame,steering,interior,track)
    return preview, report
