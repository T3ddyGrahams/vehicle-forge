"""Materialize missing wheel drawables on measured source sockets, before fitting.

This operates on a transient geometry document. Each visual instance refers to
the original vertex/index streams. It does not change any suspension matrix.
"""
import re
from collections import defaultdict

import numpy as np

from wheel_assembly import assembly_node, classify
from wheel_measure import CORNERS, circular, joint_hubs, wheel_clusters



def opposite_frame(source, target):
    """Turn a repeated GTA wheel outward without reversing tyre text or spoke UVs.

    These matrices still consume GTA-local vertices (X axle, Z up). The target
    joint may already turn the axle or reflect a single axis. Match the source
    frame's handedness after orienting the face and leave all sockets intact.
    """
    result = target.copy()
    if np.dot(source[:,0],result[:,0])>0:
        result[:,0] *= -1
    if np.linalg.det(result)*np.linalg.det(source)<0:
        result[:,1] *= -1
    return result


def repeat_scale(side, axial, radial):
    # In oriented glTF, Y is up. Reverse both horizontal axes for a proper
    # half-turn. The original UVs, winding and normals retain their parity.
    return np.array([side*axial,radial,side*radial])


def _legacy_reflections(doc,data):
    """Recognize only generated, baked reflections in earlier GTA conversions."""
    if doc.get("asset",{}).get("generator")!="Vehicle Forge":
        return
    from glb_geometry import rows
    nodes = {n["name"]:n for n in doc["nodes"]}
    for node in nodes.values():
        extra = node.get("extras",{})
        if not isinstance(extra,dict) or "wheelInstanceOf" not in extra or "wheelInstanceBasis" in extra:
            continue
        src = nodes.get(extra["wheelInstanceOf"])
        name = _marker(node)
        if (not src or not name or not name.startswith("wheel_")
                or not (_marker(src) or "").startswith("wheel_") or src["name"][-2]==name[-2]
                or node.get("children") or not all("mesh" in item and "sourceJoint" in item.get("extras",{})
                       and not set(item).intersection(("matrix","translation","rotation","scale","skin"))
                       for item in (src,node))):
            continue
        a,b = (np.array(item["extras"]["pivot"],float) for item in (src,node))
        before,after = (doc["meshes"][item["mesh"]]["primitives"] for item in (src,node))
        if not before or len(before)!=len(after):
            continue
        for p,q in zip(before,after):
            if p.get("material")!=q.get("material") or "indices" not in p or "indices" not in q:
                break
            u,v = (np.asarray(rows(doc,data,x["indices"],"SCALAR",(5121,5123,5125))).reshape(-1,3)
                   for x in (p,q))
            if not np.array_equal(u[:,::-1],v):
                break
            left,right = (np.asarray(rows(doc,data,x["attributes"]["POSITION"],"VEC3",(5126,)))
                          for x in (p,q))
            if left.shape!=right.shape or not np.allclose((left-a)*[-1,1,1],right-b,rtol=0,atol=2.e-5):
                break
        else:
            # Compensate the baked X reflection around the exact glTF pivot.
            # Streaming and preview already handle inverse normals and winding.
            yield node, float(b[2])

def donor_of(dst, templates, occupied):
    other = ("r" if dst[0]=="l" else "l") + dst[1]
    if other in templates:
        return other
    side = dst[0] + ("f" if dst[1]=="r" else "r")
    if side in templates:
        return side
    if len(templates)==len(occupied)==1:
        return next(iter(templates))


def _position(doc, data, prim, m):
    from glb_geometry import rows
    a = prim["attributes"]["POSITION"]
    p = np.asarray(rows(doc,data,a,"VEC3",(5126,)))
    if "indices" in prim:
        used = np.unique(rows(doc,data,prim["indices"],"SCALAR",(5121,5123,5125)))
        if used[-1]>=len(p):
            raise ValueError("Invalid wheel index")
        p = p[used]
    return p @ m[:3,:3].T + m[:3,3]


