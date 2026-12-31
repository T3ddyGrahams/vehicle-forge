"""Recognise remaining cabin glass by whole, unclaimed surface islands.

Return vertex evidence separately from animation. Physical windows require
matching door openings. Roof and fixed inserts never invent a regulator.
"""
from collections import defaultdict
from typing import NamedTuple
import re

import numpy as np

from light_assignments import triangles
from vehicle_glass import _components


class _Sheet(NamedTuple):
    key: tuple
    ids: np.ndarray
    side: int
    box: np.ndarray
    outline: np.ndarray
    area: float


def _bounds(points):
    return np.array([points.min(0),points.max(0)])


def _material(doc, primitive, materials):
    """Mapped alpha on an interior atlas is insufficient evidence of glass."""
    slot = primitive.get("material")
    if type(slot) is not int or not 0<=slot<len(doc.get("materials",())):
        return False
    if materials is not None:
        row = materials[slot]
        if row.get("role")!="glass" or any(row.get("emission") or ()):
            return False
    mat = doc["materials"][slot]
    if (any(mat.get("emissiveFactor") or ()) or mat.get("_authoredEmission")
            or mat.get("emissiveTexture") or mat.get("alphaMode")=="MASK"):
        return False
    extra = mat.get("extras") or {}
    shader = extra.get("sourceShader") if isinstance(extra,dict) else None
    if shader:
        return shader in ("vehicle_vehglass","vehicle_vehglass_inner")
    pbr = mat.get("pbrMetallicRoughness",{})
    transmission = mat.get("extensions",{}).get("KHR_materials_transmission",{})
    return (transmission.get("transmissionFactor",0.)>0 or
            mat.get("alphaMode")=="BLEND" and 0<pbr.get("baseColorFactor",(1.,)*4)[3]<.98)


def _filled(triangles, axis):
    """Some thick window surrounds have plausible area but an empty centre."""
    xy = np.delete(triangles,axis,axis=2)
    lo,hi = _bounds(xy.reshape(-1,2))
    triangles = (xy-lo)/(hi-lo)
    edge = np.roll(triangles,-1,axis=1)-triangles
    for target in (.5,(.4,.4),(.4,.6),(.6,.4),(.6,.6)):
        ray = target-triangles
        signed = ray[:,:,0]*edge[:,:,1]-ray[:,:,1]*edge[:,:,0]
        if (((signed.min(1)>=-1e-8) | (signed.max(1)<=1e-8)) &
                (np.abs(signed.sum(1))>1.e-10)).any():
            return True
    return False


def _sheet(key, xyz, normalized, faces, roof_ok):
    ids = np.unique(faces)
    if len(ids)<4:
        return
    local = normalized[ids]
    a,b = _bounds(local)
    w,length,h = b-a
    roof = (roof_ok and a[0]<-.125 and b[0]>.125 and abs(a[0]+b[0])<.06
            and .27<w<.85 and .055<length<.5 and a[1]>-.36 and b[1]<.2
            and a[2]>.85 and b[2]>.91 and h<.11)
    if not roof:
        side = -1 if b[0]<0 else 1
        local = local * (side,1.,1.)
        a,b = _bounds(local)
        if not (.21<a[0] and .29<b[0]<.46 and w<.17 and -.45<a[1] and b[1]<.30
                and .024<length<.38 and .09<h<.49 and a[2]>.45 and b[2]>.69):
            return
    # Plane in fitted metric space, with two-sided normals allowed. Require
    # a filled projected sheet to avoid counting the surround of an opening.
    points = xyz[ids]
    values,basis = np.linalg.eigh(np.cov(points.T))
    normal = basis[:,0]
    axis = 2 if roof else 0
    if (values[1]<=0 or values[0]>.04*values[1] or abs(normal[1])>.22 or
            abs(normal[axis])<(.97 if roof else .73)):
        return
    t = xyz[np.asarray(faces).reshape(-1,3)]
    cross = np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])
    area = np.linalg.norm(cross,axis=1).sum()
    footprint = np.prod(np.delete(np.ptp(points,axis=0),axis))
    if (footprint<=0 or np.abs(cross@normal).sum()<.87*area
            or not .36<=.5*np.abs(cross[:,axis]).sum()/footprint<=2.15
            or not _filled(t,axis)):
        return
    # A reflected opening must agree at the four diagonal supports too.
    y,z = local[:,1],local[:,2]
    outline = _bounds(np.column_stack((y+z,y-z)))
    return _Sheet(key,ids,0 if roof else side,np.array([a,b]),outline,float(area))


