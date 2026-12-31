"""Identify lamps above the imported rear plate without changing its carrier.

The source and the actual native mounting remain distinct. Recommendations
on a different hinge are reported but never applied. No light is created,
removed, reparented or enabled by this pass.
"""
from dataclasses import dataclass, field
import re
import struct

import numpy as np

from articulation import _fit_points, _pivot, _source_nodes, options
from source_lamps import colour_stream
from light_assignments import triangles
from signal_lamps import _moving_owner
from vehicle_lighting import array, islands


@dataclass
class PlateLamps:
    positions: dict = field(default_factory=dict)
    owners: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


@dataclass(frozen=True)
class _Surface:
    key: tuple
    parent: str
    centre: np.ndarray
    low: np.ndarray
    high: np.ndarray
    normal: np.ndarray
    area: float
    edited: bool

    @property
    def width(self):
        return self.high[0]-self.low[0]

    @property
    def height(self):
        return self.high[2]-self.low[2]

    @property
    def edge(self):
        # Centre of the top edge, including the plate's pitch.
        edge = self.centre.copy()
        edge[2] = self.high[2]
        edge[1] -= (edge[2]-self.centre[2])*self.normal[2]/self.normal[1]
        return edge


def _pivots(doc, config, placement, hidden):
    # World-space converted meshes and glTF-local markers use the same
    # transforms as the rest of the articulated vehicle.
    _,colliders,matrices,_ = _source_nodes(doc,config,placement,options(config))
    for i,matrix in matrices.items():
        if i in hidden or i in colliders or i in config.get("ground_planes",()):
            continue
        node = doc["nodes"][i]
        name = re.sub(r"__vf_\d+_*$","",node.get("name","").casefold())
        if not re.fullmatch(r"platelight\d*",name):
            continue
        extra = node.get("extras",{})
        if not isinstance(extra,dict):
            continue
        if "pivot" not in extra and ("sourceJoint" in extra or not ("translation" in node or "matrix" in node)):
            continue
        pt = _pivot(node,matrix)
        if pt is not None and np.isfinite(pt).all():
            yield i,pt


def _surfaces(doc, config, rig, placement):
    from complex_drawable import scene_nodes
    nodes,_ = scene_nodes(doc,config)
    changes = (config.get("lighting") or {}).get("changes",{})
    overrides = config.get("material_overrides") or {}
    for i,matrix,corner in nodes:
        if corner or i in rig.hidden:
            continue
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        indices = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for j,prim in enumerate(mesh["primitives"]):
            if "material" not in prim or prim.get("mode",4)!=4:
                continue
            material = doc["materials"][prim["material"]]
            extras = material.get("extras") or {}
            shader = extras.get("sourceShader") if isinstance(extras,dict) else None
            if shader not in ("vehicle_licenseplate","vehicle_lightsemissive","vehicle_vehglass"):
                continue
            key = i,indices[j]
            if key in rig.panes or key in rig.static_vertices or key in rig.fixed_glass:
                continue
            role = rig.selected.get(key)
            parent = rig.joints.get(role) if role else "chassis"
            if not parent:
                continue
            if shader=="vehicle_lightsemissive":
                tint = np.asarray(material.get("emissiveFactor",(0.,0.,0.)),float)
                strength = material.get("extensions",{}).get("KHR_materials_emissive_strength",{})
                extra = prim.get("extras",{})
                if (not isinstance(extra,dict) or extra.get("gta5LightChannel") or tint.shape!=(3,)
                        or not np.isfinite(tint).all() or tint.min()<=0 or np.ptp(tint)>.05
                        or strength.get("emissiveStrength",1.)<=0 or "COLOR_0" in prim["attributes"]):
                    continue
            # Explicit lamp edits refer to the current (filtered) primitives.
            prefix = f"{i}:{j}"
            edited = material.get("name") in overrides or material.get("_authoredEmission") or prefix in changes
            edits = {k[len(prefix)+1:] for k in changes if k.startswith(prefix+":")}
            yield shader,key,parent,prim,placement @ np.asarray(matrix),edited,edits