def _marker(node):
    if not isinstance(node.get("extras",{}),dict):
        return None
    key = re.sub(r"__vf_\d+_*$", "", node.get("name","").lower())
    return key if re.fullmatch(r"(wheel|hub)_[lr][fr]",key) else None


def _scene(doc):
    from vehicle_scene import affine
    matrices, paths, markers = {}, {}, {}
    pending = [(i,np.eye(4),None) for i in doc["scenes"][doc.get("scene",0)]["nodes"]]
    while pending:
        i,parent,root = pending.pop()
        node = doc["nodes"][i]
        matrix = matrices[i] = parent @ affine(node)
        key = _marker(node)
        if key:
            if key in markers or "skin" in node:
                return
            extra = node.get("extras",{})
            local = np.asarray(extra.get("pivot",[0,0,0]),float)
            if local.shape!=(3,) or not np.isfinite(local).all():
                return
            if "bindMatrix" in extra and "sourceJoint" in extra:
                bind = np.asarray(extra["bindMatrix"],float)
                if bind.shape!=(3,4) or not np.allclose(local*[1,1,-1],bind[[0,2,1],3],atol=1.e-5):
                    return
            markers[key] = (i,matrix[:3,:3] @ local + matrix[:3,3])
            root = key
        paths[i] = root
        pending.extend((child,matrix,root) for child in node.get("children",[]))
    return matrices, paths, markers


def _infer(doc,data):
    nodes = doc.get("nodes",[])
    if not doc.get("scenes") or not any("mesh" not in n and (_marker(n) or "").startswith("wheel_")
                                         for n in nodes):
        return
    scene = _scene(doc)
    if not scene:
        return
    matrices,paths,markers = scene
    if any("wheel_"+k not in markers for k in CORNERS):
        return
    groups = defaultdict(list)
    extents, planes = [],set()
    for i,m in matrices.items():
        node = nodes[i]
        if "mesh" not in node:
            continue
        mesh = doc["meshes"][node["mesh"]]
        for j,prim in enumerate(mesh["primitives"]):
            v = _position(doc,data,prim,m)
            slot = prim.get("material")
            mats = doc.get("materials",[])
            if slot is not None and slot<len(mats) and mats[slot].get("alphaMode")=="BLEND":
                planes.add(i)
            extents.append((i,v,None))
            groups[paths[i]].append((i,j,v))
    if not extents:
        return
    from wheel_measure import bounds
    lo,hi,_ = bounds(extents,planes)
    if not np.isfinite([lo,hi]).all():
        return
    measured,templates,occupied = {},{},set()
    for k in CORNERS:
        rows = groups["wheel_"+k]
        if not rows:
            continue
        occupied.add(k)
        hit = circular(np.concatenate([v for _,_,v in rows]),lo,hi)
        index,centre = markers["wheel_"+k]
        if (not hit or hit[0]!=k or np.linalg.norm(hit[1]-centre)>.2*hit[2]
                or any("skin" in nodes[i] for i,j,v in rows)):
            continue
        templates[k] = (rows,hit[2])
        if "discDimensions" not in nodes[index].get("extras",{}):
            measured[k] = dict(center=centre,radius=hit[2],width=hit[3])
    if not templates or len(occupied)==4:
        return
    hubs = joint_hubs(measured,markers,nodes,matrices,lo,hi)
    if not hubs:
        return
    rotors,calipers = set(),defaultdict(list)
    for name,pieces in groups.items():
        if name and name.startswith("wheel_"):
            continue
        for i,j,v in pieces:
            joint = assembly_node(nodes[i]["name"],None)
            if not joint and name:
                joint = (name[-2:],"hub")
            if joint:
                k,owner = joint
                local = v - hubs[k]["center"]
                role = classify(owner,local,hubs[k]["radius"])
                if role & {"tyres","rims"}:
                    occupied.add(k)
                elif "brakediscs" in role:
                    rotors.add(k)
                else:
                    radial = np.linalg.norm(local[:,1:],axis=1)
                    calipers[k].append((local[:,0].min(),local[:,0].max(),radial.min(),radial.max()))
            elif len(v)>=12 and v[:,1].min()<=lo[1]+.1*(hi[1]-lo[1]):
                for cluster in wheel_clusters(v,lo,hi):
                    hit = circular(cluster,lo,hi)
                    if hit:
                        occupied.add(hit[0])
    draws = []
    for dst in CORNERS:
        if dst in occupied:
            continue
        src = donor_of(dst,templates,occupied)
        if not src:
            return
        rows,radius = templates[src]
        a,b = hubs[src],hubs[dst]
        radial,width = b["radius"]/a["radius"],b["width"]/a["width"]
        side = 1 if dst[0]==src[0] else -1
        target = markers["wheel_"+dst][0]
        per_mesh = defaultdict(list)
        for i,j,v in rows:
            role = classify("wheel",v-a["center"],radius,calipers=calipers[src])
            rotor = "brakediscs" in role
            if rotor and dst in rotors:
                continue
            per_mesh[i,rotor].append(j)
        for (i,rotor),which in per_mesh.items():
            scale = repeat_scale(side,radial if rotor else width,radial)
            transfer = np.diag([*scale,1.])
            transfer[:3,3] = b["center"]-scale*a["center"]
            # Destination local transform, preserving the parent and socket.
            local = np.linalg.solve(matrices[target],transfer@matrices[i])
            local[3] = (0,0,0,1)
            draws.append((dst,src,target,i,which,local))
    return draws