def _items(resolved,glass,centre,span,nodes,doc,data,subsets,materials):
    occupied = defaultdict(set)
    used = set()
    for (_,key),ids in subsets.items():
        if key in glass:
            occupied[key].update(ids)
    for role,parts in resolved.items():
        used.update(key for key in parts.keys() & glass.keys() if (role,key) not in subsets)
    cabin = any(resolved.get(a) and resolved.get(b) for a,b in (
        ("windscreen","windscreen_r"),("window_lf","window_rf"),("door_left","door_right")))
    for key in sorted(glass.keys()-used):
        i,j = key
        if i in nodes:
            continue
        node = doc["nodes"][i]
        mesh = doc["meshes"][node["mesh"]]
        index = list(mesh.get("_source_primitives",range(len(mesh["primitives"])))).index(j)
        prim = mesh["primitives"][index]
        attrs = prim.get("extras",{})
        if (prim.get("mode",4)!=4 or not _material(doc,prim,materials)
                or not isinstance(attrs,dict) or attrs.get("gta5LightChannel")):
            continue
        mat = doc["materials"][prim["material"]]
        words = f'{node.get("name","")} {mat.get("name","")}'.casefold()
        if re.search(r"(?<!sky)light|lamp|mirror|decal|sticker|badge|ornament|trim|door.?card|"
                     r"headliner|visor|seat|display|lens|lining|interior|decor|moulding",words):
            continue
        roof_ok = cabin or re.search(r"sun.?roof|moon.?roof|panoram|roof.?glass|glass.?roof|roof.?window|skylight",words)
        xyz = glass[key]
        local = (xyz-centre)/span
        if len(xyz)<4 or local[:,2].max()<=.69:
            continue
        ix = triangles(doc,data,prim).reshape(-1).tolist()
        if not ix or max(ix)>=len(xyz):
            continue
        for faces in _components(xyz,ix):
            if key in occupied and not occupied[key].isdisjoint(faces):
                continue
            sheet = _sheet(key,xyz,local,faces,roof_ok)
            if sheet is not None:
                yield sheet


def _pairs(sheets):
    """Group near-coincident skins and both reflections of one opening."""
    if len(sheets)>64:
        return
    def similar(a,b):
        size = min(np.ptp(p.box[:,1]) for p in (a,b))
        tol = min(.012,.14*size)
        return (np.max(np.abs(a.box-b.box))<tol and
                np.max(np.abs(a.outline-b.outline))<1.6*tol)
    peers = [{j for j,b in enumerate(sheets) if similar(a,b)} for a in sheets]
    for i,group in enumerate(peers):
        if i!=min(group) or any(peers[j]!=group for j in group):
            continue
        pieces = [sheets[j] for j in sorted(group)]
        # A double-sided mesh on one side may have separately indexed
        # inner and outer skins on the other. Compare surface, not counts.
        area = [sum(p.area for p in pieces if p.side==sign) for sign in (-1,1)]
        if min(area)<.80*max(area):
            continue
        yield _bounds(np.vstack([p.box for p in pieces])),pieces


def _neighbour(box, opening, ahead=False):
    a,b = box
    lo,hi = opening
    gap = a[1]-hi[1] if ahead else lo[1]-b[1]
    return (-min(.026,.34*(b[1]-a[1]))<=gap<=.045
            and min(b[2],hi[2])-max(a[2],lo[2])>.50*min(b[2]-a[2],hi[2]-lo[2])
            and a[0]<hi[0]+.01 and b[0]>lo[0]-.01)