def _patches(doc, binary, raw, plate=None):
    shader,key,parent,prim,matrix,edited,edits = raw
    pts = _fit_points(matrix,array(doc,binary,prim["attributes"]["POSITION"]))
    if not len(pts) or not np.isfinite(pts).all():
        return
    if plate is not None:
        # Filter before expanding a large glass mesh into connected parts.
        delta = np.abs(pts-plate.centre)
        if not (delta <= np.array([plate.width,plate.height,plate.height])).all(axis=1).any():
            return
    faces = triangles(doc,binary,prim)
    if not len(faces) or faces.max()>=len(pts):
        return
    colours = None
    if shader=="vehicle_lightsemissive" and "_GTA5_COLOUR0" in prim["attributes"]:
        colours = colour_stream(doc, binary, prim, len(pts))
    # Distinct islands can share material, primitive and even the same node.
    ids = np.full(len(pts),-1,dtype=int)
    for first,group in islands(faces).items():
        ids[group] = first
    labels = ids[faces[:,0]]
    order = np.argsort(labels)
    for part in np.split(order,np.flatnonzero(np.diff(labels[order]))+1):
        if colours is not None and np.any(colours[faces[part]]!=(255.,255.,255.,0.)):
            continue
        tri = pts[faces[part]]
        cross = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
        weights = np.linalg.norm(cross,axis=1)
        normal = cross.sum(axis=0)*np.sign(np.linalg.det(matrix[:3,:3]))
        mag = np.linalg.norm(normal)
        if mag<=1.e-10 or mag<.8*weights.sum():
            continue
        centre = np.average(tri.mean(axis=1),axis=0,weights=weights)
        slot = int(labels[part[0]])
        yield _Surface((*key,slot),parent,centre,tri.min((0,1)),tri.max((0,1)),
                       normal/mag,float(weights.sum()/2),bool(edited or str(slot) in edits))


def _plate(p):
    # A plate-sized, filled, rear-facing rectangle must survive the import.
    w,depth,h = p.high-p.low
    return (p.centre[1]<0 and p.normal[1]<=-.75 and .1<=w<=.95 and .04<=h<=.4
            and .8<=w/h<=7 and depth<=h and .65<=-p.normal[1]*p.area/(w*h)<=1.2)


def _over(p, centre):
    x,y,z = centre-p.edge
    return abs(x)<=.65*p.width and -.55*p.height<=y<=.2*p.height and -.15*p.height<=z<=.5*p.height


def _emitters(doc,binary,raw,plate):
    # Unlabelled chips require a fitted, separate cover as a second witness.
    down = []
    for item in raw:
        if item[0]!="vehicle_lightsemissive" or item[2]!=plate.parent:
            continue
        for p in _patches(doc,binary,item,plate):
            if (_over(plate,p.centre) and p.normal[2]<-.8 and p.area<.35*plate.area
                    and (p.high-p.low)[0]<.65*plate.width):
                down.append(p)
    if not down:
        return []
    glass = [p for item in raw if item[0]=="vehicle_vehglass" and item[2]==plate.parent
             for p in _patches(doc,binary,item,plate) if _over(plate,p.centre)]
    result = []
    for p in down:
        covers = [q for q in glass if q.normal@p.normal>.95 and .75<q.area/p.area<1.6
                  and np.linalg.norm(q.centre-p.centre)<.05*plate.height]
        if len(covers)>1:
            return None
        if covers:
            result.append((p,covers[0]))
    return sorted(result,key=lambda pair:pair[0].centre[0])


def _contacts(bones,donor,archive):
    from light_circuits import POSITION_COMMAND, catalogue, resolve_installed
    from lamp_catalog import PLATE_KIND
    from late_vehicle_package import hash32
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
    except (OSError,ValueError,KeyError,IndexError,struct.error):
        return []
    if not row:
        return []
    points = [v for k in row.sets for v in index.sets[k]]
    result = []
    for b in bones:
        name = b["name"]
        if not name.startswith("platelight"):
            continue
        code = hash32(name)
        hits = [v for v in points if v.joint==code]
        if not hits:
            if name in ("platelight","platelight1"):
                return []
            continue
        if len(hits)!=1 or name not in ("platelight","platelight1"):
            return []
        point = hits[0]
        # A physical plate bulb, its direct control and its existing
        # joint must all agree. Reject non-zero local offsets here.
        if (point.kind!=PLATE_KIND or point.joint!=point.logical or any(point.offset)
                or index.commands(row,point.logical).count(POSITION_COMMAND)!=1 or b["parent"] is None
                or not np.isfinite(b["pivot"]).all()):
            return []
        children = [q for q in bones if q.get("parent")==b["index"]]
        if children and (len(children)!=1 or children[0]["name"]!=name+"_glass"
                         or any(q.get("parent")==children[0]["index"] for q in bones)):
            return []
        result.append(b)
    if len(result)>1 and (len({q["name"] for q in result})!=len(result)
            or len({q["index"] for q in result})!=len(result)
            or len({q["parent"] for q in result})!=1
            or len({q["pivot"][0] for q in result})!=len(result)):
        return []
    return sorted(result,key=lambda b:b["pivot"][0])


