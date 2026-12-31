"""Recover separate, unlabelled door assemblies without cutting a body mesh.

Require mirrored paint shells, matching door cards and an upper glass opening
on every side. A complete source triangle belongs to exactly one assembly.
"""
from collections import defaultdict
from typing import NamedTuple

import numpy as np

from glb_geometry import primitive_streams
from vehicle_glass import _components
from surface_opacity import mapped_alpha


COATS = ("paint","metallic_paint","clearcoat")


class Island(NamedTuple):
    key: tuple
    ids: np.ndarray
    box: np.ndarray
    material: str
    mapped_alpha: bool = False


def _bounds(points):
    return np.array([points.min(0),points.max(0)])


def _shells(boxes, materials):
    """Side and position in the body envelope, independent of authoring units."""
    pairs = {-1:[], 1:[]}
    for key,box in boxes.items():
        if materials[key] not in COATS:
            continue
        low,high = box
        w,l,h = high-low
        if not (low[0]>.24 and high[0]>.37 and w<.17 and .16<l<.42 and .34<h<.83
                and low[1]>-.39 and high[1]<.35 and low[2]<.28 and high[2]>.47):
            continue
        pairs[key[-1]].append((key,box))
    return _order(pairs,boxes)


def _order(pairs,boxes):
    if len(pairs[1]) not in (1,2) or len(pairs[1])!=len(pairs[-1]):
        return {}
    result = {}
    for sign,side in ((-1,"left"),(1,"right")):
        ordered = sorted(pairs[sign],key=lambda item:-item[1][1,1])
        front = ordered[0][1]
        if front[1,1]<.04 or front[0,1]>.08:
            return {}
        if len(ordered)==2 and abs(ordered[1][1][1,1]-front[0,1])>.055:
            return {}
        for j,(key,box) in enumerate(ordered):
            result["door_"+side+("_rear" if j else "")] = key
    for role,key in result.items():
        other = result[role.replace("left","right")]
        if np.max(np.abs(boxes[key]-boxes[other]))>.024:
            return {}
    return result


def _sheets(box, pieces):
    a,b = box
    span = b-a
    candidates = []
    for item in pieces:
        if item.material!="glass":
            continue
        c,d = item.box
        l,h = (d-c)[1:]
        if (c[0]>.2 and d[0]>.30 and d[0]<b[0]+.02 and
                .38*span[1] < l < 1.15*span[1] and h>.12 and d[2]>.74 and
                a[1]-.045<c[1] and d[1]<b[1]+.045 and
                c[2]<b[2]+.07 and d[2]>a[2]+.4):
            candidates.append(item)
    if not candidates:
        return []
    main = max(candidates,key=lambda v:np.prod(np.ptp(v.box[:,1:],axis=0)))
    if any(np.max(np.abs(v.box-main.box))>.02 for v in candidates):
        return []
    return candidates

def _trim(shell, sheet, piece):
    """Keep roof rails, pillars, seats and cross-door strips on the body."""
    a,b = shell
    c,d = piece.box
    lo = min(a[1],sheet[0,1])
    hi = max(b[1],sheet[1,1])
    if (c[0]<max(.24,sheet[0,0]-.035) or d[0]<sheet[0,0] or
            c[1]<lo-.019 or d[1]>hi+.019 or c[2]<a[2]-.028 or d[2]>sheet[1,2]+.025):
        return False
    if d[2]<sheet[0,2] and d[0]<a[0]-.056:
        return False
    if piece.material=="glass":
        # A mapped door card lives below the movable glass. Retain the
        # material's real opacity map, but carry it on the door, not a
        # window regulator. Never capture glass extending across the sill.
        if (piece.mapped_alpha and d[2]<=sheet[0,2]+.06 and c[2]<sheet[0,2]-.1
                and d[0]<=b[0] and d[0]>=sheet[1,0]-.06):
            return True
        # A small stationary divider follows its door, never the regulator.
        return (d[1] < sheet[0,1]+.016 and c[2]>sheet[0,2]-.025
                or c[0]>=a[0] and c[1]>sheet[:,1].mean())
    return True