def materialize(doc,data):
    """Use the ordinary scene graph for every preview, shader and LOD path."""
    from light_assignments import fingerprint
    nodes = doc.get("nodes",[])
    from wheel_topology import source_extra
    if any(source_extra(n.get("name")) for n in nodes):
        # Additional axles and dual tyres require exact native counterparts.
        return data
    try:
        # Restrict splitting to static, unlabelled meshes. Named authored
        # sockets have priority, even when their measurements are incomplete.
        if doc.get("scenes") and nodes and not any(_marker(n) for n in nodes):
            from wheel_split import separate
            scene = _scene(doc)
            if scene:
                result = separate(doc,data,scene[0])
                if result is not None:
                    return result
            return data
        reflected = list(_legacy_reflections(doc,data))
        if reflected:
            old = fingerprint(doc,data)
            for node,z in reflected:
                node.update(scale=[1,1,-1],translation=[0,0,2*z])
            doc._wheel_identity = (fingerprint(doc,data),old)
        draws = _infer(doc,data)
    except (ValueError,TypeError,KeyError,IndexError,np.linalg.LinAlgError):
        # Optional recovery cannot certify a malformed socket. Full model
        # validation still runs on the unmodified source.
        return data
    if not draws or len(nodes)+len(draws)>100000:
        return data
    old = fingerprint(doc,data)
    meshes = doc["meshes"]
    reserved = {n["name"] for n in nodes}
    shared = {}
    recovered = {}
    for dst,src,target,i,which,local in draws:
        key = nodes[i]["mesh"],tuple(which)
        if key not in shared:
            mesh = meshes[key[0]]
            if len(which)==len(mesh["primitives"]):
                shared[key] = key[0]
            else:
                ids = mesh.get("_source_primitives",range(len(mesh["primitives"])))
                shared[key] = len(meshes)
                meshes.append(dict(mesh,primitives=[mesh["primitives"][j] for j in which],
                                   _source_primitives=[ids[j] for j in which]))
        name = f"shared_{dst}_{len(nodes)}"
        while name in reserved:
            name += "_"
        reserved.add(name)
        nodes[target].setdefault("children",[]).append(len(nodes))
        nodes.append(dict(name=name,matrix=local.T.ravel().tolist(),mesh=shared[key],
                          extras=dict(wheelInstanceOf=nodes[i]["name"])))
        recovered[dst] = src
    doc._recovered_wheels = recovered
    doc._wheel_identity = (fingerprint(doc,data),old)
    return data
