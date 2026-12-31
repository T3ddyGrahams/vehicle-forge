"""Recover an unlabelled mirror repeater only from an exact, isolated counterpart.

Some sources put one side into a shared trim mesh instead of the door. The
existing triangles must match the opposite indicator, including winding and
the emission atlas at every corner. Never synthesize faces, UVs or beams.
"""
from collections import Counter

import numpy as np

from automotive import sampler_uv
from glb_geometry import rows
from vehicle_lighting import array


def _faces(faces):
    # A cyclic change of first corner preserves winding. Reflection reverses it.
    return Counter(min((a,b,c),(b,c,a),(c,a,b)) for a,b,c in faces.tolist())


def _match(template, source_faces, points, faces, tolerance):
    """Match complete triangles across UV seams, independently of vertex order."""
    if not len(source_faces) or not len(template) or not np.isfinite(template).all():
        return
    unique, inverse = np.unique(template, axis=0, return_inverse=True)
    lo, hi = template.min(0)-tolerance, template.max(0)+tolerance
    nearby = np.flatnonzero(((points>=lo) & (points<=hi)).all(axis=1))
    if len(nearby)<len(unique) or len(nearby)*len(unique)>500_000:
        return
    same = (np.abs(points[nearby,None]-unique)<=tolerance).all(axis=2)
    if (same.sum(axis=1)>1).any() or not same.any(axis=0).all():
        return
    ids, targets = np.nonzero(same)
    selected = nearby[ids]
    lookup = np.full(len(points),-1,dtype=np.intp)
    lookup[selected] = targets
    triangles = lookup[faces]
    matched = triangles[(triangles>=0).any(axis=1)]
    if len(matched)!=len(source_faces) or (matched<0).any() or len(np.unique(matched))!=len(unique):
        return
    expected = _faces(inverse.reshape(-1)[source_faces[:,::-1]])
    if max(expected.values())==1 and expected==_faces(matched):
        return selected.tolist()


def _plain_uv(material):
    # The target keeps its own UV transform in the writer. Only reuse the
    # source mask when both inputs are untransformed primary coordinates.
    pbr = material.get("pbrMetallicRoughness",{})
    maps = (pbr.get("baseColorTexture"),pbr.get("metallicRoughnessTexture"),
            material.get("emissiveTexture"),material.get("normalTexture"),
            material.get("_gtaSurface",{}).get("map"))
    return all(sampler_uv(ref)==sampler_uv({}) for ref in maps if ref)


