"""Recover rigid covers only where both an opening and a separate skin exist."""
from collections import defaultdict
from itertools import product

import numpy as np

from component_hints import extents
from door_shells import COATS
from end_shells import _central, _front
from glb_geometry import primitive_streams
from vehicle_glass import _components


def _grouped(loose, assigned):
    result = defaultdict(dict)
    for key, (xyz, material) in loose.items():
        if key not in assigned:
            result[key[0]][key] = xyz, material
    return result


def _origin(node, matrix):
    # Unlike a node's implicit (0,0,0), a GTA bind origin is authored.
    from articulation import _pivot
    if "pivot" not in node.get("extras", {}) and not ({"translation","matrix"} & node.keys()):
        return None
    return _pivot(node, matrix)


def _end(box, hinge):
    """Match physical ends, even when boot and bonnet are interchanged."""
    a,b = box
    if not (_central(box) and a[1]*b[1] > 0 and a[2] > .16 and b[2] > .42
            and min(np.ptp(box,axis=0)[1:]) > .005 and abs(hinge[0]) < .08):
        return None
    front = a[1] > 0
    if max(abs(a[1]),abs(b[1])) < .34 or max(b[1:]-a[1:]) < .13:
        return None
    if (abs(hinge[1] - (a if front else b)[1]) > .4*(b[1]-a[1])
            or abs(hinge[2]-b[2]) > .13):
        return None
    return "hood" if front else "trunk"


def _accessories(skin, parts, centre, span):
    """A detached detail must fit inside the shell and meet its visible skin.

    A tail lamp can span the fixed wing and the moving lid. Reject the
    whole node in that case, rather than pulling its outer half with it.
    """
    bounds = extents([skin])
    cell = .015*span[0]
    cells = set(map(tuple,np.floor((skin-centre)/cell).astype(np.int64)))
    neighbours = list(product((-1,0,1), repeat=3))
    for node, rows in parts.items():
        xyz = np.vstack([v for v,_ in rows.values()])
        if ((xyz.min(0) < bounds[0] - .006*span).any() or
                (xyz.max(0) > bounds[1] + .006*span).any()):
            continue
        # Reject internal hardware whose bounds merely overlap the lid.
        sample = xyz[np.linspace(0,len(xyz)-1,min(len(xyz),128),dtype=int)]
        grid = np.floor((sample-centre)/cell).astype(np.int64).tolist()
        close = sum(any((x+i,y+j,z+k) in cells for i,j,k in neighbours) for x,y,z in grid)
        if close >= .5*len(grid):
            yield node, rows


def _marker_links(resolved, grouped, doc, nodes, matrices, centre, span):
    markers = []
    for i, ((role, root),_) in nodes.items():
        marker = doc["nodes"][i]
        if i!=root or role not in ("hood","trunk") or "mesh" in marker or marker.get("children"):
            continue
        pivot = _origin(marker,matrices[i])
        if pivot is not None:
            markers.append((i,pivot))
    if not markers:
        return {}
    matches = defaultdict(list)
    for i, parts in grouped.items():
        if not any(material in COATS for _,material in parts.values()):
            continue
        pivot = _origin(doc["nodes"][i],matrices[i])
        if pivot is None:
            continue
        box = (extents(xyz for xyz,_ in parts.values())-centre)/span
        role = _end(box,(pivot-centre)/span)
        if role and role not in resolved:
            for marker, origin in markers:
                if np.linalg.norm((pivot-origin)/span) <= 1e-4:
                    matches[role].append((marker,i))
    result = {}
    for role, options in matches.items():
        if len(options)!=1:
            # Do not let a conflicting authored group fall through to
            # geometry-only inference on one of its members.
            for _,i in options:
                grouped.pop(i,None)
            continue
        root, owner = options[0]
        rows = grouped.pop(owner)
        selected = {key:(root,xyz) for key,(xyz,_) in rows.items()}
        skin = np.vstack([xyz for _,xyz in selected.values()])
        for i, details in list(_accessories(skin,grouped,centre,span)):
            # Separate prints need actual surface contact, not a few nearby vertices.
            if doc.get("materials") and all(_overlay_material(doc,k,m) for k,(_,m) in details.items()):
                continue
            for key, (xyz,_) in details.items():
                selected[key] = root,xyz
            grouped.pop(i)
        result[role] = selected
    return result