def _lining(shell, item):
    if item.material!="interior":
        return False
    a,b = shell
    c,d = item.box
    # Some inner panels reach the exact seam. Others are recessed door
    # cards surrounded by trim. They must fill most of the same aperture.
    if np.max(np.abs(item.box-shell)) < .035:
        return True
    span = b-a
    return (a[0]-.12 <= c[0] < a[0] and a[0]-.02 < d[0] < b[0] and
            (c[1:]>=a[1:]-.035*span[1:]).all() and (d[1:]<=b[1:]+.035*span[1:]).all()
            and ((d-c)[1:]>.62*span[1:]).all())


def _closed_seams(pieces,loose):
    """Match the two indexed surfaces of a pressed door inside a shared paint mesh.

    Adjacent doors can touch along a pillar. Only an overlapping seam that
    spans the opening in *both* directions establishes a common door.
    """
    pairs = {-1:[], 1:[]}
    supports, boxes = {}, {}
    claimed = set()
    for side,items in pieces.items():
        skins = []
        for p in items:
            if p.material not in COATS:
                continue
            a,b = p.box
            width,length,height = b-a
            if (a[0]>.24 and b[0]>.37 and width<.23 and .12<length<.42
                    and a[1]>-.39 and b[1]<.35 and a[2]<.28 and .47<b[2]
                    and .34<height<.92):
                skins.append(p)
        # Plain bilateral seams are required. Ambiguous multi-layer
        # outfits are left for explicit component assignment.
        if len(skins)<2 or len(skins)>8:
            return {},{},{}
        for i,p in enumerate(skins):
            for q in skins[i+1:]:
                if p.key!=q.key:
                    continue
                small = np.minimum(np.ptp(p.box,axis=0),np.ptp(q.box,axis=0))
                large = np.maximum(np.ptp(p.box,axis=0),np.ptp(q.box,axis=0))
                if (small[1]<.62*large[1] or small[2]<.58*large[2]
                        or abs(p.box[1,0]-q.box[1,0])>.035):
                    continue
                points = loose[p.key[:2]][0]
                left,right = points[p.ids],points[q.ids]
                shared = set(map(tuple,left)).intersection(map(tuple,right))
                if len(shared)<4:
                    continue
                extent = np.minimum(np.ptp(left,axis=0),np.ptp(right,axis=0))
                if (np.ptp(list(shared),axis=0)[1:] < extent[1:]*.75).any():
                    continue
                if id(p) in claimed or id(q) in claimed:
                    return {},{},{}
                claimed.update((id(p),id(q)))
                key = (*p.key[:2],int(p.ids[0]),side)
                box = _bounds(np.vstack((p.box,q.box)))
                supports[key] = (p,q)
                boxes[key] = box
                pairs[side].append((key,box))
    return _order(pairs,boxes), boxes, supports


def _assign(boxes, materials, components, loose):
    shells = _shells(boxes,materials)
    if not shells and not any(materials[key] in COATS and box[0,0]<-.35 and box[1,0]>.35
                               for key,box in boxes.items()):
        return {}
    pieces = {-1:[],1:[]}
    for side,item in components(bool(shells)):
        pieces[side].append(item)
    supports = {}
    if not shells:
        shells,boxes,supports = _closed_seams(pieces,loose)
    selected = defaultdict(list)
    for role,key in shells.items():
        side = key[-1]
        box = boxes[key]
        panes = _sheets(box,pieces[side])
        # Require a second, opaque surface at the same seam. Neither the
        # paint nor a detached mirror qualifies as an inner door shell.
        if not panes or (not supports and not any(_lining(box,p) for p in pieces[side])):
            return {}
        pane = "window_"+("l" if side<0 else "r")+("r" if role.endswith("_rear") else "f")
        selected[pane] = panes
        for item in pieces[side]:
            structural = (any(item is p for p in supports[key]) if supports else item.key==key)
            if structural or _trim(box,panes[0].box,item):
                if not any(item is p for p in panes):
                    selected[role].append(item)
    return selected


