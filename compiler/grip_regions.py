"""Identify isolated wheel grips in a cabin atlas without slicing source triangles.

Use actual axle spacings, the fitted rim plane and complete connected surfaces
in that plane. No absolute lengths, node IDs or donor assumptions.
"""
from collections import defaultdict
import hashlib

import numpy as np

from vehicle_glass import _components
from vehicle_lighting import array


class GripParts(dict):
    """Like a named steering group, with optional per-primitive membership."""
    def __init__(self):
        super().__init__()
        self.regions = {}
        self.counts = {}


class Owners(set):
    def __init__(self, group):
        super().__init__(group)
        self.regions = getattr(group,"regions",{})
        self.counts = getattr(group,"counts",{})

    def report(self):
        return [dict(node=n,primitive=i,vertices=len(ids),triangles=self.counts[n,i])
                for (n,i),ids in sorted(self.regions.items())]


def _relative(points, ring):
    centre, axis, radius = ring
    delta = (points-centre)/radius
    return delta@axis,np.linalg.norm(np.cross(delta,axis),axis=1)


def _wheel(points, frame):
    from steering_geometry import fit_ring, in_reach
    if len(points)<16:
        return None
    w,h,d = np.ptp(points,axis=0)
    if not (.12<w<.36 and .10<h<.36 and d<.24):
        return None
    ring = fit_ring(points)
    if not in_reach(ring,frame):
        return None
    centre,axis,radius = ring
    ring = centre,axis if axis[2]>0 else -axis,radius
    depth,radial = _relative(points,ring)
    if depth.min()<-.55 or depth.max()>.40 or radial.max()>1.11:
        return None
    # Demand an actual outer loop. A square control with circular buttons
    # can pass a coarse ellipse fit and still have no continuous hand grip.
    edge = points[radial>.85]-centre
    if len(edge)<12:
        return None
    angle = np.sort(np.arctan2(edge[:,1],edge[:,0]))
    gap = np.max(np.diff(np.r_[angle,angle[0]+2*np.pi]))
    return ring,gap <= np.pi/4