def _primitive(doc, key):
    i,j = key
    mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
    index = list(mesh.get("_source_primitives",range(len(mesh["primitives"])))).index(j)
    return mesh["primitives"][index]


def _faces(doc, data, key, xyz, weld):
    ix = primitive_streams(doc,data,_primitive(doc,key))[-1]
    return _components(xyz,ix,weld=weld)


def _islands(doc, data, key, xyz, weld):
    for group in _faces(doc,data,key,xyz,weld):
        yield np.unique(group)


def _lamp_inserts(parts, loose, grouped, doc, data, span):
    """Match complete islands behind an attached lens with a known emitter.

    The inner indicator may share a primitive with the fender indicator,
    even when the moving and fixed covers are completely separate. A skin
    alone is insufficient to identify which lamps belong to the lid.
    """
    emitters = [extents([xyz]) for key,(_,xyz) in parts.items() if loose[key][1]=="light"]
    if not emitters:
        return
    def boxes(key,xyz):
        for ids in _islands(doc,data,key,xyz,True):
            a,b = extents([xyz[ids]])
            width,depth,height = (b-a)/span
            if not (0 < width < .4 and 0 < height < .24 and 0 < depth < .12):
                continue
            # Allow the housing to extend a little behind its transparent cover.
            pad = (b[0]-a[0])*np.array([.01,.05,.01])
            yield a-pad,b+pad

    def inside(u,v,box):
        return (u>=box[0]).all() and (v<=box[1]).all()

    lenses = [box for key,(_,xyz) in parts.items() if loose[key][1]=="glass"
              for box in boxes(key,xyz) if any(inside(u,v,box) for u,v in emitters)]
    if not lenses:
        return
    # Do not steal a small diode inside both the outer and inner cover.
    others = [box for rows in grouped.values() for key,(xyz,mat) in rows.items()
              if mat=="glass" for box in boxes(key,xyz)]
    for rows in grouped.values():
        for key,(xyz,material) in rows.items():
            if material not in ("light","matte","gloss","chrome","metal","plastic"):
                continue
            lo,hi = extents([xyz])
            # Avoid scanning unrelated body and interior meshes.
            if (((hi-lo)[1:]>span[1:]*.55).any() or
                    not any((hi>=a).all() and (lo<=b).all() for a,b in lenses)):
                continue
            take = []
            for ids in _islands(doc,data,key,xyz,True):
                u,v = extents([xyz[ids]])
                if (any(inside(u,v,box) for box in lenses)
                        and not any(inside(u,v,box) for box in others)):
                    take.append(ids)
            if take:
                yield key,np.concatenate(take)


def _front_skin(points, pane, centre, span):
    if len(points)<24:
        return
    box = (extents([points])-centre)/span
    if not _front(box,pane):
        return
    # Require full-width support along both the cowl and nose.
    progress = (points[:,1]-points[:,1].min())/np.ptp(points[:,1])
    width = np.ptp(points[:,0])
    if all(len(edge)>=3 and np.ptp(edge[:,0])>=.55*width
           for edge in (points[progress<.22],points[progress>.78])):
        return box


def _facing(points, triangles, footprint):
    """Signed plan area ignores a narrow ring, an edge strip or a closed box."""
    a,b,c = points[np.asarray(triangles).reshape(-1,3)].transpose(1,0,2)
    area = np.cross(b-a,c-a)[:,2].sum()*.5
    return np.sign(area) if abs(area) >= .3*footprint else 0


