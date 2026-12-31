"""Fit verified fixed side and rear contacts to independent imported glass.

Never invent a physical child. A missing Base map may be reconstructed only
when the physical child and its carrier agree across all tiers.
The original glass partition remains the fallback for an unsafe pair.
"""
from collections import Counter
from typing import NamedTuple
from dataclasses import replace
import struct
import numpy as np

import articulation as art
import cabin_panes as cp
import complex_drawable as cd
import glass_fracture as gf
import glass_contact as gc
import physics_pose as phys
import vehicle_glass as vg
from glass_attributes import samples, high_directions
from panels import read_groups, word
from reference_fragment import VIRTUAL


class Socket(NamedTuple):
    child: int
    name: str
    carrier: str
    anchor: str | None
    sign: int
    ahead: bool
    absent: bool
    medium_record: bytes
    medium_sample: object


class Sheet(NamedTuple):
    island: object
    carrier: str
    anchor: str
    points: np.ndarray
    ahead: bool


class Connection(NamedTuple):
    socket: Socket
    pieces: tuple


def table_references(f):
    """Report aligned system references to HWGV and every original CWGV."""
    if not word(f.v,vg.GLASS_FIELD,"Q"):
        return ()
    start=VIRTUAL+f.ptr(vg.GLASS_FIELD)
    size=word(f.v,start-VIRTUAL+8,"I")
    addresses=np.frombuffer(f.v,"<u8",len(f.v)//8)
    return tuple(map(int,np.flatnonzero((addresses>=start)&(addresses<start+size))*8))


def _evidence(f,ref):
    bones=ref["drawable"]["skeleton"]
    names={b["name"]:b["index"] for b in bones}
    groups=read_groups(f,bones)
    raw=vg.read_windows(f.v)
    links={g["children"][0]:name for name,g in groups.items()
           if name.startswith("window_") and len(g["children"])==1
           and g["children"][0] in raw and vg.breakable_record(raw[g["children"][0]])}
    stock=samples(f,0,raw,links,names)
    _,_,frames,shapes,_=phys._physical_parts(f,bones)
    return bones,names,groups,raw,stock,frames,shapes


def _direction(fixed,moving,sign):
    # The smaller insert must lie beside the opening, on its own side.
    a,b=cp._bounds(fixed*(sign,1,1))
    low,high=cp._bounds(moving*(sign,1,1))
    ahead=(a[1]+b[1])>(low[1]+high[1])
    gap=a[1]-high[1] if ahead else low[1]-b[1]
    if (min(a[0],low[0])<=0 or max(a[0],low[0])>min(b[0],high[0])+.02
            or min(b[2],high[2])-max(a[2],low[2])<.47*min(b[2]-a[2],high[2]-low[2])
            or not -.4*(b[1]-a[1])<gap<.16 or b[1]-a[1]>.8*(high[1]-low[1])):
        return None
    return bool(ahead)


def discover(tiers,damage):
    """Match the same primitive contact across all three unmodified resources."""
    if [t for t,_,_ in tiers] != ["", "_mid", "_hi"]:
        raise ValueError("Expected the complete Base/Medium/High tuple")
    evidence=[_evidence(f,r) for _,f,r in tiers]
    bones,names,groups,records,*_=evidence[0]
    links={name:child for child,name in damage.windows}
    absent={name:child for child,name in damage.fixed_without_base.items()}
    targets={**links,**absent}
    if not records or any(table_references(f)!=(vg.GLASS_FIELD,) for _,f,_ in tiers):
        return []
    out=[]
    for name,child in sorted(targets.items()):
        if not name.startswith("window_") or name not in groups:
            continue
        carrier=groups[name]["parent"]
        if carrier=="chassis" and name in ("window_lr","window_rr"):
            # A two-door coupe can use a stationary rear side window on
            # the body instead of a rear-door slider. This is a separate
            # opening behind the front door, never an insert ahead of it.
            side=name[-2]
            anchor="window_"+side+"f"
            door=art.DOORS["door_left" if side=="l" else "door_right"]
        elif carrier in art.DOORS.values():
            door=carrier
            side="l" if door.startswith("door_dside") else "r"
            anchor="window_"+side+door[-1]
        else:
            continue
        if name==anchor or anchor not in links or carrier not in names or name not in names:
            continue
        sign=-1 if side=="l" else 1
        leaf=names[name]
        if (damage.regions.get(leaf) is None or damage.regions[leaf]!=damage.regions.get(names[carrier])
                or leaf in damage.grid.blocks[:,6]
                or (child in records)==(name in absent)):
            continue
        confirmations=[]
        for (suffix,f,_),(sk,ids,g,raw,stock,frames,shapes) in zip(tiers,evidence):
            if (not raw or not {carrier,door,name,anchor,anchor+"_mover"}.issubset(ids)
                    or ids[name]!=leaf or g.get(name)!=groups[name]
                    or g[name]["children"]!=[child] or g.get(anchor,{}).get("children")!=[links[anchor]]
                    or g[anchor]["parent"]!=door or sk[leaf]["parent"]!=ids[carrier]
                    or sk[ids[anchor]]["parent"]!=ids[anchor+"_mover"]
                    or sk[ids[anchor+"_mover"]]["parent"]!=ids[door]
                    or any(b["parent"]==leaf for b in sk) or any(t["parent"]==name for t in g.values())
                    or ids[anchor] not in stock):
                break
            if child >= len(shapes):
                break
            shape=shapes[child]
            from glass_roof import outer_indices
            # _physical_parts already validates the child +48 shape link.
            if f.v[shape+16]!=4 or word(f.v,shape+208,"I")<4 or outer_indices(f,shape) is None:
                break
            hull=phys._mesh(f,shape,frames[child],word(f.v,shape+208,"I"),176)
            if confirmations:
                initial=confirmations[0][0]
                if initial.shape!=hull.shape or not np.allclose(initial,hull,atol=.001,rtol=0.):
                    break
            if suffix=="" and name in absent:
                if child in raw or leaf in stock:
                    break
                confirmations.append((hull,None))
                continue
            if (leaf not in stock or child not in raw or not vg.breakable_record(raw[child])
                    or struct.unpack_from("<HH",raw[child],96)!=(0,2)):
                break
            gf.unpack(raw[child])
            ahead=_direction(stock[leaf].positions,stock[ids[anchor]].positions,sign)
            if ahead is None or (ahead and carrier=="chassis"):
                break
            confirmations.append((hull,ahead))
        if (len(confirmations)!=3 or len({v for _,v in confirmations if v is not None})!=1):
            continue
        near=evidence[2][4][leaf]
        medium=evidence[1][4][leaf]
        outward=high_directions({leaf:near}).get(leaf)
        if outward is None or sign*outward[0]<.6:
            continue
        n=gc.axes(evidence[2][3][child])
        m=gc.axes(evidence[1][3][child])
        if np.min(np.diag(n.T@m))<.92:
            continue
        out.append(Socket(child,name,carrier,anchor,sign,confirmations[-1][1],name in absent,
                          evidence[1][3][child],medium))
    return out


def _sheets(doc,data,cfg,ref,rows,rig):
    """Only proven fixed door inserts and the unclaimed cabin side evidence."""
    visible=art._bounds(np.vstack(list(rig.targets.values())))
    center=visible.mean(0)
    center[2]=visible[0,2]
    span=visible[1]-visible[0]
    if (span < .01).any() or not np.isfinite(span).all():
        return
    instances=cd.scene_instances(doc,cfg,ref,with_nodes=True)
    explicit=art.assignments(doc,cfg,instances)
    objects={i:m for i,m,corner in instances if not corner}
    glass={}
    eligible={}
    for key in sorted(set(rig.fixed_glass)|set(rig.cabin)):
        i,j=key
        if (key in explicit or key in rig.selected or key in rig.static_vertices or key in rig.pane_lenses
                or key in rig.pane_traces or i in rig.hidden or i not in objects):
            continue
        mesh=doc["meshes"][doc['nodes'][i]['mesh']]
        which=list(mesh.get('_source_primitives',range(len(mesh['primitives'])))).index(j)
        prim=mesh["primitives"][which]
        if not cp._material(doc,prim,rows) or rows[prim["material"]]["shader"]!=f"{vg.GLASS_SHADER:08x}":
            continue
        raw=art.rows(doc,data,prim['attributes']['POSITION'],'VEC3',(5126,))
        glass[key]=art._fit_points(objects[i],raw)
    candidates=[]
    for p in cp._items({},glass,center,span,{},doc,data,{},rows):
        if not p.side:
            continue
        key=p.key
        state={(rig.fixed_glass.get(key,{}).get(v),rig.cabin.get(key,{}).get(v)) for v in p.ids}
        if len(state)!=1:
            continue
        owner,extra=state.pop()
        if owner in art.DOORS.values() and rig.panes.get(key,'').startswith('window_'):
            carrier,anchor=owner,rig.panes[key]
        elif not owner and not rig.panes.get(key) and extra=='side_'+('left' if p.side<0 else 'right'):
            carrier,anchor='chassis','window_'+('l' if p.side<0 else 'r')+'f'
            if any(k in rig.joints for k in ("door_left_rear","door_right_rear")):
                continue
        else:
            continue
        if anchor not in rig.contact_panes or anchor in rig.static_panes:
            continue
        xyz=glass[key][p.ids]
        main=rig.contact_panes[anchor]
        box=cp._bounds((main-center)/span*(p.side,1,1))
        ahead=_direction(xyz,main,p.side)
        if ahead is None or not cp._neighbour(p.box,box,ahead):
            continue
        eligible[key,int(p.ids[0])]=Sheet(p,carrier,anchor,xyz,ahead)
        candidates.append(p)
    for box,peers in cp._pairs(candidates):
        yield [eligible[p.key,int(p.ids[0])] for p in peers]


def _automatic(cfg, rig):
    controls=art.options(cfg)
    if (rig is None or not rig.targets or cfg.get("retain_donor_windows")
            or controls.get("mode","auto")!="auto" or controls.get("collision","fit")!="fit"
            or any(controls.get(field) for field in ("parts","colliders","pivots"))):
        return False
    return bool(rig.contact_panes)


def _eligible(cfg, rig):
    return _automatic(cfg,rig) and bool(rig.fixed_glass or rig.cabin)


def _propose(sockets, rig, pairs):
    occupied=set(rig.details)|set(rig.panes.values())|set(rig.static_panes)|set(rig.positions)
    occupied.update(t for m in rig.fixed_glass.values() for t in m.values())
    choices=[]
    def compatible(t,piece):
        return (t.name not in occupied and t.sign==piece.island.side and t.carrier==piece.carrier
                and t.anchor==piece.anchor and t.ahead==piece.ahead)
    for pair in pairs:
        matches=[]
        for sign in (-1,1):
            found=[p for p in pair if p.island.side==sign]
            valid=[t for t in sockets if found and all(compatible(t,piece) for piece in found)]
            if len(valid)==1:
                matches.append(Connection(valid[0],tuple(found)))
        if len(matches)==2:
            left,right=(t.socket for t in matches)
            if ((left.carrier=="chassis")==(right.carrier=="chassis")
                    and left.ahead==right.ahead and left.anchor[-1]==right.anchor[-1]):
                choices.append(matches)
    used=Counter(t.socket.child for pair in choices for t in pair)
    return [pair for pair in choices if all(used[c.socket.child] == 1 for c in pair)]


def augment(rig,connections):
    """Never move a regulator or change an existing skeleton or damage region."""
    updated = replace(rig, fixed_glass={k:v.copy() for k,v in rig.fixed_glass.items()},
                      contact_panes=rig.contact_panes.copy(), targets=rig.targets.copy(),
                      details={k:v.copy() for k,v in rig.details.items()})
    for con in connections:
        slot=con.socket
        for part in con.pieces:
            owners=updated.fixed_glass.setdefault(part.island.key,{})
            expected=part.carrier if part.carrier!="chassis" else None
            if any(owners.get(v)!=expected for v in part.island.ids):
                raise ValueError("Fixed vertex no longer belongs to the validated source carrier")
            owners.update(dict.fromkeys(part.island.ids.tolist(),slot.name))
        detail = updated.details.get(slot.anchor)
        if detail is not None and "fixedGlassJoints" in detail:
            detail["fixedGlassJoints"] = sorted({joint for key, role in updated.panes.items()
                                                   if role == slot.anchor
                                                   for joint in updated.fixed_glass.get(key, {}).values()})
        # Prefer the outer skin over a duplicated interior skin.
        part=max(con.pieces,key=lambda p:slot.sign*p.points[:,0].mean())
        updated.contact_panes[slot.name]=part.points
        updated.targets[slot.name]=cp._bounds(part.points)
    return updated


def templates(records, links, samples_by_joint, bones, slots, *, base):
    """Match only the same physical child. The final geometry slot is assigned later."""
    raw, active, panes = dict(records), dict(links), dict(samples_by_joint)
    for slot in slots:
        child, name = slot.child, slot.name
        if (active.get(child, name) != name or (name in active.values() and child not in active)
                or (slot.anchor is not None and slot.anchor not in active.values())
                or (slot.anchor is None and (name != "windscreen_r" or slot.carrier != "chassis"
                                             or not slot.absent))):
            raise ValueError("Conflicting fixed glass owner")
        joint = bones[name]
        if base and slot.absent:
            if not raw or child in raw or joint in panes:
                raise ValueError("Missing or occupied Base glass table")
            raw[child] = slot.medium_record
            panes[joint] = slot.medium_sample
        if (joint not in panes or child not in raw or not vg.breakable_record(raw[child])
                or struct.unpack_from("<4sH", raw[child], 64) != (b"CWGV", child)):
            raise ValueError("Missing donor glass sample for an independent insert")
        active[child] = name
    return raw, active, panes


def _surfaces(doc, data, cfg, ref, rows, rig, sockets):
    """Use the same face splitting, transforms and winding as the packed source."""
    wanted = {k for s in sockets for k in (s.name, s.anchor) if k is not None}
    meshes = []
    for mesh in doc["meshes"]:
        primitives = mesh.get("primitives", [])
        keys = mesh.get("_source_primitives", range(len(primitives)))
        use = [(k,p) for k,p in zip(keys,primitives,strict=True) if "material" in p
               and rows[p["material"]]["shader"] == f"{vg.GLASS_SHADER:08x}"]
        meshes.append(dict(mesh, primitives=[p for _,p in use], _source_primitives=[k for k,_ in use]))
    result = {}
    bones = ref["drawable"]["skeleton"]
    for pts, ns, _, ix, j, _ in cd.parts(dict(doc,meshes=meshes),data,dict(cfg,wheel_source="native"),
                                         ref,0,trace=True,rig=rig,steering=set()):
        name = bones[j]["name"]
        if name in wanted:
            result.setdefault(name,[]).append((np.asarray(pts),np.asarray(ns),np.asarray(ix).reshape(-1,3)))
    if result.keys()!=wanted:
        raise ValueError("No matching indexed panes")
    return result


def _rays(items, record, direction):
    """Rasterise the outer *indexed* surface, excluding empty corners and holes."""
    p, _, faces = max(items, key=lambda a:vg.opening_score(a[0],a[1],a[2].ravel(),direction))
    if len(faces) > 32768:
        raise ValueError("Unbounded fixed contact surface")
    frame = gc.axes(gf.rebuild(record,p,faces))
    xyz = p @ frame
    lo, hi = gc.limits(xyz[:,:2])
    if (hi-lo < .01).any():
        raise ValueError("Unmeasurable side glass")
    size = 24
    mask = gf._coverage((xyz[:,:2]-lo)*size/(hi-lo), faces, size, size)
    step = (hi-lo)/(size*gf.SUBPIXELS)
    uv = lo+(np.argwhere(mask)[:,::-1]+.5)*step
    left, right = gc._intersection(xyz[faces],uv)
    covered = np.isfinite(left)
    if not len(covered) or covered.mean() < .98:
        raise ValueError("Ambiguous insert footprint")
    return frame, uv[covered], left[covered], right[covered]


def _hits(rays, triangles):
    axis, uv, lo, hi = rays
    a, b = gc._intersection(triangles@axis,uv)
    return float(np.mean((a-hi<=.020) & (lo-b<=.020)))


def _qualify(tiers, damage, rig, sockets, surfaces):
    """Measure the real posed contacts in every level, including both neighbours.

    A pair is optional. Reject both sides before changing the working rig if
    either insert cannot be supported independently on any native level.
    """
    from glass_roof import outer_indices
    from glass_attributes import exterior_directions

    result = {}
    near = None
    for suffix, f, ref in reversed(tiers):
        bones = ref["drawable"]["skeleton"]
        ids = {b["name"]:b["index"] for b in bones}
        original = vg.read_windows(f.v)
        links = art.window_links(f,bones,original,common=damage.windows)
        wanted = {**links, **{s.child:s.name for s in sockets if s.child in original}}
        read = samples(f,0,original,wanted,ids)
        raw, active, panes = templates(original, links, read, ids, sockets, base=not suffix)
        owners = {name:i for i,name in active.items()}
        exterior = exterior_directions(panes, high=near)
        if suffix=="_hi":
            near = high_directions(panes)

        rig.apply(f,bones)
        grid,_ = phys.sync(f,bones,damage.grid,targets=rig.targets,panes=rig.contact_panes,inserts=sockets)
        _, _, frames, shapes, _ = phys._physical_parts(f,bones)
        for s in sockets:
            def measure(name):
                idx = owners[name]
                shape = shapes[idx]
                faces = outer_indices(f,shape)
                if faces is None or ids[name] not in exterior:
                    raise ValueError("Missing contact or outer side")
                hull = phys._mesh(f,shape,frames[idx],word(f.v,shape+208,"I"),176)
                return _rays(surfaces[name], raw[idx], exterior[ids[name]]), hull[faces]
            fixed, contact = measure(s.name)
            own = _hits(fixed,contact)
            if s.anchor is None:
                shared = _rear_contact(s,fixed,grid,damage,f,frames,shapes,ids,raw)
            else:
                moving, adjacent = measure(s.anchor)
                shared = max(_hits(fixed,adjacent), _hits(moving,contact))
            # Conservative acceptance limits on both surfaces. A separate
            # fracture map is optional and cannot displace the main window.
            if own < .80 or shared > .02:
                raise ValueError("Insufficient independent glass contact")
            result.setdefault(s.name,{})[suffix or "base"] = dict(coverage=own, overlap=shared)
    return result


def _rear_owner(bones, damage):
    """Only a static cabin pane on the chassis region. Never the moving hatch or roof."""
    ids = {b["name"]: b["index"] for b in bones}
    leaf, root = ids.get("windscreen_r"), ids.get("chassis")
    if (leaf is None or root is None or damage.regions.get(leaf) != 0
            or damage.regions.get(root) != 0 or damage.grid.blocks[0,6] != root
            or leaf in damage.grid.blocks[:,6] or any(b["parent"] == leaf for b in bones)):
        return None
    parent = bones[leaf]["parent"]
    if parent == root:
        return leaf
    if (parent is not None and parent == ids.get("bodyshell")
            and bones[parent]["parent"] == root and damage.regions.get(parent) == 0
            and parent not in damage.grid.blocks[:,6]):
        return leaf
    return None


def _rear_slot(tiers, damage):
    """Restore a missing Base map only on its existing, proven rear collision child."""
    from glass_roof import outer_indices

    if [t for t,_,_ in tiers] != ["", "_mid", "_hi"]:
        return None
    name = "windscreen_r"
    group = None
    for suffix,f,ref in tiers:
        bones = ref["drawable"]["skeleton"]
        ids = {b["name"]: b["index"] for b in bones}
        joint = _rear_owner(bones,damage)
        if joint is None or not word(f.v,f.draw+80,"Q") or table_references(f) != (vg.GLASS_FIELD,):
            return None
        _,_,frames,shapes,groups = phys._physical_parts(f,bones)
        current = groups.get(name)
        raw = vg.read_windows(f.v)
        if (not raw or not current or current["parent"] != "chassis"
                or len(current["children"]) != 1 or any(g["parent"] == name for g in groups.values())):
            return None
        child, = current["children"]
        shape = shapes[child]
        faces = outer_indices(f,shape)
        if (faces is None or word(f.v,shape+208,"I") < 4
                or f.ptr(f.ptr(40)+child*80+48) != shape):
            return None
        hull = phys._mesh(f,shape,frames[child],word(f.v,shape+208,"I"),176)
        if not suffix:
            if child in raw or any(c == child or n == name for c,n in damage.windows):
                return None
            group,original,index = current,hull,joint
            continue
        if (current != group or joint != index or original.shape != hull.shape
                or not np.allclose(original,hull,atol=.001,rtol=0.)
                or child not in raw or not vg.breakable_record(raw[child])
                or struct.unpack_from("<HH",raw[child],96) != (0,2)):
            return None
        gf.unpack(raw[child])
        axis = gc.axes(raw[child])
        for lod in range(4):
            if not word(f.v,f.draw+80+8*lod,"Q"):
                continue
            panes = samples(f,lod,raw,{child:name},ids)
            outer = high_directions(panes).get(joint)
            if outer is None or outer[1] >= 0:
                return None
            if suffix == "_mid" and not lod:
                record,skin,direction,frame = raw[child],panes[joint],outer,axis
            elif outer@direction < .98 or np.min(np.diag(axis.T@frame)) < .92:
                return None
    return Socket(child,name,"chassis",None,0,False,True,record,skin)


def _rear_contact(slot, rays, grid, damage, f, frames, shapes, ids, raw):
    """Reject a new hit outside the damage cell or shared with a different pane."""
    from pane_support import _skins, _error
    from glass_roof import triangles

    i = slot.child
    xyz = _skins(f,shapes[i],frames[i])
    if np.max(_error(grid,damage.regions[ids[slot.name]],xyz)) > .001:
        raise ValueError("Rear glass extends beyond its damage cell")
    shared = 0.
    for child in raw:
        if child == i:
            continue
        tri = triangles(f,shapes[child],frames[child])
        if tri is None:
            raise ValueError("Unknown adjacent glass contact")
        shared = max(shared,_hits(rays,tri))
    return shared


def _rear_only(old, new):
    name = "windscreen_r"
    if (new is None or name not in new.panes.values() or name in new.static_panes
            or new.details.get(name,{}).get("anchor") != name
            or old.selected != new.selected or old.joints != new.joints or old.hidden != new.hidden
            or old.panes != {k:n for k,n in new.panes.items() if n != name}):
        return False
    for before, after in ((old.positions,new.positions), (old.targets,new.targets),
                          (old.contact_panes,new.contact_panes)):
        if (name in before or set(before)|{name} != set(after)
                or any(not np.array_equal(v,after[k]) for k,v in before.items())):
            return False
    return True


def _rear(doc, data, cfg, ref, rows, rig, damage, references):
    if (not ref or not getattr(damage,"windows",None) or not _automatic(cfg,rig)
            or any(name == "windscreen_r" for _,name in damage.windows)
            or _rear_owner(ref["drawable"]["skeleton"],damage) is None):
        return rig
    try:
        tiers = list(references())
        slot = _rear_slot(tiers,damage)
        if slot is None:
            return rig
        candidate = art.plan(doc,data,cfg,ref,tiers[0][1],rows,damage,rear_contact=slot.child)
        if not _rear_only(rig,candidate):
            return rig
        surfaces = _surfaces(doc,data,cfg,ref,rows,candidate,(slot,))
        fit = _qualify(tiers,damage,candidate,(slot,),surfaces)
    except ValueError:
        # Keep the original warning and carrier when independent contact is unproven.
        return rig
    damage.inserts = (slot,)
    damage.insert_coverage = fit
    return candidate


def plan(doc, data, cfg, ref, rows, rig, damage, references):
    """Return a fully checked optional rig. Never mutate the caller's assignments."""
    rig = _rear(doc,data,cfg,ref,rows,rig,damage,references)
    if not _eligible(cfg,rig):
        return rig
    pairs = list(_sheets(doc,data,cfg,ref,rows,rig))
    if not pairs:
        return rig
    tiers = list(references())
    try:
        options = _propose(discover(tiers,damage),rig,pairs)
        if not options:
            return rig
        matches = [item for pair in options for item in pair]
        sockets = tuple(item.socket for item in matches)
        candidate = augment(rig,matches)
        surfaces = _surfaces(doc,data,cfg,ref,rows,candidate,sockets)
        fit = _qualify(tiers,damage,candidate,sockets,surfaces)
    except ValueError as exc:
        rig.warnings.append(f"Fixed side glass kept on its carrier. {exc}")
        return rig
    damage.inserts = getattr(damage,"inserts",()) + sockets
    damage.insert_coverage = {**getattr(damage,"insert_coverage",{}), **fit}
    return candidate


def checked_links(f, bones, records, ordinary, sockets):
    """Recognise only pre-qualified, paired, fixed children. Never accept a name prefix."""
    groups = read_groups(f,bones)
    ids = {b["name"]:b["index"] for b in bones}
    result = dict(ordinary)
    pending = set(records)-ordinary.keys()
    extra = [s for s in sockets if s.child in pending]
    if len(extra)!=len(pending) or not extra:
        raise ValueError("Unrecognised independent glass child")
    for s in extra:
        if (s.name in art.PANES or s.name in ordinary.values() or s.carrier not in art.DOORS.values()
                or not {s.name,s.carrier,s.anchor,s.anchor+"_mover"}.issubset(ids)
                or s.name not in groups or groups[s.name]["parent"]!=s.carrier
                or groups[s.name]["children"]!=[s.child] or bones[ids[s.name]]["parent"]!=ids[s.carrier]
                or s.anchor not in ordinary.values() or groups[s.anchor]["parent"]!=s.carrier
                or bones[ids[s.anchor]]["parent"]!=ids[s.anchor+"_mover"]
                or bones[ids[s.anchor+"_mover"]]["parent"]!=ids[s.carrier]
                or any(b["parent"]==ids[s.name] for b in bones)
                or any(g["parent"]==s.name for g in groups.values())
                or not vg.breakable_record(records[s.child])
                or struct.unpack_from("<HH",records[s.child],96)!=(0,2)):
            raise ValueError("Unverified fixed glass attachment")
        peers = [t for t in sockets if t.child in records and t.sign==-s.sign and t.ahead==s.ahead
                 and t.anchor[-1]==s.anchor[-1] and t.carrier in art.DOORS.values()]
        if len(peers)!=1:
            raise ValueError("Ambiguous independent side glass pair")
        if groups[s.anchor]["children"] != [next(i for i,n in ordinary.items() if n==s.anchor)]:
            raise ValueError("Unexpected neighbour in independent glass pair")
        result[s.child] = s.name
    return result


def readback(f, skeleton, records, ordinary, donor, cache):
    """Resolve exceptional child identities from pinned originals, never from a manifest hint."""
    from deformation_lattice import DamageMap
    unknown = frozenset(set(records)-ordinary.keys())
    if cache.setdefault("children", unknown)!=unknown:
        raise ValueError("Inconsistent independent windows across vehicle LODs")
    if not unknown:
        return ordinary
    if "slots" not in cache:
        tiers = list(DamageMap.verified_tiers(donor))
        cache["slots"] = discover(tiers,DamageMap.from_tiers(tiers))
    return checked_links(f,skeleton,records,ordinary,cache["slots"])
