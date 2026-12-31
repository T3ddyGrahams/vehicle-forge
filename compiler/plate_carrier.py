"""Keep a verified source plate and its brake strip clear of a second native frame.

The shared holder is independent of plateType, the plate shader, and the two
physical plate lights. Only the private replacement's selections may change.
"""
from dataclasses import dataclass
from functools import lru_cache
import struct

from body_attachments import keys
from late_vehicle_package import directory, hash32, system, u
from light_circuits import _array, _common, _records
import title_data


REVISION = 1
_BASE = hash32("plate_base")
_MOUNTS = frozenset((hash32("plate_r"), hash32("plate_f"), 0x8e174ab3, 0xa0976fcb))
# Only the two visual resources of the verified 1.0.2.1 single-group preset.
_FRAME, _FIXINGS = 0x163a62d28b5167cf, 0x07398f8a62661141
_PRESET, _GROUP, _WEIGHTS = 0xfc1c7000, 0x3aace08d, 0x6442e507


def requested(row):
    if "sourcePlateRevision" not in row:
        return False
    value = row["sourcePlateRevision"]
    rig, lights = row.get("nativeArticulation"), row.get("nativeLampLayout")
    if (type(value) is not int or value != REVISION or row.get("retainDonorWindows")
            or not isinstance(rig,dict) or type(rig.get("version")) is not int or rig["version"]!=1
            or not isinstance(lights,dict) or type(lights.get("revision")) is not int or lights["revision"]!=1
            or not isinstance(lights.get("joints"),dict)):
        raise ValueError("Invalid source plate ownership")
    return True


def _selection(buf, table, row):
    choices = _array(buf, table, row, 8, _WEIGHTS, 8)
    matrix = tuple(b"".join(_array(buf, table, part, 0, 0x11, 1))
                   for part in _array(buf, table, row, 24, 0xb4e27fcc, 16))
    return choices, matrix


@dataclass(frozen=True)
class Carrier:
    visible: frozenset
    empty: int
    preset: bytes
    template: bytes
    weights: bytes
    shared_keys: frozenset

    def replace(self, values):
        return [self.empty if k in self.visible else k for k in values]

    def private(self, family, unique, add, addrow):
        # The inherited preset has no other fields containing references.
        # Its group uses a title-local template with identical index vectors.
        old = u("I", self.preset, 8)
        new = unique(old)
        if old in family or new in self.shared_keys:
            raise ValueError("Private carrier preset collision")
        group, preset = bytearray(self.template), bytearray(self.preset)
        struct.pack_into("<Q", group, 16, add(79, self.weights))
        struct.pack_into("<I", preset, 8, new)
        struct.pack_into("<Q", preset, 56, add(104, group))
        addrow(57, preset)
        family[old] = new
        return new

    def verify(self, body, table, parent, private=None):
        names = {k:r for k,r in _records(body, table, _PRESET, 240)}
        inherited = u("I", self.preset, 8)
        direct = [k for r in names.values() if u("I",r,12)==parent for k in keys(body,table,r,32)]
        linked = {k for k in direct if k in names
                  for g in _array(body,table,names[k],48,_GROUP,64) if u("I",g,0)==_BASE}
        if len(linked)!=1 or (private is not None and private not in linked):
            raise ValueError("Missing or ambiguous private carrier link")
        rows = _array(body,table,names[linked.pop()],48,_GROUP,64)
        if (inherited in direct or len(rows)!=1 or u("I",rows[0],0)!=_BASE
                or b"".join(_array(body,table,rows[0],8,_WEIGHTS,8))!=self.weights
                or rows[0][24:]!=self.template[24:]):
            raise ValueError("Unresolved private carrier choice")
        for kind, size, field, owner in ((0x78814510,208,40,8),(0x51019114,144,32,16)):
            row, = [r for _,r in _records(body,table,kind,size) if u("I",r,owner)==parent]
            if not self.visible.isdisjoint(keys(body,table,row,field)):
                raise ValueError("Visible extra plate frame in private assembly")