def _inset_details(xyz, joined, remaining, floor, size, scale):
    """Catch separate rib faces on the paint, not hardware below the recess."""
    from glass_contact import _intersection

    # Process complete joined islands, including tiny disconnected UV caps.
    pending = [i for _,faces in remaining for i in faces]
    if not pending:
        return
    skin = xyz[np.concatenate(joined).reshape(-1,3)]
    lower,upper = skin[:,:,:2].min(1),skin[:,:,:2].max(1)
    for group in _components(xyz,pending):
        ids = np.unique(group)
        pts = xyz[ids]
        lo,hi = extents([pts])
        if len(ids)<3 or ((hi-lo)[:2] > .15*size[:2]).any():
            continue
        overlap = (upper>=lo[:2]).all(1) & (lower<=hi[:2]).all(1)
        if not overlap.any() or (int(overlap.sum())+len(floor))*len(pts)>8_000_000:
            continue
        _,base = _intersection(floor,pts[:,:2])
        if not np.isfinite(base).all() or (pts[:,2]-base < .01*scale).any():
            continue
        _,face = _intersection(skin[overlap],pts[:,:2])
        hit = np.isfinite(face)
        if hit.mean()>=.8 and np.max(np.abs(pts[hit,2]-face[hit]))<=.006*scale:
            yield ids


def _lined_opening(grouped, doc, data, candidate, centre, span):
    """Corroborate an indexed seam with a moving liner AND a fixed recess.

    Some exporters leave the outer rim coincident with the fenders. A UV
    seam by itself is never evidence. Require opposing sheets spanning the
    opening, both meeting its actual contour and the lower one recessed.
    """
    key, faces, box, pieces = candidate
    xyz = grouped[key[0]][key][0]
    ids = np.unique(faces)
    size = np.ptp(box,axis=0)
    footprint = np.prod((size*span)[:2])
    facing = _facing(xyz,faces,footprint)
    if not facing:
        return
    def seam(points):
        # Independent exported buffers can differ at float32 precision.
        return set(map(tuple,np.round((points-centre)/span,5)))

    skin = seam(xyz[ids])
    liners, floors = [], []
    for parts in grouped.values():
        for pair,(v,material) in parts.items():
            if material not in ("interior","matte","carbon","plastic","metal"):
                continue
            low,high = (extents([v])-centre)/span
            if (low[:2]>box[0,:2]+.01).any() or (high[:2]<box[1,:2]-.01).any():
                continue
            for other in _faces(doc,data,pair,v,False):
                if len(other)<24:
                    continue
                group = np.unique(other)
                pts = v[group]
                bounds = (extents([pts])-centre)/span
                gap = np.abs(bounds-box)
                if gap[:,:2].max()>.01 or gap[:,2].max()>.06:
                    continue
                common = skin & seam(pts)
                if len(common)<8 or (np.ptp(list(common),axis=0)[:2] + 1.e-5 < .75*size[:2]).any():
                    continue
                support = _facing(v,other,footprint)
                if support==-facing and gap[:,2].max()<.01:
                    liners.append((pair,group))
                elif support==facing and bounds[1,2]<box[1,2]-.01:
                    floors.append((pair,group,v[np.asarray(other).reshape(-1,3)]))
    if len(liners)!=1 or len(floors)!=1:
        return

    # Carry inset painted vents on the same side of the seam. A shared
    # corner alone does not establish a join. Never take the apron, a
    # fender or an isolated patch merely because it fits the box.
    joined = [faces]
    remaining = []
    for piece in pieces:
        if piece is faces:
            continue
        chunk = np.unique(piece)
        pts = xyz[chunk]
        low,high = (extents([pts])-centre)/span
        if (low>=box[0]-.008).all() and (high<=box[1]+.008).all():
            remaining.append((seam(pts),piece))
    while remaining:
        previous = len(joined)
        for i in range(len(remaining)-1,-1,-1):
            edge, piece = remaining[i]
            if len(edge & skin)>=2:
                joined.append(piece)
                skin.update(edge)
                remaining.pop(i)
        if previous==len(joined):
            break
    ids = np.unique(np.concatenate(joined))
    details = _inset_details(xyz,joined,remaining,floors[0][2],size*span,span[2])
    return (key,np.concatenate([ids,*details]),box),liners[0],floors[0][:2]


