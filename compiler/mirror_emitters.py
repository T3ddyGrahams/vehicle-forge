"""Qualify otherwise unassigned, bilateral repeater strips on front door mirrors."""
import re

import numpy as np

from signal_optics import island_colour as _emission


# An electrical source ID always wins. A white strip by itself is not a switch.
_OTHER = re.compile(r"\b(?:courtesy|welcome|ambient|puddle|approach|entry|ground|reading|"
                    r"interior|cabin|dome|glove ?box|floor|foot ?well|vanity|map ?light|"
                    r"logo|decor|mood|marker|clearance|spot|camera|blind|warning|"
                    r"assist|bsd|bsm|downlight|projector|drl|daytime|parking)\w*")
_MIRROR = re.compile(r"\b(?:mirrors?|wingmirror|sidemirror|rearview)\b")


def ribbon(lo, hi, lower, span):
    """Thin external band in the upper, outboard part of the passenger cell."""
    x,y,z = ((lo + hi) * .5 - lower) / span
    w,h,d = (hi-lo) / span[0]
    width = np.hypot(w,d)
    if (abs(x-.5) >= .405 and .44 < y < .86 and .23 < z < .58
            and .018 <= width <= .155 and 0 < h < min(.019, width/3.5)):
        return "left" if x < .5 else "right"


def qualify(source, doc, data, cfg, rows, lamps, regions, candidates, bounds):
    """Add a complete pair once. Do not invent a channel, a beam or geometry."""
    if len(candidates)<2 or len(bounds)!=2 or cfg.get("import_mode")=="manual":
        return
    from articulation import _source_nodes, options
    from vehicle_scene import IDENTITY
    from vehicle_lighting import label_text
    from glb_geometry import rows as accessor
    # A named glTF indicator can already have a side role without a GTA
    # channel. Only re-qualify that *same* island, never a competing repeater.
    named = {k for k,v in lamps.items() if v.get("role")=="side"}
    if any(k not in candidates or lamps[k].get("sourceChannel")
           or lamps[k].get("manual") or set(regions.get(k,())) != set(candidates[k][1])
           for k in named):
        return
    front={}
    for lamp in lamps.values():
        idx = lamp["material"]
        if lamp["role"]=="indicator" and lamp["yaw"]==0 and lamp["confidence"]=="high" and idx>=0:
            ref = doc["materials"][idx].get("emissiveTexture")
            if ref:
                front.setdefault(ref["index"],set()).add(lamp["side"])
    parents={child:i for i,node in enumerate(doc["nodes"]) for child in node.get("children",())}
    lower,upper = bounds
    span = upper-lower
    overrides = cfg.get("material_overrides") or {}
    images, accepted = {}, {}
    owners,excluded,matrices,_ = _source_nodes(doc,cfg,IDENTITY,options(cfg))
    for key,(idx,ids,side,lo,hi,label) in candidates.items():
        i,j,_ = map(int,key.split(":"))
        if i in excluded or i not in matrices:
            continue
        row = rows[idx]
        node = doc["nodes"][i]
        prim = doc["meshes"][node["mesh"]]["primitives"][j]
        mat = doc["materials"][idx]
        if (row["role"]!="light" or row.get("authoredEmission") or row["name"] in overrides
                or "NORMAL" not in prim["attributes"] or "KHR_lights_punctual" in node.get("extensions",{})):
            continue
        ancestry = []
        ancestor = i
        while ancestor is not None:
            ancestry.append(doc["nodes"][ancestor].get("name",""))
            ancestor = parents.get(ancestor)
        text = label_text(" ".join([label,*ancestry]))
        if _OTHER.search(text):
            continue
        part = owners[i][0][0] if i in owners else None
        if part != "door_"+side and (part or not _MIRROR.search(text)):
            continue
        # A courtesy lamp faces the road, not the outward face of the mirror.
        transform = np.asarray(matrices[i])[:3,:3]
        if not np.isfinite(transform).all() or np.linalg.det(transform)==0:
            continue
        normal = np.asarray(accessor(doc,data,prim["attributes"]["NORMAL"],"VEC3",(5126,)))[ids]
        normal = normal @ np.linalg.inv(transform)
        n = normal / np.maximum(np.linalg.norm(normal,axis=1,keepdims=True),1.e-9)
        sign = -1 if side=="left" else 1
        if (np.mean(np.maximum(sign*n[:,0],-n[:,2])) < .4
                or np.mean(abs(n[:,1]))>.52 or np.mean(n[:,2])>.25):
            continue
        try:
            emission = _emission(source,doc,data,prim,mat,ids,images)
        except (KeyError,ValueError,OSError):
            continue
        ref = mat.get("emissiveTexture",{}).get("index")
        shared = front.get(ref)=={"left","right"}
        # A named, physically qualified turn signal can use a separate
        # neutral lens. Unnamed white trim still needs a shared indicator atlas.
        if not emission or not (shared or emission=="amber" or key in named):
            continue
        if side in accepted:
            return  # Cannot separate these two strips into distinct circuits.
        accepted[side] = (key,idx,ids,(lo+hi)*.5,hi-lo,label,emission,ref)
    if set(accepted)!={"left","right"}:
        return
    left,right=accepted["left"],accepted["right"]
    if named and named != {left[0],right[0]}:
        return
    mirrored = left[3].copy()
    mirrored[0] = lower[0]+upper[0]-mirrored[0]
    if (np.any(abs(mirrored-right[3]) > span*.02)
            or not np.allclose(left[4],right[4],rtol=.15,atol=.002*span[0])
            or left[6:]!=right[6:]):
        return
    for side,(key,idx,ids,centre,_,label,_,_) in accepted.items():
        lamps[key] = dict(label=label, role="side", side=side, position=centre.tolist(),
                          yaw=0. if centre[2]<(lower[2]+upper[2])*.5 else 180.,
                          material=idx, confidence="high", mirrorIndicator=True)
        regions[key] = list(ids)
