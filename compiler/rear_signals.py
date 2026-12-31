"""Identify the actual rear optics independently of the selected vehicle skeleton."""
import re

import numpy as np


_OTHER = re.compile(r"\b(?:marker|clearance|reflector|interior|ambient|fog|reverse|"
                    r"reversing|puddle|courtesy|plate|siren|emergency|exhaust|badge)\b")


def definition(doc):
    from signal_optics import _linear, rear_colour
    item=(doc.get("extras") or {}).get("sourceIndicator")
    value=item.get("color") if isinstance(item,dict) else None
    if (isinstance(value,list) and len(value)==3
            and all(type(x) is int and 0<=x<=255 for x in value)):
        tone=rear_colour(_linear(np.asarray([value])/255.))
        if tone in ("red","amber"):
            return tone


def editable(cfg, key, role):
    """Manual surface edits, even exclusions, take precedence on this assembly."""
    pair=key.rsplit(":",1)[0]
    changes=(cfg.get("lighting") or {}).get("changes",{})
    if any(k==pair or k.startswith(pair+":") for k in changes):
        return False
    return not any(k==key or k.startswith("joint:"+role) or k.startswith("joint:indicator_")
                   for field in ("inactive_lamp_edits","light_positions","headlamp_aim")
                   for k in cfg.get(field,{}))


def paired(items, lower, span):
    if len(items)!=2 or {l["side"] for _,l in items}!={"left","right"}:
        return False
    a,b=sorted(items,key=lambda p:p[1]["side"])
    x=(np.array(a[1]["position"])-lower)/span
    y=(np.array(b[1]["position"])-lower)/span
    if x[0]>.37 or y[0]<.63 or min(x[2],y[2])<.76:
        return False
    x[0]=1.-x[0]
    return bool(np.max(np.abs(x-y))<=.035)


def identify(source,doc,data,cfg,rows,lamps,regions,bounds):
    """Resolve a real pair first. A shared stop is a distinct, last-resort design.

    Never use a reflector or a broad red material alone to create a signal.
    The separate electrical proof runs against the actual installed donor.
    """
    from signal_optics import island_colour
    from vehicle_lighting import joint_name
    if (cfg.get("import_mode")=="manual" or bounds is None or len(bounds)!=2 or not lamps):
        return
    lower,upper=map(np.asarray,bounds)
    span=upper-lower
    if span.shape!=(3,) or not np.isfinite(span).all() or np.min(span)<=0:
        return
    # Evidence is taken on source geometry, before automatic material edits.
    images={}
    front=set()
    stops=[]
    strips=set()
    ambiguous=False
    separate=False
    orange=[]
    for key,lamp in lamps.items():
        role=lamp["role"]
        pos=lamp.get("position")
        if pos is None:
            continue
        idx=lamp.get("material",-1)
        if not 0<=idx<len(rows):
            continue
        row=rows[idx]
        ch=lamp.get("sourceChannel")
        if lamp.get("yaw")==0:
            if role=="indicator" and (ch in (5,6) or lamp.get("confidence")=="high"):
                front.add(lamp["side"])
            continue
        x,y,z=(np.asarray(pos)-lower)/span
        if z<.72:
            continue
        if role=="indicator" or ch in (7,8):
            separate=True
        if (row.get("role")!="light" or row.get("authoredEmission")
                or row.get("name") in (cfg.get("material_overrides") or {})
                or not len(regions.get(key,())) or not editable(cfg,key,"brakelight")):
            if role in ("brake","indicator") and row.get("role")=="light":
                ambiguous=True
            continue
        if role=="tail":
            if ch in (3,4) or lamp.get("confidence")=="high":
                strips.add(lamp["side"])
            continue
        if role not in ("brake","indicator","review"):
            continue
        if role=="brake" and (lamp["side"]=="center" or ch==11):
            continue
        if role=="review" and (ch or lamp.get("unresolved")
                or _OTHER.search(re.sub("[^a-z0-9]+"," ",lamp.get("label","").casefold()))):
            continue
        i,j,_=map(int,key.split(":"))
        prim=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        mat=doc["materials"][idx]
        try:
            tone=island_colour(source,doc,data,prim,mat,regions[key],images,rear=True,
                                dedicated=role=='indicator' and ch in (7,8))
        except (KeyError,ValueError,OSError):
            tone=None
        if role=="indicator":
            if tone=="neutral":
                tone=definition(doc)
            if tone in ("red","amber") and joint_name(lamp):
                lamp["rearTone"]=tone
        elif role=="brake":
            if (tone in ("red","neutral") and (ch in (9,10) or (not ch and
                    lamp.get("confidence")=="high" and tone=="red"))):
                stops.append((key,lamp))
            else:
                ambiguous=True
        elif tone=="amber" and .20<y<.91 and z>=.79:
            orange.append((key,lamp))
    if (separate or ambiguous or front!={"left","right"} or
            not ("center" in strips or {"left","right"}<=strips) or
            "KHR_lights_punctual" in (doc.get("extensions") or {}) or
            "KHR_lights_punctual" in doc.get("extensionsUsed",())):
        return
    if any(v.get("role") in ("rear","brake") for v in
           (cfg.get("lighting") or {}).get("changes",{}).values()):
        return
    if orange:
        if paired(orange,lower,span) and _outward(doc,data,cfg,orange,regions,span):
            for key,lamp in orange:
                lamp.update(role="indicator",confidence="high",rearTone="amber",rearIndicator=True)
        return
    if paired(stops,lower,span):
        channels={lamp.get("sourceChannel") for _,lamp in stops}
        if channels=={9,10} or channels<={0,None}:
            for _,lamp in stops:
                lamp["combinedTurn"]=True


def _outward(doc,data,cfg,items,regions,span):
    """An unlabelled orange light must face rearwards, away from the boot."""
    from complex_drawable import scene_nodes
    from light_assignments import triangles
    from vehicle_lighting import array
    transforms={n:np.asarray(t) for n,t,corner in scene_nodes(doc,cfg)[0] if not corner}
    sizes=[]
    for key,_ in items:
        i,j,_=map(int,key.split(":"))
        if i not in transforms:
            return False
        p=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        ids=regions[key]
        pts=array(doc,data,p["attributes"]["POSITION"])@transforms[i][:3,:3].T
        size=np.ptp(pts[ids],axis=0)
        if (not np.isfinite(size).all() or max(size[:2]/span[:2])>.30
                or size[2]>.12*span[2]):
            return False
        sizes.append(size)
        faces=triangles(doc,data,p)
        used=np.isin(faces,ids)
        if (used.all(1)!=used.any(1)).any():
            return False
        a,b,c=pts[faces[used.all(1)]].transpose(1,0,2)
        projected=np.cross(b-a,c-a)
        if np.abs(projected[:,2]).sum()<=.5*np.linalg.norm(projected,axis=1).sum():
            return False
    return np.allclose(*sizes,rtol=.12,atol=.003*span[0])
