"""One imported emitting lens per side with two native beam functions.

The source geometry, fitted pose and the user's optical catalogue must
independently agree. Keep the upper beam as a separate electrical output.
Only its physical lens lookup can refer to the normal headlamp on that side.
"""
import struct

import numpy as np

from lamp_catalog import MAIN_BEAM_KIND
from late_vehicle_package import hash32


_PAIRS = tuple(("headlight_"+side, "headlight_hi_"+side) for side in "lr")
_ANCHORS = {hash32(name):hash32(low) for low,high in _PAIRS for name in (low,high)}


def _sockets(names, parents, grid):
    """Fixed sibling sockets, one stock damage frame except for the source XYZ."""
    if grid is None or grid.bones.shape!=(len(names),24):
        return ()
    result = []
    for low,high in _PAIRS:
        if names.count(low)!=1 or names.count(high)!=1:
            return ()
        i,j = names.index(low), names.index(high)
        parent = parents[i]
        if (parent!=parents[j] or not isinstance(parent,int) or not 0<parent<min(i,j)
                or parents[parent]!=0 or names[0]!="chassis"):
            return ()
        row,other = grid.bones[i],grid.bones[j]
        # Six uint16 cells contain the three mutable float32 translations.
        if (row[1]!=parent or not np.array_equal(row[:8],other[:8])
                or not np.array_equal(row[14:],other[14:])):
            return ()
        result.append((i,j))
    return result if parents[result[0][0]]!=parents[result[1][0]] else ()


def candidates(doc, lamps, regions, rig, damage, owners, decisions, table, moving, slots, *, cfg):
    """Require a complete, unedited primary lens and no authored upper lamp."""
    from deformation_lattice import RIGID
    from vehicle_lighting import joint_name
    if rig is None or not getattr(damage,"grid",None):
        return ()
    sources = [(key,v) for key,v in lamps.items() if v["role"] in ("low","high")]
    if len(sources)<2 or any(v["role"]!="low" or v.get("confidence")!="high"
                               or v.get("explicit") or v.get("secondaryRunning") for _,v in sources):
        return ()
    from emitter_groups import projection
    from emitter_layout import authored_optics
    if authored_optics(doc,cfg,{high for _,high in _PAIRS},lamps):
        return ()
    bones = [table[i] for i in sorted(k for k in table if type(k) is int)]
    if not bones or bones[-1]["index"]!=len(bones)-1:
        return ()
    sockets = _sockets([b["name"] for b in bones],[b["parent"] for b in bones],damage.grid)
    if not sockets:
        return ()
    result = []
    for (low,high),(i,j) in zip(_PAIRS,sockets):
        if (moving.get(low) or moving.get(high) or damage.regions.get(i)!=RIGID+i
                or damage.regions.get(j)!=RIGID+j):
            return ()
        a,b = (bones[q].get("bind_matrix",()) for q in (i,j))
        if len(a)!=16 or len(b)!=16 or not np.allclose(a[:12],b[:12],rtol=0,atol=3e-6):
            return ()
        hits = [key for key,v in sources if joint_name(v)==low]
        if not hits or (len(hits)>1 and projection(hits, lamps, decisions, continuous=True) is None):
            return ()
        for key in hits:
            signal = decisions.get(key,{})
            if signal.get("mode")!="switch" or signal.get("joint")!=low or signal.get("requested")!=low:
                return ()
            node,index,_ = map(int,key.split(":"))
            pair = node,index
            mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
            source = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
            if (rig.joints.get(rig.selected.get(source),"chassis")!="chassis"
                    or any(source in getattr(rig,k,{}) for k in ("panes","fixed_glass","static_vertices"))):
                return ()
            accessor = mesh["primitives"][index]["attributes"]["POSITION"]
            count = doc["accessors"][accessor]["count"]
            vertices = regions[key]
            if (count<3 or len(vertices)!=count or set(vertices)!=set(range(count))
                    or any(owners.get(pair,{}).get(v)!=low
                           or slots.get(pair,{}).get(v)!=signal["slot"] for v in vertices)):
                return ()
            result.append(key)
    if len(result)!=len(sources):
        return ()
    return result