def _cover_skin(grouped, doc, data, pane, centre, span):
    """Prefer a detached skin. Never cut triangles through a shell."""
    candidates = []
    possible = []
    for parts in grouped.values():
        for key,(xyz,material) in parts.items():
            if material not in COATS or len(xyz)<24:
                continue
            lo,hi = (extents([xyz])-centre)/span
            if lo[0]>-.17 or hi[0]<.17 or hi[1]<.34 or hi[2]<.48:
                continue
            possible.append((key,xyz))
            for ids in _islands(doc,data,key,xyz,True):
                box = _front_skin(xyz[ids],pane,centre,span)
                if box is not None:
                    candidates.append((key,ids,box))
                    if len(candidates)>1:
                        return
    if candidates:
        return candidates[0],None,None
    for key,xyz in possible:
        pieces = _faces(doc,data,key,xyz,False)
        for faces in pieces:
            if len(faces)<24:
                continue
            box = _front_skin(xyz[np.unique(faces)],pane,centre,span)
            if box is not None:
                candidates.append((key,faces,box,pieces))
                if len(candidates)>1:
                    return
    if candidates:
        return _lined_opening(grouped,doc,data,candidates[0],centre,span)


def _trim(grouped, doc, data, skin, centre, span):
    """Capture matching liners and trim only along a verified common seam."""
    key,ids,box = skin
    seams = set(map(tuple,grouped[key[0]][key][0][ids]))
    result = {key:ids}
    for parts in grouped.values():
        for pair,(xyz,material) in parts.items():
            if (pair==key or material in ("glass","light","tyre","wheel") or
                    xyz[:,1].max()<centre[1]+box[0,1]*span[1]):
                continue
            # A different material may join a bumper at a coincident seam.
            # Only take independent indexed islands, never the bumper itself.
            if not any(tuple(point) in seams for point in xyz):
                continue
            take = []
            for group in _islands(doc,data,pair,xyz,False):
                pts = xyz[group]
                low,high = (extents([pts])-centre)/span
                if (low<box[0]-.008).any() or (high>box[1]+.008).any():
                    continue
                if len(seams.intersection(map(tuple,pts)))>=3:
                    take.append(group)
            if take:
                result[pair] = np.concatenate(take)
    return result


def _overlay_material(doc, key, role):
    """Only printed trim. Do not infer this from filenames or colours."""
    if role not in {"accent","matte","gloss","metal","trim","plastic","chrome"}:
        return False
    index = _primitive(doc,key).get("material")
    if index is None:
        return False
    material = doc["materials"][index]
    if material.get("pbrMetallicRoughness",{}).get("baseColorTexture") is None:
        return False
    from surface_opacity import mapped_alpha
    extra = material.get("extras")
    shader = extra.get("sourceShader") if isinstance(extra,dict) else None
    return (shader in ("vehicle_badges","vehicle_decal") or
            material.get("alphaMode")=="MASK" or mapped_alpha(material))