def _isolated(stock, t, common, ct, children):
    """Follow direct, parent and nested preset links. Never split a mixed shared trim."""
    local = dict(_records(stock,t,_PRESET,240))
    shared = dict(_records(common,ct,_PRESET,240))
    roots = {u("I",r,8) for r in children}
    seen, queued, indirect, found = set(), list(roots), set(), []
    while queued:
        key = queued.pop()
        if not key or key in seen:
            continue
        seen.add(key)
        if (key in local)==(key in shared):
            return None
        b,table,r = (stock,t,local[key]) if key in local else (common,ct,shared[key])
        direct = keys(b,table,r,32)
        queued.extend(direct)
        if key not in roots:
            indirect.update(direct)
        more = [u("I",r,124)]
        groups = _array(b,table,r,48,_GROUP,64)
        for group in groups:
            for alt in _array(b,table,group,40,0x5c,16):
                more.extend(keys(b,table,alt,0))
            if u("I",group,0)==_BASE:
                if key not in shared or len(groups)!=1 or found:
                    return None
                found.append((key,r,group))
        queued.extend(more)
        indirect.update(more)
    if not found or found[0][0] in indirect:
        return None
    key,record,group = found[0]
    # Check every byte except the key and the group vector before cloning
    # a shared record into another catalogue. No foreign pointer can survive.
    if (record[:8]+record[12:48]+record[64:] != bytes(60)+b"\x01"+bytes(153)+b"\xff\xff"+bytes(4)
            or group[4:8]!=bytes(4) or group[40:]!=bytes(24)):
        return None
    return record, group, frozenset(shared)


def _plan(stock, common, donor):
    from startup_family import native_family
    t,ct = directory(stock),directory(common)
    def rows(pool, stride):
        _,size,p = t[pool-1]
        start = system(p)
        return [stock[i:i+stride] for i in range(start,start+size,stride)]
    root,children,appearances = native_family(stock,t,rows,donor)
    candidate = _isolated(stock,t,common,ct,children)
    if candidate is None:
        return None
    record, group, shared_keys = candidate
    choices, matrix = _selection(common,ct,group)
    if len(choices)!=2 or not matrix or any(not v or max(v)>=len(choices) for v in matrix):
        return None
    # Use a complete native group instead of moving a shared vector address.
    templates = [g for _,g in _records(stock,t,_GROUP,64)
                 if g[:8]==group[:8] and g[24:32]==group[24:32] and g[40:]==group[40:]
                 and _selection(stock,t,g)==(choices,matrix)]
    if len(templates)!=1:
        return None
    empty = [(k,r) for k,r in _records(stock,t,0x0caef606,72) if u("I",r,12)==_BASE]
    if len(empty)!=1:
        return None
    none, part = empty[0]
    if keys(stock,t,part,32) or keys(stock,t,part,48)!=(0xd55fbf2e,):
        return None
    # This title part references only the rear anchor and one companion
    # identifier. Neither plate lamp nor its glass is part of the selection.
    link = dict(_records(stock,t,0x165ed3cd,40)).get(0xd55fbf2e)
    if link is None or keys(stock,t,link,16)!=(0x7f18bffd,hash32("plate_r")):
        return None
    visual = dict(_records(common,ct,0x77f2b89e,48))
    parts = {k:keys(common,ct,r,32) for k,r in _records(common,ct,0x0caef606,72)
             if u("I",r,12)==_BASE}
    affected = set(keys(stock,t,root,40))
    for app in appearances:
        affected.update(keys(stock,t,app,32))
    affected.intersection_update(parts)
    picked = {u("I",v,0) for v in choices}
    shapes = {}
    for key in affected | picked:
        refs = [visual[k] for k in parts[key]]
        if (not refs or any(v[43]!=20 or not u("Q",v,32) for v in refs)
                or {u("I",v,12) for v in refs}!=_MOUNTS):
            return None
        shapes[key] = {u("Q",v,32) for v in refs}
        if key not in picked and not any(u("I",v,12)==hash32("plate_r") and u("Q",v,32)==_FRAME for v in refs):
            return None
    if (len(picked)!=2 or any(len(shapes[k])!=1 for k in picked)
            or set.union(*(shapes[k] for k in picked))!={_FRAME,_FIXINGS}):
        return None
    # Retain both weights and their positional indexes. Only the selected
    # part changes, even when both positions occur in a single matrix row.
    weights = b"".join(struct.pack("<I",none)+v[4:] for v in choices)
    return Carrier(frozenset(affected|picked),none,record,templates[0],weights,shared_keys)


@lru_cache(maxsize=32)
def _load(archive, stamp, donor):
    result = _plan(title_data.read_catalogue(archive), _common(archive), donor)
    if title_data.stamp(archive)[1]!=stamp:
        raise ValueError("Changed carrier catalogue")
    return result


def selection(archive, donor):
    if not archive:
        return None
    try:
        return _load(*title_data.stamp(archive), donor)
    except (OSError, KeyError, ValueError, struct.error):
        return None


def verify_package(body, model, donor):
    """Recheck the declared private selection on the relocated package bytes."""
    from component_catalog import identity
    plan = selection(title_data.current_archive(),donor)
    if plan is None:
        raise ValueError("Unverified native plate carrier")
    table = directory(body)
    parent, = [k for k,r in _records(body,table,0x78814510,208) if u("Q",r,24)==identity(model)]
    plan.verify(body,table,parent)


