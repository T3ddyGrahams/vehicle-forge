"""Separate verified wheel-only triangle groups in a transient glTF document."""
from collections import defaultdict

import numpy as np

from glb_geometry import MAX_GEOMETRY_BYTES, rows
from wheel_measure import CORNERS, bounds, circular, compatible
from wheel_topology import source_extra


def _partition(v, mid, size):
    # No cut through triangles or joins. Even one point crossing an axle
    # centre plane disqualifies the mesh. Keep its original owner instead.
    if len(v)<24 or (np.abs(v[:,0]-mid[0])<.20*size[0]).any() or (np.abs(v[:,2]-mid[2])<.10*size[2]).any():
        return
    corner = (v[:,0]>mid[0]).astype(int) + 2*(v[:,2]>mid[2])
    if np.ptp(corner):
        return {CORNERS[k]:np.flatnonzero(corner==k) for k in np.unique(corner)}


def _layout(doc,data,matrices):
    nodes = doc["nodes"]
    uses = defaultdict(int)
    # This path handles rigid, disjoint meshes, not skinned or articulated
    # panels. The GTA reader resolves skin assignments before this stage.
    if any("skin" in nodes[i] or source_extra(nodes[i]["name"]) for i in matrices):
        return
    extents, planes = [],set()
    candidates = {}
    count = 0
    for i,m in matrices.items():
        node = nodes[i]
        if "mesh" not in node:
            continue
        uses[node["mesh"]] += 1
        mesh = doc["meshes"][node["mesh"]]
        points = []
        for p in mesh["primitives"]:
            idx = p["attributes"]["POSITION"]
            count += doc["accessors"][idx]["count"]
            if count > 2_000_000:
                return
            v = np.asarray(rows(doc,data,idx,"VEC3",(5126,))) @ m[:3,:3].T + m[:3,3]
            mat = doc.get('materials',[])[p['material']] if 'material' in p else {}
            if mat.get('alphaMode')=='BLEND':
                planes.add(i)
            extents.append((i,v,None))
            points.append(v)
        if points and not node.get("children") and not any(
                p.get("mode",4)!=4 or p.get("targets") or p.get("extensions") for p in mesh["primitives"]):
            candidates[i] = points
    if not extents:
        return
    lo,hi,ignored = bounds(extents,planes)
    mid,size = (lo+hi)*.5,hi-lo
    if not np.isfinite(size).all() or not (1.45*size[0]<size[2]<3.6*size[0] and .14*size[2]<size[1]<.72*size[2]):
        return
    assemblies, measures, sources = {},{},{}
    for i,parts in candidates.items():
        points = np.vstack(parts)
        regions = _partition(points,mid,size)
        if not regions:
            # Already separate grounded wheels must never acquire duplicates.
            if circular(points,lo,hi):
                return
            continue
        if uses[nodes[i]["mesh"]]!=1:
            continue
        assemblies[i] = (parts,regions)
        for k,ids in regions.items():
            hit = circular(points[ids],lo,hi)
            if hit and (k not in measures or hit[2]>measures[k]["radius"]):
                measures[k] = dict(center=hit[1],radius=hit[2],width=hit[3])
                sources[k] = i
    if not compatible(measures,lo,hi):
        return
    for end in ("f","r"):
        a,b = measures["l"+end],measures["r"+end]
        if (abs(a["radius"]-b["radius"])>.08*a["radius"] or
                np.linalg.norm((a["center"]-b["center"])[1:])>.13*a["radius"]):
            return
    selected = defaultdict(lambda:defaultdict(list))
    for i,(pieces,regions) in assemblies.items():
        ids = np.empty(sum(map(len,pieces)),dtype="u1")
        points = np.vstack(pieces)
        for k,part in regions.items():
            ids[part] = CORNERS.index(k)
            hit = measures[k]
            d = points[part]-hit["center"]
            if np.abs(d[:,0]).max()>.84*hit["width"] or np.linalg.norm(d[:,1:],axis=1).max()>1.08*hit["radius"]:
                break
        else:
            mesh = doc["meshes"][nodes[i]["mesh"]]
            start = 0
            for j,(p,v) in enumerate(zip(mesh["primitives"],pieces,strict=True)):
                tri = (np.asarray(rows(doc,data,p["indices"],"SCALAR",(5121,5123,5125)))
                       if "indices" in p else np.arange(len(v))).reshape(-1,3)
                labels = ids[start:start+len(v)][tri]
                if (labels!=labels[:,:1]).any():
                    return
                start += len(v)
                for target in np.unique(labels):
                    ix = tri[labels[:,0]==target].ravel()
                    selected[i][CORNERS[target]].append((j,ix))
    if not set(sources.values()) <= set(selected):
        return
    return selected


