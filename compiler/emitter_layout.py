"""Shared source-space layout for independently addressable native lamps."""
from collections import Counter
import re
import numpy as np
from vehicle_scene import affine, compose
from lamp_pose import targets


JOINTS = tuple(stem+"_"+side+end for stem,end in (
    ("headlight",""),("headlight_hi",""),("taillight",""),("brakelight",""),
    ("reversinglight",""),("indicator","f"),("indicator","r")) for side in "lr")


# Optional joints must own their own cover and no unrelated children.
# Only an identified surface or an explicit edit can move a joint.
OPTIONAL = {"platelight": ("plate","center"), "platelight1": ("plate","center"),
            "interiorlight": ("interior","center"), "taillight_m": ("tail","center"),
            "brakelight_m": ("brake","center"), "drlight_lf": ("daytime","left"),
            "drlight_rf": ("daytime","right"), "indicator_lm": ("side","left"),
            "indicator_rm": ("side","right")}


# Additional contacts are usable only when the panel-aware surface pass
# selected that exact controller. A bare leaf is valid on some split lamps.
SECONDARY = {
    stem+"_m"+suffix: (role, "center")
    for stem,role in (("brakelight","brake"),("taillight","tail"),("reversinglight","reverse"))
    for suffix in ("","1","2") if stem+"_m"+suffix not in OPTIONAL
}
SECONDARY.update({
    "indicator_"+side+end+suffix: ("left" if side=="l" else "right",)*2
    for side in "lr" for end in "mfr" for suffix in ("1","2")
})
# A middle contact may be on either side. Its parent assembly, not
# its numeric suffix, identifies it. Only a verified owner can move it.
SECONDARY.update({"drlight_mf"+suffix: ("daytime","center") for suffix in ("","1","2","3")})
OPTIONAL.update(SECONDARY)


def _surface_owners(owners, emitters, switches, cfg, assemblies=None):
    """Use the same panel and circuit as the visible switched triangles.

    Source-channel ranking can select a larger chip on a fixed bumper
    before a moving lid is known. A rejected chip cannot own the light
    on the lid, even if it won that earlier ranking. Grouping by actual
    socket also keeps several LED islands on a single electrical source.
    """
    from collections import defaultdict
    sources = defaultdict(list)
    locked = set()
    displaced = set()
    for name,key in list(owners.items()):
        if any(key in cfg.get(field,{}) for field in ("light_positions","headlamp_aim","inactive_lamp_edits")):
            locked.add(name)
            continue
        if key in switches and switches[key].get("joint")!=name:
            del owners[name]
            displaced.add(name)
    for key,signal in switches.items():
        name = signal.get("joint")
        if (name and signal.get("mode")=="switch" and not signal.get("sharedSwitch")
                and key in emitters and name not in locked
                and (name in OPTIONAL or name in JOINTS)):
            sources[name].append(key)
    from emitter_groups import projection
    for name,keys in sources.items():
        if assemblies is not None and len(keys)>1:
            centre = projection(keys, emitters, switches)
            if centre is not None:
                if owners.get(name) not in keys:
                    owners[name] = min(keys)
                assemblies[name] = (centre, tuple(sorted(keys)))
        if owners.get(name) in keys:
            continue
        if len(keys)==1 and keys[0] not in owners.values():
            owners[name] = keys[0]
    # Do not invent a projector at the midpoint of two disjoint sections.
    return displaced


def _contact_ok(name, bone, bones, counts, confirmed):
    if bone.get("parent") is None:
        return False
    children = [c["name"] for c in bones if c.get("parent")==bone.get("index")]
    if name in SECONDARY and not confirmed:
        return False
    if not children:
        return confirmed and name in SECONDARY
    own = {name+"_glass"}
    if name in SECONDARY and name.startswith("indicator_"):
        own.add(name[:-1]+"_glass")
    return len(children)==1 and children[0] in own and counts[children[0]]==1


