"""Map editable seat anchors to verified native sibling joints."""
import numpy as np

def anchor_offsets(doc,cfg,reference):
    from complex_drawable import scene_instances
    placement=np.array(scene_instances(doc,cfg,reference,placement_only=True))
    bones=reference["drawable"]["skeleton"]
    # The editor expresses neutral seat positions relative to template
    # seating markers, in oriented glTF coordinates (X, Y up, Z rear).
    out={}
    for side,seat in cfg.get("seat_preview",{}).items():
        name={"left":"seat_dside_f","right":"seat_pside_f"}[side]
        bone,=(b for b in bones if b["name"]==name)
        x,y,z,_=placement@np.r_[seat["position"],1.]
        out[side]=(np.array([x,-z,y])-bone["pivot"]).tolist()
    if not out:raise ValueError("Set a seat anchor before enabling native seat translation")
    return out



def steering_instance(doc,cfg):
    """Compatibility query for a uniquely named single mesh."""
    from steering_geometry import selection
    group,_=selection(doc,None,cfg)
    nodes={i for i,j in group}
    if len(nodes)!=1:return None
    return next(iter(nodes)),next(iter(group.values()))[0]


def steering_primitives(doc,data,cfg):
    """The same original primitive selectors are used on every native LOD."""
    from steering_geometry import selection
    from grip_regions import Owners
    return Owners(selection(doc,data,cfg)[0])


def steering_component(doc,data,cfg):
    from steering_geometry import selection
    return selection(doc,data,cfg)[1]


def steering_target(doc, data, cfg):
    """Resolve an explicit source target or the centre of the fitted grip."""
    if "steering_target" in cfg:
        value=np.asarray(cfg["steering_target"],dtype=float)
        if value.shape!=(3,) or not np.isfinite(value).all():
            raise ValueError("Invalid steering target coordinates")
        return value.tolist()
    from steering_geometry import fit_ring
    pts=steering_component(doc,data,cfg)
    ring=fit_ring(pts) if pts is not None else None
    return ring[0].tolist() if ring is not None else None


def steering_position(doc,data,cfg,reference):
    from complex_drawable import scene_instances
    target=steering_target(doc,data,cfg)
    if target is None:return None
    placement=np.asarray(scene_instances(doc,cfg,reference,placement_only=True))
    x,y,z,_=placement@np.r_[target,1.]
    return [float(x),float(-z),float(y)]


def steering_orientation(doc,data,cfg,reference):
    """Map the grip plane with the inverse transpose of the actual vehicle fit."""
    from complex_drawable import scene_instances
    matrix=np.asarray(scene_instances(doc,cfg,reference,placement_only=True))
    if "steering_normal" in cfg:
        source=np.asarray(cfg["steering_normal"],dtype=float)
        if source.shape!=(3,) or not np.isfinite(source).all() or np.linalg.norm(source)<1e-8:
            raise ValueError("Invalid steering plane normal")
    else:
        from steering_geometry import fit_ring
        pts=steering_component(doc,data,cfg)
        ring=fit_ring(pts) if pts is not None else None
        if ring is None:return None
        source=ring[1]
    fitted=np.linalg.solve(matrix[:3,:3].T,source)
    normal=fitted[[0,2,1]]*[1,-1,1]
    normal/=np.linalg.norm(normal)
    wheel=[b for b in reference["drawable"]["skeleton"] if b["name"]=="steeringwheel"]
    if len(wheel)!=1:return None
    donor=np.asarray(wheel[0]["bind_matrix"]).reshape(4,4)[:3,:3]
    if normal@donor[1]<0:normal=-normal
    # The donor wheel rotates about its local Y axis. Preserve lateral roll.
    x=donor[0]-normal*(donor[0]@normal)
    if np.linalg.norm(x)<1e-6:return None
    x/=np.linalg.norm(x)
    return np.array([x,normal,np.cross(x,normal)]).tolist()


def yaw_matrix(degrees):
    if not np.isfinite(degrees) or abs(degrees)>30:
        raise ValueError("Seat yaw is outside the experimental +/-30 degree range")
    t=np.deg2rad(degrees);c,s=np.cos(t),np.sin(t)
    return np.array([[c,s,0],[-s,c,0],[0,0,1.]])


def translate(section, bones, offsets, base, steering=None, steering_rotation=None, seat_yaws=None, automatic_limit=None, *, mounts=None):
    from reference_fragment import FragmentView
    from joint_pose import translate as translate_joints
    from occupant_rig import front_joints
    def limit(key):
        value=(automatic_limit or {}).get(key,.35)
        if not isinstance(value,(int,float)) or not np.isfinite(value) or value<0:
            raise ValueError("Invalid occupant displacement limit")
        return value
    positions={}
    rotations={}
    for side,xyz in offsets.items():
        delta=np.asarray(xyz,dtype=float)
        if delta.shape!=(3,) or not np.isfinite(delta).all() or np.linalg.norm(delta)>limit(side):
            raise ValueError("Seat offset outside test envelope")
        group=front_joints(bones,side)
        if not group:
            raise ValueError(f"No independent or unambiguous seat joint for {side}")
        yaw=(seat_yaws or {}).get(side,0)
        turn=yaw_matrix(yaw)
        pivot=np.asarray(group[0]["pivot"])
        for b in group:
            positions[b["name"]]=pivot+delta+(np.asarray(b["pivot"])-pivot)@turn
            if yaw:rotations[b["name"]]=np.asarray(b["bind_matrix"]).reshape(4,4)[:3,:3]@turn
    if steering is not None:
        matches=[b for b in bones if b["name"]=="steeringwheel"]
        target=np.asarray(steering,dtype=float)
        if len(matches)!=1 or target.shape!=(3,) or not np.isfinite(target).all():
            raise ValueError("Missing or invalid steering target")
        if np.linalg.norm(target-np.asarray(matches[0]["pivot"]))>limit("steeringwheel"):
            raise ValueError("Steering target outside test envelope")
        positions["steeringwheel"]=target
    fragment=FragmentView(bytearray(section),b"")
    if mounts:
        # All children retain their relative coordinates. Explicit seat and
        # wheel targets are absolute, so they do not get a second offset.
        positions.update({name: np.asarray(target) for name, target in mounts.items()})
        translate_joints(fragment, bones, positions, allow_child=lambda parent, child: True)
    else:
        translate_joints(fragment,bones,positions)
    from joint_pose import rotate_leaf
    for name,rotation in rotations.items():rotate_leaf(fragment,bones,name,rotation)
    if steering_rotation is not None:
        rotate_leaf(fragment,bones,"steeringwheel",steering_rotation)
    return bytes(fragment.v)