def rear_mount(layout, brakes=()):
    """The plate must be a single leaf. Both it and the brake must be stationary."""
    mounts = [i for i,(name,_,_) in enumerate(layout) if hash32(name) in _MOUNTS]
    if len(mounts)!=1 or layout[mounts[0]][0]!="plate_r" or any(p==mounts[0] for _,p,_ in layout):
        return None
    for name in set(brakes)|{"plate_r"}:
        parents = [p for n,p,_ in layout if n==name]
        if len(parents)!=1 or parents[0] is None or not 0<=parents[0]<len(layout):
            return None
        parent = parents[0]
        while layout[parent][0]!="chassis":
            n,p,_ = layout[parent]
            if n not in ("bodyshell","bumper_r") or p is None or not 0<=p<parent:
                return None
            parent = p
    return mounts[0]


def rear_frame(fragment, bones, switches=None):
    """Measure the final transform, after fitting and attachment adjustments."""
    from physics_pose import frames
    brakes = {d.get("joint") for d in (switches or {}).values()
              if d.get("role")=="brake" and d.get("mode")=="switch"}
    if switches is not None and not brakes:
        return None
    mount = rear_mount([(b["name"],b["parent"],None) for b in bones],brakes)
    if mount is not None:
        return frames(fragment,bones)[mount].copy()
    return None


def _behind(points, triangles, active, frame, winding):
    # Inner band only. On the verified frame resource the crossbar spans
    # approx. -90 to -66 mm in the mount's local vertical axis. Require an
    # entire non-degenerate switched triangle behind its central solid area.
    import numpy as np
    x,y,z = ((points-frame[3,:3]) @ frame[:3,:3].T).T
    inside = active & (abs(x)<.12) & (y<0) & (y>-.12) & (z>=-.080) & (z<=-.070)
    ids = triangles[inside[triangles].all(axis=1)]
    if not len(ids):
        return False
    a,b,c = np.stack((x,z),axis=1)[ids].transpose(1,0,2)
    # The viewer faces the mount along -Y. Ignore interior or degenerate faces.
    area = (b-a)[:,0]*(c-a)[:,1]-(b-a)[:,1]*(c-a)[:,0]
    return bool(np.any(area*winding < -1.e-10))


def _mapped(doc, binary, prim, image):
    """A texture flag or a constant UV alone cannot establish a printed source face."""
    from glb_geometry import entry, rows
    import numpy as np
    if not isinstance(image,dict) or image.get("texCoord",0)!=0 or "TEXCOORD_0" not in prim["attributes"]:
        return False
    try:
        texture = entry(doc["textures"],image["index"])
        source = entry(doc["images"],texture["source"])
        uv = np.asarray(rows(doc,binary,prim["attributes"]["TEXCOORD_0"],"VEC2",(5126,)))
    except (KeyError,ValueError):
        return False
    return (("bufferView" in source or bool(source.get("uri"))) and np.isfinite(uv).all()
            and np.linalg.matrix_rank(uv-uv[0])==2)


def _plate_faces(doc, binary, surfaces, frame):
    from plate_lamps import _patches, _plate
    import numpy as np
    matches, backs = [], []
    x,_,z = frame[3,:3]
    for key,(material,prim,matrix) in surfaces.items():
        extra = material.get("extras")
        typed = isinstance(extra,dict) and extra.get("sourceShader")=="vehicle_licenseplate"
        image = material.get("pbrMetallicRoughness",{}).get("baseColorTexture")
        raw = (None,key,"chassis",prim,matrix,False,set())
        for p in _patches(doc,binary,raw):
            if not image and not typed and p.normal[1]>.75:
                backs.append(p)
            if (_plate(p) and (typed or _mapped(doc,binary,prim,image))
                    and p.low[0]<x<p.high[0] and p.low[2]<z<p.high[2]
                    and p.normal@frame[1,:3]>.95 and 0<(frame[3,:3]-p.centre)@p.normal<=p.height):
                matches.append((p,typed))
    if len(matches)!=1:
        return None
    face, typed = matches[0]
    # A generic painted rectangle is insufficient without an independently
    # authored, matching, reverse-facing back on the same source node.
    back = [p for p in backs if p.key[0]==face.key[0] and p.key[1]!=face.key[1]
            and p.normal@face.normal<-.95 and .9<=p.area/face.area<=1.1
            and np.max(np.abs(p.low-face.low))<=.05*face.height
            and np.max(np.abs(p.high-face.high))<=.05*face.height]
    if len(back)>1 or (not typed and not back):
        return None
    return face, [face.key[:2]]+[p.key[:2] for p in back]


