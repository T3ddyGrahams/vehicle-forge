"""Identify physically separate glass islands before fitting window regulators."""
from collections import defaultdict

import numpy as np

from glb_geometry import primitive_streams
from vehicle_glass import _components


def rear_support(parts, nodes, visible):
    """Distinguish a cabin partition from glass carried by a tailgate.

    Resolve ownership after sorting lids by physical location. An engine
    cover can be called a bonnet even when it opens at the rear.
    """
    sheet = parts.get("windscreen_r")
    if not sheet or visible is None:
        return None
    lid = parts.get("trunk")
    if lid:
        roots = {r for r,_ in lid.values()}
        parents = {nodes.get(i,(None,None))[1] for i,_ in sheet}
        if parents and all(p and p[1] in roots for p in parents):
            return "trunk"
    pts = np.vstack([v for _,v in sheet.values()])
    low, high = pts.min(0), pts.max(0)
    span = visible[1]-visible[0]
    if min(span)<=0:
        return None
    if not lid:
        # A pane deep in the passenger cell is a fixed partition. A rear
        # opening with no separable frame has no part to travel with either.
        return "body"
    panel = np.vstack([v for _,v in lid.values()])
    a,b = panel.min(0),panel.max(0)
    centre = (low+high)*.5
    if centre[2] > b[2] or centre[1] > b[1]:
        return "body"
    # Separate mesh exports sometimes lose the parent. Only infer movement
    # when the opening lies inside the measured frame, allowing its seals.
    margin = .025*span
    if (low>=a-margin).all() and (high<=b+margin).all():
        return "trunk"
    return None


def native_support(name, groups, links):
    """Resolve a pane through regulators and droop joints to its moving parent."""
    owners = {key:role for role,pair in links.items() for key in pair}
    seen = set()
    while name in groups and name not in seen:
        seen.add(name)
        name = groups[name]["parent"]
        if name in owners:
            return owners[name]
        if name == "chassis":
            return "body"
    return None


def auxiliary_side(name):
    """Some exports use the middle-window token for a fixed roof or side pane."""
    import re
    key = re.sub(r"__vf_\d+$", "", str(name).casefold())
    match = re.search(r"(?:^|[^a-z0-9])window[_. -]+([lr])m(?:[0-9]+)?$", key)
    return match[1] if match else None


def rear_quarters(unowned, parts, controls, explicit):
    """Resolve paired body glass behind the rear openings.

    A name alone is not reliable. Keep roof panels, sliding glass and
    asymmetric or ambiguous inserts on their original component.
    """
    sides = ("l","r")
    roles = {"window_quarter_"+s+"r" for s in sides}
    if (controls.get("mode","auto")!="auto" or roles.intersection(parts)
            or roles.intersection(explicit.values())
            or any(roles.intersection(controls.get(field,{}))
                   for field in ("parts","colliders","pivots"))):
        return {}
    result = {}
    boxes = []
    for side in sides:
        rear = parts.get("window_"+side+"r")
        sheet = unowned.get(side)
        if not sheet or not rear or len({i for i,_ in sheet.values()})!=1:
            return {}
        pane = np.vstack([v for _,v in rear.values()])
        xyz = np.vstack([v for _,v in sheet.values()])
        mirror = np.array([-1 if side=="l" else 1,1,1])
        edge = pane*mirror
        low,high = (xyz*mirror).min(0),(xyz*mirror).max(0)
        lower,upper = edge.min(0),edge.max(0)
        extent = high-low
        # Both surfaces must be on the same side and overlap in height.
        # The auxiliary pane is behind the rear door, never across its centre.
        if (min(extent[1:])<=0 or lower[0]<=0 or low[0]<=0
                or high[0]<lower[0] or low[0]>upper[0]
                or high[2]<=lower[2] or low[2]>=upper[2]
                or (low[1]+high[1])*.5>=lower[1] or high[1]>(lower[1]+upper[1])*.5):
            return {}
        boxes.append(np.array([low,high]))
        result["window_quarter_"+side+"r"] = sheet
    left,right = boxes
    if np.max(np.abs(left-right)) > .1*min(np.linalg.norm(np.ptp(box,axis=0)) for box in boxes):
        return {}
    return result