def punctual_spots(doc, cfg, *, default_reach=None):
    """Read only reachable spot sources accepted by the Studio simulator."""
    lamps = (doc.get("extensions") or {}).get("KHR_lights_punctual",{}).get("lights",())
    if not lamps:
        return
    visited = set()
    def visit(i, parent):
        if i in visited:
            return
        visited.add(i)
        node = doc["nodes"][i]
        matrix = np.asarray(compose(parent,affine(node)))
        index = (node.get("extensions") or {}).get("KHR_lights_punctual",{}).get("light")
        if type(index) is int and 0 <= index < len(lamps):
            record = lamps[index]
            if record.get("type") == "spot":
                cone = record.get("spot",{})
                inner,outer = np.degrees([cone.get("innerConeAngle",0.),cone.get("outerConeAngle",np.pi/4)])
                color = np.asarray(record.get("color",np.ones(3)),float)
                power = float(record.get("intensity",1.))
                reach = float(record["range"]) if "range" in record else default_reach
                x,y,z = -matrix[:3,2]
                if (color.shape==(3,) and np.all((0<=color)&(color<=1)) and 0<=inner<outer<=90
                        and np.isfinite([power,*matrix.ravel()]).all() and power>=0
                        and (reach is None or np.isfinite(reach) and reach>0)
                        and np.linalg.norm([x,y,z])>1.e-9):
                    angles = tuple(np.degrees([np.arctan2(x,-z),np.arctan2(y,np.hypot(x,z))]))
                    yield (i, tuple(matrix[:3,3]), angles, tuple(color),
                           dict(inner=inner,outer=outer,power=power,reach=reach))
        for child in node.get("children",()):
            yield from visit(child,matrix)
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        yield from visit(i,affine({"rotation":cfg["orientation"]}))


def _source_name(node):
    return re.sub(r"__vf_\d+$","",node.get("name","").lower())


def _source_pivots(doc,cfg):
    """Converted GTA V pivots are already global. glTF joints are local."""
    rotation = np.asarray(affine({"rotation":cfg["orientation"]}))
    joints = {i for skin in doc.get("skins",[]) for i in skin.get("joints",[])}
    def visit(i,parent,side_panel=False):
        node = doc["nodes"][i]
        matrix = np.asarray(compose(parent,affine(node)))
        name = _source_name(node)
        side_panel = side_panel or bool(re.search(r"(?:^|[_ .-])(?:door|mirror)(?:$|[_ .-])",name))
        # A mirror repeater may use the very same GTA V joint name as
        # the bumper signal, even when it is the only one in the source.
        if name in JOINTS and not (side_panel and name.startswith("indicator_")):
            extra = node.get("extras") or {}
            point = None
            if isinstance(extra,dict) and "sourceJoint" in extra and "pivot" in extra:
                try:
                    xyz = np.asarray(extra["pivot"],float)
                    if xyz.shape==(3,):
                        point = rotation[:3,:3]@xyz
                except (TypeError,ValueError):
                    pass
            elif i in joints or "mesh" not in node or "translation" in node or "matrix" in node:
                point = matrix[:3,3]
            if point is not None and np.isfinite(point).all():
                yield name,point
        for child in node.get("children",[]):
            yield from visit(child,matrix,side_panel)
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        yield from visit(i,rotation)


def _spot_owner(doc, spot, lamps):
    """Match an active node instance, never the light definition or a nearby beam."""
    from vehicle_lighting import joint_name
    node,point,angles,color,params = spot
    yaw,pitch = np.radians(angles)
    if not (params["power"]>0 and any(color) and np.cos(yaw)*np.cos(pitch)>1.e-6):
        return None
    explicit = _source_name(doc["nodes"][node])
    hits = set()
    for key,lamp in lamps.items():
        if key.partition(":")[0]!=str(node) or lamp.get("role") not in ("low","high"):
            continue
        if lamp.get("side") not in ("left","right"):
            return None
        name = joint_name(lamp)
        if explicit in JOINTS and explicit!=name:
            return None
        # A named joint may be behind its lens. For a plain mesh the
        # measured emitter itself must coincide with the authored origin.
        if explicit==name or _same_origin(lamp.get("position"),point):
            hits.add(name)
    return next(iter(hits)) if len(hits)==1 else None