def evidence(doc, binary, config, plan, placement, frames, tiers):
    """Require a surviving plate and an actual obstruction in all compiled tiers."""
    import numpy as np
    from articulation import _fit_points
    from complex_drawable import scene_nodes
    from light_assignments import triangles
    from vehicle_lighting import array
    if (plan.rig is None or len(frames)!=3 or any(f is None for f in frames)
            or config.get("import_mode")=="manual" or config.get("retain_donor_windows")
            or plan.detected.get("manual") or (config.get("lighting") or {}).get("changes")
            or any(config.get(k) for k in ("light_positions","inactive_lamp_edits","headlamp_aim"))):
        return None
    frame = frames[0]
    if (frame[1,1]>-.75 or frame[2,2]<.75 or not np.allclose(frame[:3,:3]@frame[:3,:3].T,np.eye(3),atol=2e-5)
            or np.linalg.det(frame[:3,:3])<=0 or any(not np.allclose(f,frame,atol=2e-5) for f in frames[1:])):
        return None
    # Another primitive may share both the material variant and the joint.
    # Switch keys refer to the filtered mesh, output rows to original indices.
    roles = {}
    for name,d in plan.switches.items():
        if d.get("mode")=="switch" and d.get("joint"):
            i,j,_ = map(int,name.split(":"))
            roles.setdefault((i,j,d["slot"],d["joint"]),set()).add(d["role"])
    brake = {k for k,v in roles.items() if v=={"brake"}}
    if not brake or set(tiers)!={"High","Medium","Base"}:
        return None
    levels = [rows for tier in tiers.values() for rows in tier["levels"].values()]
    if (not all(t["levels"] for t in tiers.values())
            or any(row.get("joint")=="plate_r" for rows in levels for row in rows)):
        return None
    # Original indices, including for a source with hidden primitives.
    retained = set.intersection(*({(r["node"],r["primitive"],r["joint"]) for r in rows
                                  if "node" in r and r["triangles"]} for rows in levels))
    candidates, lamps = {}, []
    x,_,z = frame[3,:3]
    for node, transform, corner in scene_nodes(doc,config)[0]:
        if corner or node in plan.rig.hidden:
            continue
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        for j,prim in enumerate(mesh["primitives"]):
            if "material" not in prim or prim.get("mode",4)!=4:
                continue
            key = node, mesh["_source_primitives"][j] if "_source_primitives" in mesh else j
            material = doc["materials"][prim["material"]]
            if (material.get("name") in (config.get("material_overrides") or {})
                    or str(prim["material"]) in (config.get("material_edits") or {})
                    or any(v["name"]==material.get("name") for v in config.get("material_copies",()))):
                continue
            slots = plan.slots.get(key,{})
            joints = plan.surfaces.get(key,{})
            if slots and joints:
                active = [i for i,slot in slots.items() if (node,j,slot,joints.get(i)) in brake]
            else:
                active = []
            if not active and ((*key,"chassis") not in retained or material.get("alphaMode","OPAQUE")!="OPAQUE"):
                continue
            matrix = placement @ np.asarray(transform)
            pts = _fit_points(matrix,array(doc,binary,prim["attributes"]["POSITION"]))
            if not len(pts) or not np.isfinite(pts).all():
                continue
            if active:
                mask = np.zeros(len(pts),bool)
                mask[active] = True
                targets = {(slots[i],joints[i]) for i in active}
                if len(targets)!=1:
                    continue
                slot,joint = targets.pop()
                indices = triangles(doc,binary,prim)
                indices = indices[mask[indices].all(axis=1)]
                # Require the entire switched section, even in the coarsest tier.
                if len(indices) and all(sum(r["triangles"] for r in rows
                        if (r.get("node"),r.get("primitive"))==key and r.get("decision")==slot
                        and r.get("joint")==joint)==len(indices) for rows in levels):
                    lamps.append((key,pts,indices,np.sign(np.linalg.det(matrix[:3,:3]))))
            elif (not slots and key not in plan.rig.panes and key not in plan.rig.fixed_glass
                  and key not in plan.rig.static_vertices):
                low, high = pts.min(0), pts.max(0)
                w,d,h = high-low
                if low[0]<x<high[0] and low[2]<z<high[2] and .1<=w<=.95 and .04<=h<=.4 and d<=h:
                    candidates[key] = material,prim,matrix
    selected = _plate_faces(doc,binary,candidates,frame)
    if not selected:
        return None
    plate, faces = selected
    affected = []
    for key,pts,indices,winding in lamps:
        below = ((pts[:,2]<plate.low[2]) & (pts[:,0]>plate.low[0]) & (pts[:,0]<plate.high[0])
                 & (abs(pts[:,1]-plate.centre[1])<plate.height))
        if _behind(pts,indices,below,frame,winding):
            affected.append(key)
    if len(affected)==1:
        return dict(faces=faces,brake=affected[0],anchor=frame[3,:3].tolist())
    return None