def recover(resolved,glass,visible,controls,explicit,nodes,doc,data,subsets,*,materials=None):
    """Extend missing pairs only, reusing the original index space of subsets.

    Values of the returned vertex map describe evidence, not ownership.
    A side window without matching door shells is returned for downstream
    inspection only. Keep an existing native or explicit assignment first.
    """
    if (controls.get("mode","auto")!="auto" or not glass or visible is None
            or not np.isfinite(visible).all() or min(visible[1]-visible[0])<=0):
        return {}
    protected = set(explicit.values())
    protected.update(role for role,_ in subsets if role not in resolved)
    for field in ("parts","colliders","pivots"):
        protected.update(controls.get(field,{}))
    centre = visible.mean(0)
    centre[2] = visible[0,2]
    span = visible[1]-visible[0]
    extra = defaultdict(dict)
    sides = []
    for p in _items(resolved,glass,centre,span,nodes,doc,data,subsets,materials):
        if p.key in explicit:
            continue
        if p.side:
            sides.append(p)
        else:
            extra[p.key].update(dict.fromkeys(p.ids.tolist(),"roof"))
    pairs = list(_pairs(sides))

    def bounds(name,sign):
        points = np.vstack([v for _,v in resolved[name].values()])
        return _bounds((points-centre)/span*(sign,1.,1.))

    def supported(box,doors):
        if not all(resolved.get(d) for d in doors):
            return False
        boxes = [bounds(d,s) for s,d in zip((-1,1),doors)]
        if np.max(np.abs(boxes[0][1]-boxes[1][1]))>.045:
            return False
        for lo,hi in boxes:
            if not (hi[0]>.33 and lo[2]<.36 and hi[2]>.47 and
                    .38*(hi[1]-lo[1])<np.ptp(box[:,1]) and
                    lo[1]-.035<box[0,1] and box[1,1]<hi[1]+.035 and
                    box[0,2]<hi[2]+.065 and box[1,0]<hi[0]+.035):
                return False
        return True

    def assign(pieces,names,bind):
        chunks = defaultdict(list)
        for p in pieces:
            name = names[int(p.side>0)]
            extra[p.key].update(dict.fromkeys(p.ids.tolist(),name))
            if bind:
                chunks[name,p.key].append(p.ids)
        for (role,key),ids in chunks.items():
            vertices = np.concatenate(ids)
            # A whole primitive still uses its original index buffer. Skins
            # may interleave in that buffer even if they are separate islands.
            points = glass[key]
            if len(vertices)!=len(points):
                subsets[role,key] = vertices
                points = points[vertices]
            resolved.setdefault(role,{})[key] = key[0],points

    primary,installed = {},set()
    for axle,suffix in (("f",""),("r","_rear")):
        roles = ("window_l"+axle,"window_r"+axle)
        doors = ("door_left"+suffix,"door_right"+suffix)
        if protected.intersection(roles+doors):
            continue
        if all(resolved.get(n) for n in roles):
            panes = [bounds(n,s) for s,n in zip((-1,1),roles)]
            if min(a[0,0] for a in panes)>.18 and np.max(np.abs(panes[0]-panes[1]))<.035:
                primary[axle] = _bounds(np.vstack(panes))
                installed.add(axle)
            continue
        if any(n in resolved for n in roles):
            continue
        options = []
        for box,pieces in pairs:
            a,b = box
            length,height = (b-a)[1:]
            if height<.165 or length<.1 or b[2]<.79:
                continue
            if axle=="f":
                if a[1]>.05 or b[1]<.045 or not -.065<box[:,1].mean()<.13:
                    continue
            elif (b[1]>.04 or box[:,1].mean()>-.055 or "f" not in primary
                  or not _neighbour(box,primary["f"])):
                continue
            attached = supported(box,doors)
            if attached or (resolved.get("windscreen") and resolved.get("windscreen_r")):
                options.append((box,pieces,attached))
        if len(options)==1:
            box,pieces,attached = options[0]
            primary[axle] = box
            assign(pieces,roles,attached)
            if attached:
                installed.add(axle)

    # A quarter needs a separate rear opening. A little fixed side light
    # next to a single front window must never acquire a rear regulator.
    quarter = ("window_quarter_lr","window_quarter_rr")
    if ("r" in primary and not protected.intersection(quarter)
            and not any(k in resolved for k in quarter)):
        rear = primary["r"]
        rear_doors = ("door_left_rear","door_right_rear")
        carried = "r" in installed and supported(rear,rear_doors)
        choices = []
        for box,pieces in pairs:
            if not (_neighbour(box,rear) and box[:,1].mean()<rear[0,1] and np.ptp(box[:,1])<.26):
                continue
            # A small pane fully inside the door outline can belong to
            # the door itself. It cannot prove a separate body attachment.
            if carried:
                inside = [box[0,1]>=bounds(name,sign)[0,1]-.01
                          for sign,name in zip((-1,1),rear_doors)]
                if any(inside):
                    if all(inside):
                        assign(pieces,("side_left","side_right"),False)
                    continue
            choices.append(pieces)
        if len(choices)==1:
            assign(choices[0],quarter,carried)
    if "f" in primary:
        rear = ("window_lr","window_rr","door_left_rear","door_right_rear")
        rear_clear = "r" not in primary and not protected.intersection(rear)
        front = primary["f"]
        for box,pieces in pairs:
            if np.ptp(box[:,1])>=.095 or any(p.ids[0] in extra.get(p.key,{}) for p in pieces):
                continue
            if _neighbour(box,front,True) or rear_clear and _neighbour(box,front):
                assign(pieces,("side_left","side_right"),False)
    return dict(extra)