def recover(resolved, loose, visible, controls, explicit, doc, data, subsets):
    """Offer the same inferred components to analysis, fitting and compilation."""
    if (controls.get("mode","auto")!="auto" or explicit or
            any(controls.get(field) for field in ("parts","pivots","colliders"))
            or any(role.startswith(("door_","window_")) for role in resolved)):
        return
    span = visible[1]-visible[0]
    if min(span)<=0:
        return
    centre = visible.mean(0)
    centre[2] = visible[0,2]
    assigned = {key for parts in resolved.values() for key in parts}
    def bounds(points):
        box = (_bounds(points)-centre)/span
        side = 1 if box[:,0].mean()>0 else -1
        if side<0:
            box[:,0] = -box[::-1,0]
        return side,box
    boxes,materials = {},{}
    for key,(xyz,material) in loose.items():
        if key in assigned or len(xyz)<12:
            continue
        side,box = bounds(xyz)
        full = (*key,side)
        boxes[full],materials[full] = box,material
    if not any(m=="glass" for _,m in loose.values()):
        return

    contents = []
    def components(weld):
        for key,(xyz,material) in loose.items():
            if (key in assigned and material!="glass") or len(xyz)<3:
                continue
            box = (_bounds(xyz)-centre)/span
            end = (box[0,1]<-.28 or (box[0,1]>.09 and box[1,1]>.34
                   and material in COATS))
            if (not end and (max(abs(box[:,0]))<.24 or box[0,1]>.38)) or box[1,2]<.04:
                continue
            i,j = key
            mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
            index = list(mesh.get("_source_primitives",range(len(mesh["primitives"])))).index(j)
            primitive = mesh["primitives"][index]
            ix = primitive_streams(doc,data,primitive)[-1]
            mapped = (material=="glass" and "material" in primitive
                      and mapped_alpha(doc["materials"][primitive["material"]]))
            for island in _components(xyz,ix,weld=weld or material=="glass"):
                ids = np.unique(island)
                extent = (_bounds(xyz[ids])-centre)/span
                side = 1 if extent[:,0].mean()>0 else -1
                item = Island((*key,side),ids,extent,material,mapped)
                if end:
                    contents.append(item)
                if material=="light" or extent[0,1]>.38 or extent[1,1]<-.4:
                    continue
                if side<0:
                    extent = extent.copy()
                    extent[:,0] = -extent[::-1,0]
                if extent[0,0]>.2:
                    yield side,item._replace(box=extent)
    selected = _assign(boxes,materials,components,loose)
    if not selected:
        return
    # The reflected side view and the signed body view share the same
    # index arrays. Never claim a door or opening twice.
    from end_shells import covers
    panes = {role:(_bounds(np.vstack([v for _,v in resolved[role].values()]))-centre)/span
             for role in ("windscreen","windscreen_r") if resolved.get(role)}
    if panes:
        coats = {key:(_bounds(xyz)-centre)/span for key,(xyz,m) in loose.items()
                 if key not in assigned and m in COATS}
        excluded = {id(p.ids) for parts in selected.values() for p in parts}
        ends = []
        for p in contents:
            if id(p.ids) in excluded or p.key[:2] in assigned:
                continue
            if (p.box[0,1]<-.28 and p.box[1,1]<-.16) or p.key[:2] in coats:
                ends.append(p)
        selected.update(covers(resolved,coats,panes,ends))
    uses = defaultdict(list)
    for role,pieces in selected.items():
        for item in pieces:
            uses[id(item)].append(role)
    for role,pieces in selected.items():
        chunks = defaultdict(list)
        for item in pieces:
            if len(uses[id(item)])==1:
                chunks[item.key[:2]].append(item.ids)
        for key,pieces_ids in chunks.items():
            ids = np.concatenate(pieces_ids)
            points = loose[key][0]
            if len(ids)!=len(points):
                subsets[role,key] = ids
            resolved[role][key] = key[0],points[ids]