def fitted(switches, positions, owners, config):
    """Only the untouched synthetic upper pivot may share a primary lens."""
    if (config.get("import_mode")=="manual" or (config.get("lighting") or {}).get("changes")
            or any(config.get(k) for k in ("light_positions","headlamp_aim","inactive_lamp_edits"))):
        return False
    source = set()
    for side,(low,high) in enumerate(_PAIRS):
        token = owners.get(low)
        group = getattr(owners,"members",{}).get(low,(token,))
        if (not token or token.startswith("joint:") or owners.get(high)!="joint:"+high or token not in group
                or any(k not in group and any(v.get(q) in (low,high) for q in ("requested","joint","contact"))
                       for k,v in switches.items())):
            return False
        for key in group:
            s = switches.get(key,{})
            if (s.get("singleLens") is not True or s.get("role")!="low"
                    or s.get("mode")!="switch" or s.get("joint")!=low or s.get("requested")!=low
                    or s.get("channel") not in (None,1+side)
                    or any(s.get(k) for k in ("contact","sharedSwitch","pairedFrom"))):
                return False
            source.add(s.get("channel") is not None)
        x,y = (np.asarray(positions.get(n,())) for n in (low,high))
        if (x.shape!=(3,) or y.shape!=(3,) or not np.isfinite(x).all()
                or not np.allclose(x,y,rtol=0,atol=3e-6)
                or x[0]*(1 if side else -1)<=0 or x[1]<=0):
            return False
    return len(source)==1


def optics(index, row, *, bones=None, source=None):
    """Trace both original control paths to an equivalent native shared layout.

    Scan the known catalogue at compilation only. Session replay rechecks
    the exact recorded layout without searching for substitutes.
    """
    from light_circuits import _same_axis, _SIDE, _SHARED
    def beams(code):
        return [v for v in index.sets.get(code,()) if v.joint in _ANCHORS]
    used = [(code,v) for code in row.sets for v in beams(code)]
    if (len(used)!=4 or len({code for code,_ in used})!=1
            or {v.joint for _,v in used}!=_ANCHORS.keys()
            or len({v.logical for _,v in used})!=4):
        return None
    target = used[0][0]
    points = {p.logical:p for _,p in used}
    if any(v.kind!=MAIN_BEAM_KIND or v.record[48:]!=bytes(16) for v in points.values()):
        return None
    # Some original sets contain additional records addressed to absent
    # sockets. Never write these, or move an output shared by live sockets.
    live = {hash32(b["name"]) for b in bones} if bones else set()
    if any(v.logical in points and v.joint not in _ANCHORS and (code!=target or v.joint in live)
           for code in row.sets for v in index.sets[code]):
        return None
    controls = {}
    for p in points.values():
        actions = index.commands(row,p.logical)
        if (set(actions).intersection(_SIDE.values()) or len(actions)!=len(set(actions))
                or _SHARED not in actions
                or any(index.controls[k][1].count(p.logical)>1 for k in row.rules)):
            return None
        upper = p.joint!=_ANCHORS[p.joint]
        signature = p.variant,set(actions)
        if controls.setdefault(upper,signature)!=signature:
            return None
    low,high = controls[False],controls[True]
    if low[0]==high[0] or len(high[1])<2 or not high[1]<low[1] or len(low[1]-high[1])!=1:
        return None
    match = None
    for code in index.sets if source is None else (source,):
        trial = beams(code)
        if not code or code in row.sets or len(trial)!=4 or {v.logical for v in trial}!=points.keys():
            continue
        if any(v.joint!=_ANCHORS[points[v.logical].joint]
               or v.record[8:32]!=points[v.logical].record[8:32]
               or v.record[48:]!=points[v.logical].record[48:]
               or not _same_axis(v,points[v.logical]) for v in trial):
            continue
        if match is not None:
            return None
        match = code
    if not match:
        return None
    # Leave all original electrical keys, quaternions, presets, power,
    # cone geometry and offsets byte-identical.
    return match,target,{v.joint:v.record[:4]+struct.pack("<I",_ANCHORS[v.joint])+v.record[8:]
                         for v in points.values() if v.joint!=_ANCHORS[v.joint]}


def verify(layout, world, damage, joints):
    """Inspect every written LOD, including its material-independent geometry."""
    from deformation_lattice import RIGID
    pairs = _sockets([r[0] for r in layout],[r[1] for r in layout],getattr(damage,"grid",None))
    if not pairs or any(i not in joints or j in joints or damage.owners.get(i)!=RIGID+i
                        or not np.allclose(world[i],world[j],rtol=0,atol=3e-6)
                        or not np.array_equal(damage.grid.bones[i],damage.grid.bones[j])
                        for i,j in pairs):
        raise ValueError("Headlamp lens, motion or damage binding changed")