def _same_origin(position, point):
    return (position is not None and np.shape(position)==(3,) and
            np.allclose(position,point,rtol=8*np.finfo(np.float32).eps,atol=1.e-6))


def authored_optics(doc,cfg,contacts,lamps=None):
    """An authored socket can coincide exactly with the inferred primary."""
    for spot in punctual_spots(doc,cfg):
        node,_,angles,color,params = spot
        if not (params["power"]>0 and any(color)):
            continue
        # An independently rear-facing cone cannot supply the forward
        # high beam. A lateral cone that straddles both halves is ambiguous.
        yaw,pitch = np.radians(angles)
        if (np.cos(pitch)*np.cos(yaw)<-np.sin(np.radians(params["outer"]))-1.e-6
                and _source_name(doc["nodes"][node]) not in contacts):
            continue
        primary = _spot_owner(doc,spot,lamps or {})
        if not primary or primary in contacts:
            return True
    # Keep ordinary sources without an upper socket on the cheap path.
    if not any(_source_name(node) in contacts for node in doc.get("nodes",())):
        return False
    return any(name in contacts for name,_ in _source_pivots(doc,cfg))


def imported(doc,cfg,bounds):
    """Choose one unambiguous in-bounds source per side and contact."""
    low,high = bounds
    middle = (low+high)/2
    found = {}
    for name,point in _source_pivots(doc,cfg):
        side = name.rsplit("_",1)[1]
        front = name.startswith("headlight") or side.endswith("f")
        if ((low<=point).all() and (point<=high).all() and
                (point[0]-middle[0])*(-1 if side[0]=="l" else 1)>0 and
                (point[2]-middle[2])*(-1 if front else 1)>0):
            found.setdefault(name,[]).append(point)
    return {name:points[0] for name,points in found.items() if len(points)==1}


def _supports_direction(bones, names):
    if bones is None:
        return True  # Source preview before a donor is available.
    table = {b["index"]:b for b in bones}
    def neutral(b):
        if b is None or len(b.get("bind_matrix",()))!=16:
            return False
        return np.allclose(np.asarray(b["bind_matrix"]).reshape(4,4)[:3,:3],
                           np.eye(3),atol=1.e-5)
    for name in names:
        joints = [b for b in bones if b["name"]==name]
        if len(joints)!=1 or not neutral(joints[0]):
            return False
        bone = joints[0]
        if bone.get("parent") is not None and not neutral(table.get(bone["parent"])):
            return False
        for child in bones:
            if child.get("parent")==bone["index"] and (
                    child["name"]!=name+"_glass" or not neutral(child)):
                return False
    return True


def _attach_spots(records, keys, owners, doc, cfg, lamps, switches, bones):
    """Claim the spot on the same switched assembly before applying user offsets."""
    found = {}
    for spot in punctual_spots(doc,cfg):
        name = _spot_owner(doc,spot,lamps)
        if not name or name not in keys or name not in owners:
            continue
        key = keys[name]
        surface = owners[name]
        if surface.partition(":")[0]!=str(spot[0]):
            continue
        if switches is not None:
            decision = switches.get(surface,{})
            if decision.get("mode")!="switch" or decision.get("joint")!=name:
                continue
        _,point,_,source = records[key]
        if source in ("Imported joint","Detected geometry") and _same_origin(point,spot[1]):
            found[name] = None if name in found else spot
    for name,spot in found.items():
        if spot is None:
            continue
        key = keys[name]
        records.spots[key] = spot[0]
        linked = [n for n,_,parent,_ in records.values() if parent==key]
        if _supports_direction(bones,[name,*linked]):
            records.spot_aims[key] = list(map(float,spot[2]))