def _exclusive_cover(mark, skin, other, clearance, end):
    """Require a single, complete sheet behind every projected triangle."""
    from glass_roof import _upper, _overlay, _clip, _normals
    # Use the dominant outward projection for a horizontal or upright lid.
    normal = _normals(mark).sum(0)
    if abs(normal[1])>abs(normal[2]):
        if normal[1]*end<=0.:
            return False
        mark,skin,other = (t[:,:,[2,0,1]]*[end,1,end] for t in (mark,skin,other))
    if len(_upper(mark))!=len(mark):
        return False
    skin = _upper(skin)
    if not len(skin) or len(mark)*(len(skin)+len(other))>8192:
        return False
    contact = _overlay(mark,skin)
    if contact is None:
        return False
    pieces,under,areas = contact
    gap = pieces[:,:,2]-under[:,:,2]
    if (gap< -1.e-6*clearance).any() or (gap>clearance).any():
        return False

    # An overlap could compensate an equal-sized hole in the area sum.
    # Also reject any piece resting on a second, stationary face.
    area = areas.sum()
    if area<=0.:
        return False
    pieces = pieces[areas>0.]
    if len(pieces)*(len(pieces)+len(other))>65536:
        return False
    fixed = other[_normals(other)[:,2]>0.]
    candidates = np.concatenate((fixed,pieces))
    low,high = candidates.min(1),candidates.max(1)
    for i,face in enumerate(pieces):
        a,b = face.min(0),face.max(0)
        a[2] -= clearance
        b[2] += clearance
        hit = (low<b).all(1) & (high>a).all(1)
        for j in np.flatnonzero(hit[:len(fixed)+i]):
            clipped = _clip(face,candidates[j])
            if not clipped or _normals(np.asarray(clipped))[:,2].sum()<=area*1.e-9:
                continue
            if j<len(fixed):
                normal = _normals(fixed[j:j+1])[0]
                depth = (np.asarray(clipped)-fixed[j,0]) @ normal/normal[2]
                if depth.min()>clearance or depth.max()<-clearance:
                    continue
            return False
    return True


def _overlay_support(resolved, loose, prints, doc, data, subsets, span, gap):
    """Separate the actual cover faces from stationary wings in a shared stream."""
    from articulation import PANELS
    solid = (*COATS,"carbon","metal","plastic","matte","gloss","chrome","trim")
    meshes = {key:xyz for key,(xyz,mat) in loose.items()
              if key not in prints and mat in solid}
    panels = {}
    for role in PANELS:
        for key,(root,xyz) in resolved.get(role,{}).items():
            if (role,key) not in subsets:
                meshes[key] = xyz
            if (role in ("hood","trunk") and np.ptp(xyz[:,0])>=span[0]*.25 and
                    (key not in loose or loose[key][1] in (*COATS,"carbon"))):
                panels[key] = role,root,extents([xyz])
    if not panels:
        return {},{}

    roots = {}
    groups = defaultdict(list)
    for key,xyz in meshes.items():
        lo,hi = extents([xyz])
        if not any((lo<=b+gap).all() and (hi>=a-gap).all()
                   for _,_,(a,b) in panels.values()):
            continue
        ix = np.asarray(primitive_streams(doc,data,_primitive(doc,key))[-1]).reshape(-1,3)
        role,root,_ = panels.get(key,(None,None,None))
        mask = subsets.get((role,key))
        if mask is not None:
            owned = np.isin(ix,mask).all(1)
            groups[None].append(xyz[ix[~owned]])
            ix = ix[owned]
        if len(ix):
            groups[role].append(xyz[ix])
            if role:
                roots.setdefault(role,root)
    geometry = {}
    for role,rows in groups.items():
        tris = np.concatenate(rows)
        geometry[role] = tris,tris.min(1),tris.max(1)
    return roots,geometry