def _find(doc, data, instances, frame, supports):
    from cabin_support import measure
    from steering_geometry import _identity
    origin,track,span = frame
    unit = np.zeros(3),1.,span/track
    rings = []
    items = {}
    seen = set()
    for node,matrix,corner in instances:
        if corner:
            continue
        obj = doc["nodes"][node]
        mesh = doc["meshes"][obj["mesh"]]
        if _identity(obj) is False or _identity(mesh) is False:
            continue
        if node in seen:  # an instanced surface has no unique vertex owner
            supports.clear()
            return {},None
        seen.add(node)
        matrix = np.asarray(matrix)
        indices = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for j,prim in zip(indices,mesh["primitives"],strict=True):
            if _identity(prim) is False:
                continue
            raw = array(doc,data,prim["attributes"]["POSITION"])
            v = (raw@matrix[:3,:3].T + matrix[:3,3] - origin)/track
            # Cheap broad phase. Do not cut triangles at the search boundary.
            zone = ((np.abs(v[:,0])<.58) & (v[:,1]>-.08) & (v[:,1]<.76)
                    & (v[:,2]>-.43*unit[2]-.18) & (v[:,2]<.06*unit[2]+.18))
            seat = ((np.abs(v[:,0])<.52) & (v[:,1]>-.23) & (v[:,1]<.93)
                    & (np.abs(v[:,2])<.34*unit[2]))
            if not zone.any() and (len(v)<8 or not seat.any()):
                continue
            ix = (array(doc,data,prim["indices"]).reshape(-1) if "indices" in prim
                  else np.arange(len(v)))
            if len(ix)%3 or len(ix)==0 or ix.max()>=len(v):
                raise ValueError("Invalid steering mesh indices")
            # DCC tools can split a grip at material or UV seams. Test the
            # complete drawn submesh and the distinct welded islands within it.
            whole = v[np.unique(ix)]
            if zone.any() and (ring:=_wheel(whole,unit)) is not None:
                rings.append((*ring,whole))
            islands = []
            for triangle in _components(v,ix):
                if len(supports)<=128 and len(triangle)>=24 and seat[triangle].all():
                    support = measure(v,triangle,prim.get("material"))
                    if support is not None:
                        supports.append(support)
                if not zone[triangle].all():
                    continue
                ids = np.unique(triangle)
                pts = v[ids]
                if len(triangle)!=len(ix) and (ring:=_wheel(pts,unit)) is not None:
                    rings.append((*ring,pts))
                islands.append((ids,len(triangle)//3))
            if islands:
                items[node,j] = (matrix,prim),v,len(ix)//3,islands
    if not any(loop for _,loop,_ in rings):
        return {},None
    # Coaxial rim layers are one assembly. Never choose between independent
    # left and right grips or competing columns.
    ring,_,grip = max(rings,key=lambda pair:pair[0][2])
    centre,axis,radius = ring
    for (other,normal,_),_,_ in rings:
        if np.linalg.norm(other-centre)>radius*.22 or normal@axis<.96:
            return {},None

    parts = GripParts()
    hub = False
    for key,(item,v,total,islands) in items.items():
        ids = set()
        count = 0
        for indices,size in islands:
            pts = v[indices]
            if np.linalg.norm(pts[0]-centre)>1.25*radius:
                continue
            depth,radial = _relative(pts,ring)
            # Include spokes, the centre and face controls. Reject stalks,
            # the fixed column, surrounding dashboard and any welded bridge.
            if depth.min()<-.55 or depth.max()>.40 or radial.max()>1.11:
                continue
            hub |= bool(np.any((radial<.4) & (np.abs(depth)<.4)))
            ids.update(indices.tolist())
            count += size
        if count:
            parts[key] = item
            if count!=total:
                parts.regions[key] = frozenset(ids)
                parts.counts[key] = count
    if not hub or not parts:
        return {},None
    return parts,grip*track+origin


def _features(doc, data, instances, frame):
    """Reuse only an immutable buffer with exactly the same geometry and placement."""
    from glb_geometry import GeometryDocument
    if frame is None:
        return ({},None),[]
    from cabin_support import assemble
    def collect():
        supports = []
        grip = _find(doc,data,instances,frame,supports)
        return grip,assemble(supports)
    if not (isinstance(doc,GeometryDocument) and (isinstance(data,bytes)
            or isinstance(data,memoryview) and isinstance(data.obj,bytes))):
        return collect()
    # The same source is inspected for several donors and detail tiers.
    # Cache at most one result, scoped to this in-memory geometry document.
    state = hashlib.sha256()
    for part in (doc["nodes"],doc["meshes"],doc["accessors"],doc["bufferViews"],
                 instances,tuple(frame[0]),frame[1:]):
        state.update(repr(part).encode("utf-8"))
    stamp = state.digest()
    cached = getattr(doc,"_steering",None)
    if cached is not None and cached[0] is data and cached[1]==stamp:
        return cached[2]
    result = collect()
    doc._steering = data,stamp,result
    return result


def locate(doc, data, instances, frame):
    return _features(doc,data,instances,frame)[0]


def companion(doc,data,config,placement,root):
    """Reuse the connected components of the cabin, without touching rig ownership."""
    from complex_drawable import scene_nodes
    from steering_geometry import cabin_frame
    from cabin_support import other_place
    if (config.get("import_mode")=="manual" or not data
            or sum(a["count"] for a in doc.get("accessors",()) if a.get("type")=="VEC3")<24):
        return None
    instances,anchors = scene_nodes(doc,config)
    frame = cabin_frame(anchors)
    if frame is None:
        return None
    _,supports = _features(doc,data,instances,frame)
    return other_place(supports,(*frame[:2],placement),np.asarray(root))


def selected(doc, data, config, plan):
    """Recover transient vertex IDs after the occupant safety checks."""
    keys = {tuple(key) for key in plan["primitives"]}
    if not plan.get("steeringRegions"):
        return keys
    from seat_group import steering_primitives
    owners = steering_primitives(doc,data,config)
    if owners != keys or owners.report()!=plan["steeringRegions"]:
        raise ValueError("Steering surface changed after cabin fitting")
    return owners


def correct_region(points, normals, members, correction, *, native=False):
    """Apply the same circular fit to selected vertices in either coordinate frame."""
    idx = list(members)
    transform = np.asarray(correction)
    if native:
        axes = np.array([[1.,0.,0.,0.],[0.,0.,-1.,0.],[0.,1.,0.,0.],[0.,0.,0.,1.]])
        transform = axes@transform@axes.T
    xyz = np.asarray([points[i] for i in idx])@transform[:3,:3].T+transform[:3,3]
    ns = np.asarray([normals[i] for i in idx])@np.linalg.inv(transform[:3,:3])
    ns /= np.maximum(np.linalg.norm(ns,axis=1,keepdims=True),1.e-12)
    for i,point,normal in zip(idx,xyz,ns,strict=True):
        points[i] = tuple(point)
        normals[i] = tuple(normal)