def layout(doc,cfg,lamps,regions,mapping,bones,placement,bounds,*,emitters=None,switches=None):
    """Return name, automatic position, shared low key and provenance per key."""
    if len(bounds)!=2:
        raise ValueError("No usable vehicle bounds for lighting. Check source geometry.")
    low,high = np.asarray(bounds)
    mid = (low+high)/2
    span = high-low
    owners = {}
    targets(np.eye(4),lamps,regions,mapping,{},owners)
    pivots = imported(doc,cfg,(low,high))
    bilateral, assemblies = {}, {}
    if switches and emitters and bones is not None:
        displaced = _surface_owners(owners,emitters,switches,cfg,assemblies)
        # One continuous switched lens, two verified existing projectors.
        # Keep each stable editing key. Never introduce a third projection.
        for key,item in switches.items():
            if (item.get("requested")=="taillight_m" and item.get("sharedSwitch")
                    and item.get("mode")=="switch" and key in emitters):
                bilateral = emitters[key].get("tailPair",{})
        for name in displaced:
            pivots.pop(name,None)
        lamps = {**lamps,**emitters}
    donor = {}
    if bones is not None:
        counts = Counter(b["name"] for b in bones)
        inverse = np.linalg.inv(placement)
        from front_contacts import CONTACTS
        supplied = {v["contact"]:v["joint"] for v in (switches or {}).values() if v.get("contact")}
        # The paired optical proof verifies both daytime leaves, including
        # their lack of a separate cover. Move each source exactly once.
        bare = {"drlight_lf","drlight_rf"} if supplied==CONTACTS else set()
        for b in bones:
            name = b["name"]
            if (name in OPTIONAL and not (name in bare and name in owners)
                    and not _contact_ok(name,b,bones,counts,name in owners)):
                continue
            if (name in JOINTS or name in OPTIONAL) and counts[name]==1:
                x,y,z = b["pivot"]
                donor[name] = (inverse@np.array([x,z,-y,1.]))[:3]
    records, keys = _Layout(), {}
    for name in JOINTS:
        if bones is not None and name not in donor:
            continue
        key = owners.get(name,"joint:"+name)
        linked = None
        if name in pivots:
            point,source = pivots[name],"Imported joint"
        elif name in assemblies:
            point,source = assemblies[name][0],"Detected geometry"
        elif name in owners:
            point,source = lamps[key]["position"],"Detected geometry"
        elif name in bilateral:
            point,source = bilateral[name],"Detected geometry"
        elif name.startswith("headlight_hi_") and name.replace("_hi_","_") in keys:
            linked = keys[name.replace("_hi_","_")]
            point,source = records[linked][1],"Shared low beam"
        elif name in donor:
            # Convert the donor's fitted pivot back into oriented source units.
            # Short bodies must not leave the projector outside the vehicle.
            point = np.clip(donor[name],low,high)
            source = "Fitted donor"
        else:
            # No local donor data yet. A proportional editing guide only.
            side = name.rsplit("_",1)[1]
            front = name.startswith("headlight") or side.endswith("f")
            point = mid + span*np.array([-.33 if side[0]=="l" else .33,0.,-.48 if front else .48])
            source = "Offline estimate"
        stable = "joint:"+name
        if any(stable in cfg.get(field,{}) for field in ("light_positions","headlamp_aim","inactive_lamp_edits")):
            key = stable
        records[key] = (name,list(map(float,point)),linked,source)
        keys[name] = key
    for name in OPTIONAL:
        if name in donor:
            key = owners.get(name)
            if key and not any("joint:"+name in cfg.get(field,{}) for field in ("light_positions","inactive_lamp_edits")):
                point = assemblies[name][0] if name in assemblies else lamps[key]["position"]
                records[key] = (name, list(map(float,point)),None,"Detected geometry")
            else:
                records["joint:"+name] = (name,donor[name].tolist(),None,"Optional donor joint")
    # Keep evidence out of user projects and native manifests. Only a
    # directly fitted source surface can represent its proven siblings.
    for name in assemblies:
        key = owners[name]
        if key in records and records[key][0]==name and records[key][3]=="Detected geometry":
            records.members[name] = assemblies[name][1]
    _attach_spots(records,keys,owners,doc,cfg,lamps,switches,bones)
    return records