def _targets(plate,pivots,emitters,count):
    if len(emitters)>2 or len(pivots)>2:
        return
    if len(emitters)==count:
        if count==2:
            (left,a),(right,b) = emitters
            if (a.key==b.key or not left.centre[0]<plate.centre[0]<right.centre[0]
                    or np.linalg.norm((left.centre-right.centre)[1:])>.15*plate.height):
                return
        return [(p.centre,"emitter",dict(emitter=p.key,cover=q.key)) for p,q in emitters]
    if len(pivots)==count:
        if count==2 and not pivots[0][1][0]<plate.centre[0]<pivots[1][1][0]:
            return
        return [(pt,"joint",dict(pivot=i)) for i,pt in pivots]
    if len(pivots)==1 and count==2 and not emitters:
        i,point = pivots[0]
        if abs(point[0]-plate.centre[0])<.1*plate.width:
            # One authored centre, two native bulbs. Use the centres of
            # the two plate halves, never two copies of the centre point.
            return [(np.array([x,point[1],point[2]]),"plateHalf",dict(pivot=i))
                    for x in (plate.low[0]+plate.width/4,plate.high[0]-plate.width/4)]


def plan(doc,binary,config,bones,placement,rig,donor,*,archive=None):
    """Return absolute native targets, owner keys and separate source evidence."""
    result = PlateLamps()
    if rig is None or not bones or not any(
            isinstance(m.get("extras"),dict) and m["extras"].get("sourceShader")=="vehicle_licenseplate"
            for m in doc.get("materials",())):
        return result
    config = dict(config)
    config.setdefault("orientation",(0,0,0,1))
    config.setdefault("wheels",{})
    placement = np.asarray(placement,float)
    raw = list(_surfaces(doc,config,rig,placement))
    plates = [p for part in raw if part[0]=="vehicle_licenseplate"
              for p in _patches(doc,binary,part) if _plate(p)]
    if not plates:
        return result
    if len(plates)!=1:
        result.warnings.append("Multiple rear plates. Retained the original plate lights.")
        return result
    plate, = plates
    pivots = sorted(((i,p) for i,p in _pivots(doc,config,placement,rig.hidden) if _over(plate,p)),
                    key=lambda item:item[1][0])
    emitters = _emitters(doc,binary,raw,plate)
    if emitters is None:
        result.warnings.append("Ambiguous plate lamp covers. Retained the original placement.")
        return result
    if not pivots and not emitters:
        return result
    if plate.edited or any(p.edited or q.edited for p,q in emitters):
        return result
    table = {k:b for b in bones for k in (b["index"],b["name"])}
    contacts = _contacts(bones,donor,archive)
    if not contacts:
        result.warnings.append("Imported rear plate lighting has no verified matching native contacts.")
        return result
    targets = _targets(plate,pivots,emitters,len(contacts))
    if not targets or plate.parent not in table or any(b["parent"] not in table for b in contacts):
        result.warnings.append("Ambiguous plate light sources. Retained the original placement.")
        return result
    fixed = {"chassis","bodyshell","bumper_r"}
    moving = _moving_owner(plate.parent,table)
    blocked = None
    for bone,(xyz,kind,evidence) in zip(contacts,targets,strict=True):
        name = bone["name"]
        key = "joint:"+name
        holder = table[bone["parent"]]["name"]
        hinge = _moving_owner(holder,table)
        edited = any(key in (config.get(s) or {}) for s in ("light_positions","headlamp_aim","inactive_lamp_edits"))
        # No known opening hinge is not sufficient proof for an arbitrary
        # attachment such as a motorbike fairing or an animated cargo bed.
        reason = None
        if edited:
            reason = "manual"
        elif moving!=hinge:
            reason = "differentPanel"
        elif moving is None and plate.parent!=holder and not {plate.parent,holder}<=fixed:
            reason = "unknownMount"
        result.sources[name] = dict(plate=plate.key,plateJoint=plate.parent,plateHinge=moving,
                                    lampJoint=holder,lampHinge=hinge,kind=kind,target=xyz.tolist(),
                                    applied=reason is None,reason=reason,**evidence)
        if reason is None:
            result.positions[name] = xyz.copy()
            result.owners[name] = key
        elif reason!="manual":
            blocked = reason
    if blocked=="differentPanel":
        result.warnings.append("Plate and plate lights move on different panels. Retained the native light mounting.")
    elif blocked:
        result.warnings.append("Unverified plate light mounting. Retained the native placement.")
    return result