def separate(doc,data,matrices):
    """Reuse whole primitive references, compact every attribute for split ones."""
    layout = _layout(doc,data,matrices)
    if not layout:
        return
    nodes,meshes = doc["nodes"],doc["meshes"]
    accessors,views,extra = [],[],bytearray()
    remapped = {}

    def add(stream,kind,component,normalized=False):
        if len(data)+len(extra)+stream.nbytes+3 > MAX_GEOMETRY_BYTES:
            raise ValueError("Wheel streams exceed the document budget.")
        extra.extend(bytes(-(len(data)+len(extra))%4))
        key = len(doc["accessors"])+len(accessors)
        entry = dict(type=kind,componentType=component,count=len(stream),
                     bufferView=len(doc["bufferViews"])+len(views))
        if normalized:
            entry["normalized"] = True
        accessors.append(entry)
        views.append(dict(buffer=0,byteOffset=len(data)+len(extra),byteLength=stream.nbytes))
        extra.extend(stream.tobytes())
        return key

    split = {}
    for i,groups in layout.items():
        mesh = meshes[nodes[i]["mesh"]]
        original = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for k,parts in groups.items():
            primitives = []
            for index,faces in parts:
                prim = mesh["primitives"][index]
                used,ix = np.unique(faces,return_inverse=True)
                if len(used)==doc["accessors"][prim["attributes"]["POSITION"]]["count"]:
                    primitives.append(prim)
                    continue
                attrs = {}
                for name,old in prim["attributes"].items():
                    key = (old,used.tobytes())
                    if key not in remapped:
                        a = doc["accessors"][old]
                        kind,ct,norm = a["type"],a["componentType"],a.get("normalized",False)
                        dt = {5121:"u1",5123:"<u2",5125:"<u4",5126:"<f4"}[ct]
                        raw = rows(doc,data,old,kind,(ct,),normalized=norm)
                        remapped[key] = add(np.asarray(raw,dtype=dt)[used],kind,ct,norm)
                    attrs[name] = remapped[key]
                primitives.append(dict(prim,attributes=attrs,indices=add(ix.astype("<u4"),"SCALAR",5125)))
            split[i,k] = dict(mesh,primitives=primitives,_source_primitives=[original[j] for j,_ in parts])
    if len(nodes)+len(split)+4>100000 or len(doc["accessors"])+len(accessors)>200000:
        return
    from light_assignments import fingerprint
    old = fingerprint(doc,data)
    if extra:
        new_data = bytearray(data)
        new_data.extend(extra)
        result = memoryview(new_data).toreadonly()
    else:
        result = data
    doc["accessors"].extend(accessors)
    doc["bufferViews"].extend(views)
    if "buffers" in doc:
        doc["buffers"][0]["byteLength"] = len(result)
    roots = doc["scenes"][doc.get("scene",0)]["nodes"]
    reserved = {n["name"] for n in nodes}
    def unique(name):
        while name in reserved:
            name += "_"
        reserved.add(name)
        return name

    for i in layout:
        # Keep the original frame and original indices of all unrelated nodes.
        del nodes[i]["mesh"]
    for k in CORNERS:
        root = dict(name=unique("wheel_"+k),children=[])
        roots.append(len(nodes))
        nodes.append(root)
        for i in layout:
            if (i,k) not in split:
                continue
            root["children"].append(len(nodes))
            nodes.append(dict(name=unique("group_"+k+"_"+str(i)),matrix=matrices[i].T.ravel().tolist(),
                              mesh=len(meshes),extras=dict(sourceWheelNode=i)))
            meshes.append(split[i,k])
    doc._recovered_wheels = {k:"group" for k in CORNERS}
    doc._wheel_identity = (fingerprint(doc,result),old)
    return result