def _overlays(resolved, loose, explicit, doc, data, subsets, span):
    """Only unassigned, fully seated islands may follow an existing cover."""
    if not (resolved.get("hood") or resolved.get("trunk")) or not doc.get("materials"):
        return
    occupied = {key for parts in resolved.values() for key in parts} | set(explicit)
    prints = {key for key,(_,mat) in loose.items()
              if key not in occupied and _overlay_material(doc,key,mat)}
    if not prints:
        return
    gap = .005*span[2]
    roots,geometry = _overlay_support(resolved,loose,prints,doc,data,subsets,span,gap)
    if not roots:
        return
    for key in sorted(prints):
        xyz = loose[key][0]
        hits = defaultdict(list)
        for group in _faces(doc,data,key,xyz,True):
            ids = np.unique(group)
            lo,hi = extents([xyz[ids]])
            if ((hi-lo)>.1*min(span[:2])).any():
                continue
            def near(name):
                t,low,high = geometry[name]
                return t[((low<=hi+gap)&(high>=lo-gap)).all(1)]
            faces = xyz[np.asarray(group).reshape(-1,3)]
            matches = []
            for role in roots:
                skin = near(role)
                if not len(skin):
                    continue
                other = [near(name) for name in geometry if name!=role]
                fixed = np.concatenate(other) if other else np.empty((0,3,3))
                if _exclusive_cover(faces,skin,fixed,gap,1 if role=="hood" else -1):
                    matches.append(role)
            if len(matches)==1:
                hits[matches[0]].append(ids)
        for role,parts in hits.items():
            ids = np.unique(np.concatenate(parts))
            if len(ids)!=len(xyz):
                subsets[role,key] = ids
            resolved[role][key] = roots[role],xyz[ids]


def recover(resolved, loose, visible, controls, explicit, nodes, matrices, doc, data, subsets, evidence):
    lids = {"hood","trunk"}
    if (controls.get("mode","auto")!="auto" or
            lids.intersection(explicit.values()) or
            any(lids.intersection(controls.get(field,{})) for field in ("parts","pivots","colliders"))):
        return
    span = visible[1]-visible[0]
    if min(span)<=0:
        return
    centre = visible.mean(0)
    centre[2] = visible[0,2]
    assigned = {key for parts in resolved.values() for key in parts}
    grouped = _grouped(loose,assigned | set(explicit))
    if matrices is not None and not lids.issubset(resolved):
        matched = _marker_links(resolved,grouped,doc,nodes,matrices,centre,span)
        for role,parts in matched.items():
            resolved[role] = parts
            evidence[role] = "Separate skin matched to an empty source hinge"
            for (i,_),(root,_) in parts.items():
                nodes[i] = ((role,root),(role,root))
            root = next(iter(parts.values()))[0]
            for key,ids in list(_lamp_inserts(parts,loose,grouped,doc,data,span)):
                xyz,_ = grouped[key[0]].pop(key)
                if len(ids)!=len(xyz):
                    subsets[role,key] = ids
                parts[key] = root,xyz[ids]
    _cover(resolved,grouped,loose,doc,data,subsets,evidence,centre,span)
    _overlays(resolved,loose,explicit,doc,data,subsets,span)


def _cover(resolved,grouped,loose,doc,data,subsets,evidence,centre,span):
    if ("hood" in resolved or not resolved.get("windscreen") or
            not {"door_left","door_right"}.issubset(resolved)):
        # Without a named hinge, require evidence of a segmented body.
        # This also excludes open-frame shells and isolated shell assets.
        return
    pane = (extents(p for _,p in resolved["windscreen"].values())-centre)/span
    if not _central(pane):
        return
    opening = _cover_skin(grouped,doc,data,pane,centre,span)
    if opening is None:
        return
    skin,liner,floor = opening
    trim = _trim(grouped,doc,data,skin,centre,span)
    if liner is not None:
        key,ids = liner
        trim[key] = np.union1d(trim.get(key,ids),ids)
        key,ids = floor
        if key in trim:
            trim[key] = np.setdiff1d(trim[key],ids)
            if not len(trim[key]):
                del trim[key]
    for key,ids in trim.items():
        xyz = loose[key][0]
        if len(ids)!=len(xyz):
            subsets["hood",key] = ids
        resolved.setdefault("hood",{})[key] = key[0],xyz[ids]
    evidence["hood"] = ("Indexed front skin with opposing liner and fixed recess" if liner
                        else "Detached front skin and matching seams")