def recover(doc, data, cfg, materials, lamps, regions, manual, bounds):
    """Return one additional surface candidate, never a projected lamp."""
    from articulation import _source_nodes, options
    from complex_drawable import scene_nodes
    from light_assignments import triangles
    from signal_lamps import source_channel
    from vehicle_scene import IDENTITY
    from source_lamps import extras, gta5_lighting
    if not gta5_lighting(doc) or len(bounds)!=2 or cfg.get("retain_donor_windows"):
        return
    sides = [(key,lamp) for key,lamp in lamps.items() if lamp["role"]=="side"]
    if len(sides)!=1:
        return
    key,lamp = sides[0]
    side = lamp.get("side")
    if side not in ("left","right") or lamp.get("confidence")!="high" or lamp.get("manual"):
        return
    controls = options(cfg)
    if controls.get("mode","auto")!="auto" or controls.get("parts") or controls.get("colliders"):
        return
    other = "right" if side=="left" else "left"
    source = tuple(map(int,key.split(":")[:2]))
    edited = {pair for pair,_,_,_ in manual.values()}
    overrides = cfg.get("material_overrides") or {}
    owners,excluded,_,_ = _source_nodes(doc,cfg,IDENTITY,controls)
    instances,_ = scene_nodes(doc,dict(cfg,wheels=cfg.get("wheels",{})))
    matrices = {i:np.asarray(m) for i,m,corner in instances if not corner and i not in excluded}
    roles = {i:pair[0][0] for i,pair in owners.items()}
    if source[0] not in matrices or roles.get(source[0])!="door_"+side:
        return

    def mesh(i):
        return doc["meshes"][doc["nodes"][i]["mesh"]]

    def original(i,j):
        obj = mesh(i)
        return i,obj.get("_source_primitives",range(len(obj["primitives"])))[j]

    def xyz(i,p):
        m = matrices[i]
        return array(doc,data,p["attributes"]["POSITION"])@m[:3,:3].T+m[:3,3]

    def faces(i,p):
        ix = triangles(doc,data,p)
        return ix[:,::-1] if np.linalg.det(matrices[i][:3,:3])<0 else ix

    def uv(p):
        return np.asarray(rows(doc,data,p["attributes"]["TEXCOORD_0"],"VEC2",(5126,)))

    def allowed(pair,p):
        idx = p.get("material")
        return (idx is not None and pair not in edited and materials[idx]["name"] not in overrides
                and not materials[idx].get("authoredEmission") and p.get("mode",4)==4)

    node, index = source
    prim = mesh(node)["primitives"][index]
    if (not allowed(source,prim) or source_channel(prim, True, lamp)!=(5 if side=="left" else 6)
            or materials[prim["material"]]["role"]!="light" or "TEXCOORD_0" not in prim["attributes"]):
        return
    material = doc["materials"][prim["material"]]
    if not material.get("emissiveTexture") or not _plain_uv(material):
        return
    pts, ix = xyz(node,prim),faces(node,prim)
    if not (6<=len(pts)<=256 and 4<=len(ix)<=512 and sorted(regions[key])==list(range(len(pts)))
            and np.unique(ix).size==len(pts)):
        return
    span = float(bounds[1][0]-bounds[0][0])
    eps = span*1e-6
    if eps<=0 or np.ptp(pts,axis=0).max()>.15*span:
        return

    def reflect(points):
        copy = points.copy()
        copy[:,0] = bounds[0][0]+bounds[1][0]-points[:,0]
        return copy

    opposite = reflect(pts)
    template = np.column_stack((opposite,uv(prim)))
    tolerance = np.array([eps,eps,eps,1e-6,1e-6])
    lenses, matches = {side:[],other:[]}, []
    for i in matrices:
        role = roles.get(i)
        if role not in (None,"door_left","door_right"):
            continue
        for j,p in enumerate(mesh(i)["primitives"]):
            if p.get("material") is None or p.get("mode",4)!=4:
                continue
            idx = p["material"]
            row = materials[idx]
            if role and row["role"]=="glass":
                if doc["accessors"][p["attributes"]["POSITION"]]["count"]>512:
                    continue
                panel = role[5:]
                glass = xyz(i,p)
                expected = pts if panel==side else opposite
                dist = np.linalg.norm(expected[:,None]-glass,axis=2)
                if (len(glass) and dist.min(1).max()<=eps and
                        dist.min(0).max()<=.02*np.ptp(expected,axis=0).max()):
                    lenses[panel].append(((i,j),p,glass))
            elif (role!="door_"+side and row["role"] in ("matte","gloss")
                  and "TEXCOORD_0" in p["attributes"]):
                v = xyz(i,p)
                if not ((v>=opposite.min(0)-eps)&(v<=opposite.max(0)+eps)).all(axis=1).any():
                    continue
                ids = _match(template,ix,np.column_stack((v,uv(p))),faces(i,p),tolerance)
                if ids:
                    matches.append(((i,j),p,ids))
    if len(matches)!=1 or any(len(group)!=1 for group in lenses.values()):
        return
    near,a,va = lenses[side][0]
    far,b,vb = lenses[other][0]
    pair,p,ids = matches[0]
    if (not all(allowed(*item) for item in ((near,a),(far,b),(pair,p)))
            or a["material"]!=b["material"] or len(va)!=len(vb)
            or doc["materials"][p["material"]].get("alphaMode","OPAQUE")!="OPAQUE"
            or "gta5LightChannel" in extras(p) or not _plain_uv(doc["materials"][p["material"]])
            or "COLOR_0" in p["attributes"] or not _match(reflect(va),faces(near[0],a),vb,faces(far[0],b),eps)):
        return
    name = "%s:%s:" % pair
    if any(k.startswith(name) for k in lamps):
        return
    proof = dict(source=key, emitter=original(*source), near=original(*near), far=original(*far))
    twin = dict(label="Mirrored indicator",side=other,role="side",confidence="high",
                position=reflect(np.array([lamp["position"]]))[0].tolist(),yaw=lamp["yaw"],
                material=prim["material"],pairedIndicator=proof)
    if lamp.get("opticalMask"):
        # The reflected twin already proved identical UVs and vertex topology.
        # Its original trim material is not a second emission source.
        twin["opticalMask"] = lamp["opticalMask"]
    return name+str(min(ids)),twin,ids


def panel(lamp, source, owners):
    """Both verified lenses must still resolve to their own front doors."""
    proof = lamp["pairedIndicator"]
    target = "door_"+lamp["side"]
    near = "door_left" if target=="door_right" else "door_right"
    if (owners.get(proof["near"])==owners.get(proof["emitter"])==near
            and owners.get(proof["far"])==target and owners.get(source,target)==target):
        return target