class _Layout(dict):
    def __init__(self):
        super().__init__()
        self.members = {}
        self.spots = {}
        self.spot_aims = {}


def effective(records,cfg,key):
    name,point,link,_ = records[key]
    disabled = cfg.get("inactive_lamp_edits",{})
    aim = getattr(records,"spot_aims",{}).get(key)
    if link:
        point,aim = effective(records,cfg,link)
    if not disabled.get(key):
        point = cfg.get("light_positions",{}).get(key,point)
        aim = cfg.get("headlamp_aim",{}).get(key,aim)
    return point,aim


class LampOwners(dict):
    """Stable edit keys with provenance for the electrical replacement pass."""
    def __init__(self):
        super().__init__()
        self.unfitted = set()
        self.members = {}


def compile_layout(records,cfg,placement,lamps=None):
    positions,owners,aims = {},LampOwners(),{}
    for key,(name,base,link,source) in records.items():
        if name in OPTIONAL and key.startswith("joint:") and (key not in cfg.get("light_positions",{}) or
                                 cfg.get("inactive_lamp_edits",{}).get(key)):
            continue
        point,aim = effective(records,cfg,key)
        xyz = np.asarray(point,float)
        if xyz.shape!=(3,) or not np.isfinite(xyz).all():
            raise ValueError(f"Invalid light XYZ for {name}")
        delta = placement[:3,:3]@(xyz-base)
        # Legacy region edits were checked against their original geometry.
        if lamps and key in lamps and key in cfg.get("light_positions",{}) and np.linalg.norm(delta)>.5:
            delta = placement[:3,:3]@(xyz-lamps[key]["position"])
        if np.linalg.norm(delta)>.5:
            raise ValueError(f"Manual lamp offset exceeds 0.5 m for {name}. Reset the emitter in Lighting.")
        x,y,z,_ = placement@np.r_[xyz,1.]
        positions[name] = np.array([x,-z,y])
        owners[name] = key
        group = getattr(records, "members", {}).get(name)
        if group and key in group:
            owners.members[name] = group
        if (source in ("Fitted donor","Offline estimate","Optional donor joint")
                and (key not in cfg.get("light_positions",{}) or cfg.get("inactive_lamp_edits",{}).get(key))):
            owners.unfitted.add(name)
        if aim is not None:
            aims[key] = aim
    for field in ("light_positions","headlamp_aim"):
        for key in cfg.get(field,{}).keys()-records.keys():
            print(f"Warning: unmatched {field} override {key}. Check Lighting.",flush=True)
    return positions,owners,aims


def pose(fragment,bones,doc,config,detected,selected,placement,rig,switches,plate):
    """Fit the same projector, panel and contact geometry in a trial and an export."""
    from lamp_pose import translate, aim_headlights
    candidates,regions=detected["lamps"],detected["regions"]
    vehicle_bounds=detected["bounds"]
    records=layout(doc,config,candidates,regions,selected,bones,placement,vehicle_bounds,
                   emitters=detected["all_emitters"],switches=switches if rig is not None else None)
    positions,owners,aims=compile_layout(records,config,placement,candidates)
    if plate is not None:
        for joint, point in plate.positions.items():
            current=owners.get(joint)
            if current and any(current in (config.get(field) or {}) for field in
                               ("light_positions","headlamp_aim","inactive_lamp_edits")):
                continue
            positions[joint]=point.copy()
            owners[joint]=plate.owners[joint]
    if rig is not None:
        import mirror_contacts
        mirror_contacts.apply(fragment,bones,switches,positions,owners)
        rig.apply(fragment,bones,positions)
    else:
        translate(fragment,bones,positions)
    aim_headlights(fragment,bones,positions,owners,aims)
    return positions,owners,aims