def _same_lens(cover, emitter):
    # Compare both point sets, not just their boxes. Thin covers often wrap
    # a duplicate of the actual emitter with an extra lip around its edge.
    if min(len(cover),len(emitter))<3 or len(cover)*len(emitter)>4_000_000:
        return False
    size = np.sort(np.ptp(emitter,axis=0))
    tolerance = min(.005*size[2],.08*size[1])
    if (tolerance<=0 or np.max(np.abs(cover.min(0)-emitter.min(0)))>tolerance
            or np.max(np.abs(cover.max(0)-emitter.max(0)))>tolerance):
        return False
    hit = np.zeros(len(emitter),bool)
    step = max(1,65536//len(emitter))
    for start in range(0,len(cover),step):
        delta = cover[start:start+step,None,:]-emitter
        near = np.einsum("ijk,ijk->ij",delta,delta)<=tolerance**2
        if not near.any(axis=1).all():
            return False
        hit |= near.any(axis=0)
    return hit.all()


def separate_lenses(parts, panes, nodes, emitters, controls, explicit):
    """Release a nested lamp cover only to its own enclosing moving panel."""
    if controls.get("mode","auto")!="auto" or not emitters:
        return {}
    protected = set(explicit.values())
    for field in ("parts","colliders","pivots"):
        protected.update(controls.get(field,{}))
    result = {}
    for pane in panes:
        sheets = parts.get(pane)
        if not sheets or pane in protected:
            continue
        for key,(root,cover) in list(sheets.items()):
            # A dedicated window node and its main sheet always survive.
            # Only a child which inherited that name can be an unrelated lens.
            if key[0]==root or key in explicit or key[0] not in nodes:
                continue
            parent = nodes[key[0]][1]
            if not parent or parent[0] in protected:
                continue
            if not any(i==root and np.linalg.norm(np.ptp(xyz,axis=0))>np.linalg.norm(np.ptp(cover,axis=0))
                       for (i,_),(_,xyz) in sheets.items()):
                continue
            panel = parts.get(parent[0],{})
            matches = [lamp for lamp in panel.keys() & emitters
                       if lamp not in explicit and panel[lamp][0]==parent[1]
                       and _same_lens(cover,panel[lamp][1])]
            if len(matches)==1:
                result[key] = matches[0]
                panel[key] = parent[1],cover
                del sheets[key]
    return result


def printed_grid(points, triangles, sheet, faces):
    """Recognize fine parallel elements on a curved pane, not its frame.

    Work entirely in the shared fitted space. Require a group of distinct
    traces inside the opening and check every used vertex against the
    triangles of the sheet. Fall back to the original parent on ambiguity.
    """
    points = np.asarray(points, dtype=float)
    sheet = np.asarray(sheet, dtype=float)
    indices = np.asarray(triangles, dtype=np.intp).ravel()
    faces = np.asarray(faces, dtype=np.intp).reshape(-1,3)
    # Bound speculative matching, even with a highly tessellated source.
    if not len(faces) or len(indices)<9 or len(indices)>65535 or len(points)>65535:
        return False
    used = np.unique(indices)
    if len(used)*len(faces)>8_000_000:
        return False
    panel = sheet[np.unique(faces)]
    if len(panel)<3:
        return False
    center = panel.mean(axis=0)
    axes = np.linalg.svd(panel-center,full_matrices=False)[-1].T
    span = np.ptp((panel-center)@axes,axis=0)
    width,height = span[:2]
    if min(width,height)<=0 or span[2]>.5*height:
        return False
    uvw = (points-center)@axes
    bands = []
    for group in _components(points,indices):
        rows = uvw[np.asarray(group).reshape(-1,3)]
        low,high = rows.min(axis=(0,1)),rows.max(axis=(0,1))
        length,depth = (high-low)[:2]
        if length < .35*width or depth > .20*height:
            return False
        a,b,c = rows.transpose(1,0,2)
        area = .5*np.linalg.norm(np.cross(b-a,c-a),axis=1).sum()
        if not (0 < area < .01*height*length):
            return False
        bands.append(.5*(high[1]+low[1]))
    if len(bands)<3 or np.ptp(bands)<.15*height:
        return False

    def cross2(a,b):
        return a[...,0]*b[...,1]-a[...,1]*b[...,0]
    a,b,c = ((sheet-center)@axes)[faces].transpose(1,0,2)
    u,v = b-a,c-a
    denom = cross2(u,v)
    denom[np.abs(denom) < width*height*1.e-12] = np.nan
    batch = max(1,65536//len(faces))
    for start in range(0,len(used),batch):
        offset = uvw[used[start:start+batch],None,:]-a
        f,g = cross2(offset,v)/denom, cross2(u,offset)/denom
        inside = (f>=-1.e-5) & (g>=-1.e-5) & (f+g<=1.00001)
        distance = np.abs(offset[:,:,2]-f*u[:,2]-g*v[:,2])
        if not (inside & (distance<=height/60)).any(axis=1).all():
            return False
    return True


def bind_printed_grids(rig, doc, data, materials, transforms, explicit, controls):
    """Move printed conductors with the sheet without changing the break map."""
    if controls.get("mode","auto") != "auto":
        return
    from articulation import _fit_points
    def fitted(matrix, primitive):
        xyz,_,_,_,indices = primitive_streams(doc,data,primitive)
        # primitive_streams already changed from glTF into vehicle axes.
        source = np.asarray(xyz)[:,[0,2,1]]*[1,1,-1]
        return _fit_points(matrix,source), indices

    sheets = defaultdict(list)
    for (node,index),name in rig.panes.items():
        sheets[node].append((index,name))
    for node,candidates in sheets.items():
        if len(candidates)!=1 or node not in transforms:
            continue
        surface,name = candidates[0]
        if name in controls.get("parts",{}) or (node,surface) in explicit:
            continue
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        ids = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        primitives = dict(zip(ids,mesh["primitives"],strict=True))
        panel = None
        for index,primitive in primitives.items():
            key = node,index
            if (index==surface or key in explicit or key in rig.fixed_glass or
                    key in rig.static_vertices or key in rig.panes):
                continue
            material = materials[primitive["material"]]
            if material.get("role") not in {"accent","matte","metal","trim","plastic"} or any(material.get("emission") or ()):
                continue
            parent = rig.selected.get(key)
            if parent and (parent in controls.get("parts",{}) or list(rig.selected.values()).count(parent)<2):
                continue
            if panel is None:
                panel,faces = fitted(transforms[node],primitives[surface])
            points,triangles = fitted(transforms[node],primitive)
            if not printed_grid(points,triangles,panel,faces):
                continue
            rig.selected.pop(key,None)
            rig.panes[key] = name
            rig.pane_traces[key] = name
            rig.details[name].setdefault("printedTraces",[]).append(list(key))


def upper_frame(sheet, door):
    """Infer a moving upper sash, excluding outboard mirrors and inboard trim.

    The body roof is not a sash: it stays fixed when the door opens. Only
    consider opaque geometry already assigned to this particular door.
    Incomplete doors or isolated trim cannot establish the absence of a frame.
    """
    sheet, door = np.asarray(sheet, float), np.asarray(door, float)
    if min(len(sheet), len(door)) < 4:
        return None
    lo, hi = sheet.min(0), sheet.max(0)
    width, length, height = hi-lo
    if (length <= 0 or height <= 0 or width >= height or lo[0]*hi[0] <= 0
            or not np.isfinite([*lo,*hi]).all() or not np.isfinite(door).all()):
        return None
    # Compare against the actual outer sheet, with room for its gasket.
    side = np.sign(lo[0])
    x = door[:,0]*side
    belt = max(lo[0]*side, hi[0]*side)
    scope = ((x >= belt-width-.35*height) & (x <= belt+.55*height)
             & (door[:,1] >= lo[1]-.12*length) & (door[:,1] <= hi[1]+.12*length))
    nearby = door[scope]
    if len(nearby) < 4:
        return None
    a, b = nearby.min(0), nearby.max(0)
    if (min(hi[1],b[1])-max(lo[1],a[1]) < .65*length or a[2] > lo[2]-.5*height
            or b[2] < lo[2]-.12*height):
        return None
    top = nearby[nearby[:,2] >= hi[2]-.12*height]
    if len(top) >= 2 and np.ptp(top[:,1]) > .12*length:
        return True
    if b[2] < lo[2]+.55*height:
        return False
    return None


def frame_modes(rig, supports, leaves):
    """Only override the edge convention for supported door and glass pairs."""
    for side, door in (("l","door_left"), ("r","door_right")):
        for axle, suffix in (("f",""), ("r","_rear")):
            name = "window_"+side+axle
            if name in leaves and door+suffix in supports:
                verdict = upper_frame(leaves[name], supports[door+suffix])
                if verdict is not None:
                    rig.details[name]["upperFrame"] = verdict


def contact_sheet(parts):
    """Use the main sheet, excluding any small displaced accessory lenses."""
    def projected_area(points):
        span = np.sort(np.ptp(points,axis=0))
        return span[1]*span[2]
    return max((xyz for _,xyz in parts.values()), key=projected_area)


def pane_islands(sections):
    """Return only unambiguous outboard inserts and separate end panes.

    Work on connected triangles, never on a positional slice through glass.
    Score by projected area, not vertex count. The metric distinguishes a
    densely tessellated mirror from the larger, sparse main sheet. Overlapping
    inner and outer skins and thin edge caps travel on the same regulator.
    """
    islands = []
    for key,(xyz,indices) in sections.items():
        for faces in _components(xyz,indices):
            used = np.unique(faces)
            tri = xyz[np.asarray(faces).reshape(-1,3)]
            crossed = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
            area = np.abs(crossed[:,0]).sum()
            points = xyz[used]
            low,high = points.min(axis=0),points.max(axis=0)
            span = high-low
            # A double-sided insert has two faces but occupies only one opening.
            area = min(.5*area, span[1]*span[2])
            islands.append((area,key,used,low,high))
    if len(islands)<2:
        return {}
    main,_,_,lo,hi = max(islands,key=lambda x:x[0])
    length,height = (hi-lo)[1:]
    if min(main,length,height)<=0.:
        return {}
    detached = defaultdict(dict)
    for area,key,used,low,high in islands:
        if area>=main:
            continue
        width,rise = (high-low)[1:]
        gap = max(lo[0]-high[0],low[0]-hi[0])
        overlap = min(hi[1],high[1])-max(lo[1],low[1])
        kind = None
        if gap>min(length,height)*.08 and width<length*.5 and rise<height*.6:
            # Only classify an insert as mirror glass on the outboard side.
            if min(abs(low[0]),abs(high[0]))>max(abs(lo[0]),abs(hi[0])):
                kind = "outboard"
        elif (overlap<width/8 and gap<=height*.05 and area<main*.65
              and width>length*.08 and rise>height*.35):
            kind = "fixed"
        if kind:
            detached[key].update(dict.fromkeys(used.tolist(),kind))
    return dict(detached)


def separate(role, parts, doc, data, manual, subsets=None):
    if subsets and any((role,key) in subsets for key in parts):
        # The original index buffer also addresses geometry outside this
        # already isolated opening. It cannot index the subset of vertices.
        return parts,{}
    if manual or role not in {"window_lf","window_rf","window_lr","window_rr"}:
        return parts,{}
    sections = {}
    for key,(_,xyz) in parts.items():
        i,j = key
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        index = list(mesh.get("_source_primitives",range(len(mesh["primitives"])))).index(j)
        faces = primitive_streams(doc,data,mesh["primitives"][index])[-1]
        sections[key] = (xyz,faces)
    fixed = pane_islands(sections)
    if not fixed:
        return parts,{}
    moving = {}
    for key,(root,xyz) in parts.items():
        mask = np.ones(len(xyz),bool)
        mask[list(fixed.get(key,{}))] = False
        if mask.any():
            moving[key] = root,xyz[mask]
    return (moving,fixed) if moving else (parts,{})


def bind_fixed(anchor, table, skeleton, regions, fixed):
    """A fixed insert travels with its door, never with the moving pane."""
    if not fixed:
        return {}
    parent = skeleton[table[anchor]["parent"]]
    if parent["index"] not in regions:
        parent = table["chassis"]
    side = "l" if anchor.startswith("window_l") else "r"
    mirror = table.get("mirror_"+side)
    frame = parent["name"]
    outside = frame
    if (mirror is not None and mirror["parent"]==parent["index"] and
            mirror["index"] in regions and frame.startswith("door_")):
        outside = mirror["name"]
    return {key:{i:outside if kind=="outboard" else frame for i,kind in ids.items()}
            for key,ids in fixed.items()}


def _screen(points, body, span, triangles):
    """Recognise a transverse sheet at a cabin end in vehicle coordinates."""
    if len(points) < 4:
        return None
    local = (points - body.mean(0)) / span
    lo, hi = local.min(0), local.max(0)
    width, length, height = hi-lo
    # Must straddle the centreline, extend to the upper cabin and leave
    # room for the pillars. Exclude roof inserts, spoilers and lamp bars.
    if (lo[0] > -.19 or hi[0] < .19 or abs(lo[0]+hi[0]) > .12 or width < .42
            or hi[2] < .25 or lo[2] < -.08 or height < .13 or length > .34):
        return None
    side = 1 if hi[1]+lo[1] > 0 else -1
    if max(lo[1]*side, hi[1]*side) < .14 or min(lo[1]*side, hi[1]*side) < -.055:
        return None
    # A left/right lens pair can share a material and a bounding box.
    # Require real surface through the middle and a credible pane slope.
    centre = local[np.abs(local[:,0]) < width*.38]
    if len(centre) < 2 or np.ptp(centre[:,2]) < .6*height:
        # Coarse sheets can have just four corners and no central vertex.
        faces = local[triangles]
        other = np.roll(faces,1,axis=1)
        crossing = (faces[:,:,0] < 0) != (other[:,:,0] < 0)
        ends = faces[crossing]
        steps = other[crossing]-ends
        mid = ends[:,2] - ends[:,0]*steps[:,2]/steps[:,0]
        if len(mid) < 2 or np.ptp(mid) < .6*height:
            return None
    values, vectors = np.linalg.eigh(np.cov(points.T))
    normal = vectors[:,0]
    if (values[1] <= 0 or values[0] > .16*values[1] or abs(normal[0]) > .24
            or abs(normal[1]) < .2 or normal[1]*normal[2]*side < -.08):
        return None
    return "windscreen" if side > 0 else "windscreen_r"


def _same_opening(sheets):
    """Accept an inner skin inset in the same opening, never another window."""
    if len(sheets) == 1:
        return True
    outer = max((xyz for _,_,xyz in sheets),key=lambda p: np.linalg.norm(np.ptp(p,axis=0)))
    basis = np.linalg.eigh(np.cov(outer.T))[1]
    frame = (outer-outer.mean(0)) @ basis
    lo, hi = frame.min(0),frame.max(0)
    margin = .08 * (hi[1]-lo[1])
    for _,_,sheet in sheets:
        local = (sheet-outer.mean(0)) @ basis
        low, high = local.min(0),local.max(0)
        if ((low < lo-margin).any() or (high > hi+margin).any()
                or ((high-low)[1:] < .5*(hi-lo)[1:]).any()
                or abs(local[:,0].mean()) > margin):
            return False
    return True


def cabin_ends(resolved, glass, visible, controls, explicit, nodes, doc, data, subsets):
    """Group unowned glass by connected sheet, independent of primitive boundaries.

    A single material can span two screens, side glass and several light
    lenses. Keep every intact triangle on exactly one part, preserving
    source indices for the compiler, the preview and damage coverage.
    """
    if controls.get("mode","auto") != "auto" or not glass:
        return
    missing = {"windscreen","windscreen_r"} - resolved.keys() - set(explicit.values())
    for name in ("parts","colliders","pivots"):
        missing.difference_update(controls.get(name,{}))
    span = visible[1]-visible[0]
    if not missing or min(span) <= 0:
        return
    unowned = glass.keys() - {k for part in resolved.values() for k in part}
    candidates = defaultdict(list)
    for k in sorted(unowned):
        i,j = k
        pts = glass[k]
        if i in nodes or np.ptp(pts[:,0]) < .42*span[0]:
            continue
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        index = list(mesh.get("_source_primitives",range(len(mesh["primitives"])))).index(j)
        faces = primitive_streams(doc,data,mesh["primitives"][index])[-1]
        for island in _components(pts,faces):
            ids, local = np.unique(island,return_inverse=True)
            xyz = pts[ids]
            role = _screen(xyz,visible,span,local.reshape(-1,3))
            if role in missing:
                candidates[role].append((k,ids,xyz))
    for role, sheets in candidates.items():
        if not _same_opening(sheets):
            continue
        by_key = defaultdict(list)
        for key,ids,_ in sheets:
            by_key[key].append(ids)
        matched = {}
        for key,chunks in by_key.items():
            used = np.concatenate(chunks)
            if len(used) != len(glass[key]):
                subsets[role,key] = used
            matched[key] = key[0],glass[key][used]
        resolved[role] = matched
