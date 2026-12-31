"""Source-space fitting. No writes to native templates."""
import re
import hub_recovery as recovery
import numpy as np
from viewport import array, affine, compose, OCCUPANT_COLOR

def source_markers(doc, matrices, bounds):
    """Unique active origins in native axes, with their actual scene nodes."""
    from collections import defaultdict
    from articulation import _pivot
    from donor_capabilities import SEAT, EXHAUST, WHEEL
    from occupant_fit import AXES, SEAT_TAGS, AUXILIARY
    centre = bounds.mean(0)
    found = defaultdict(list)
    names = set()
    for i, transform in matrices.items():
        node = doc["nodes"][i]
        extra = node.get("extras",{})
        if not isinstance(extra,dict):
            continue
        name = re.sub(r"__vf_\d+$", "",node.get("name","").casefold())
        name = re.sub("[^a-z0-9]+","_",name).strip("_")
        if type(extra.get("sourceJoint")) is int:
            name = SEAT_TAGS.get(extra["sourceJoint"],name)
        name = AUXILIARY.get(name,name)
        if name in ("driver_seat","driver_seat_anchor","seat_lf"):
            name = "seat_dside_f"
        if name in ("passenger_seat","passenger_seat_anchor","seat_rf"):
            name = "seat_pside_f"
        if name:
            names.add(name)
        if not (SEAT.fullmatch(name) or EXHAUST.fullmatch(name) or WHEEL.fullmatch(name)
                or re.fullmatch(r"hub_[lr][fr]",name)
                or name in ("engine","engineblock","plate_f","plate_r","numberplate")
                or name.startswith(("door_handle_","handle_","entry_","suspension_"))):
            continue
        if not set(node).intersection(("matrix","translation")) and "pivot" not in extra and "mesh" in node:
            continue
        value = _pivot(node,transform)
        if value is None or not np.isfinite(value).all():
            continue
        if "bindMatrix" in extra and "sourceJoint" in extra:
            try:
                bind = np.asarray(extra["bindMatrix"],float)
            except (TypeError, ValueError):
                continue
            if (bind.shape != (3,4) or not np.isfinite(bind).all() or extra.get("pivot") is None or
                    not np.allclose(AXES @ extra["pivot"],bind[:,3],atol=1.e-5)):
                continue
        if not np.all((value >= bounds[0]-.05*(bounds[1]-bounds[0])) &
                      (value <= bounds[1]+.05*(bounds[1]-bounds[0]))):
            continue
        if SEAT.fullmatch(name) and abs(value[0]-centre[0])<.025*(bounds[1,0]-bounds[0,0]):
            continue
        found[name].append((i,value))
    return {k:v[0] for k,v in found.items() if len(v)==1}, sorted(names)


def scene_markers(doc,transforms,low,high):
    """Return unique source markers in the same Y-up frame as the drawn geometry."""
    from occupant_fit import AXES
    corners=np.array([low,high]) @ AXES.T
    origins,_=source_markers(doc,transforms,np.array([corners.min(0),corners.max(0)]))
    return {name:(i,AXES.T @ p) for name,(i,p) in origins.items()}


def combined_tires(pieces, nodes, transforms, low, high):
    """Four circular tire envelopes in one material-merged mesh."""
    mid=(low+high)/2
    width,height,length=high-low
    best={}
    for i,v,text in pieces:
        name=nodes[i].get("name")
        if not name or nodes[i].get("children") or len(v)<48:continue
        if not re.search(r"tire|tyre|rubber|pneu",text):continue
        if np.min(v[:,1])>low[1]+.05*height:continue
        found={}
        for k in ("lf","rf","lr","rr"):
            q=v[((v[:,0]<mid[0])==(k[0]=="l")) & ((v[:,2]<mid[2])==(k[1]=="f"))]
            if len(q)<12:break
            a,b=q.min(0),q.max(0)
            w,h,d=b-a
            c=(a+b)/2
            r=(d+h)/4
            if not (.09*length<h<.24*length and .92*h<d<1.08*h and .15*h<w<.8*h
                    and abs(c[0]-mid[0])>.28*width and abs(c[2]-mid[2])>.14*length
                    and np.max(np.linalg.norm(q[:,1:]-c[1:],axis=1))<1.09*r):break
            pt=np.linalg.solve(transforms[i],np.r_[c,1])[:3]
            found[k]=dict(node=name,point=pt.tolist(),center=c.tolist(),radius=float(r),width=float(w))
        if len(found)==4 and (not best or found["lf"]["width"]>best["lf"]["width"]):
            best=found
    return best


def wheel_only_nodes(pieces,nodes,wheels,parents):
    # Exclude only complete leaf meshes confined to wheel volumes.
    if len(wheels)!=4:return []
    roots={w["node"] for w in wheels.values() if not w.get("anchor_only")}
    matches={}
    for i,v,_ in pieces:
        parent=i
        while parent in parents and nodes[parent].get("name") not in roots:
            parent=parents[parent]
        if nodes[parent].get("name") in roots:continue
        if nodes[i].get("children"):continue
        inside=np.zeros(len(v),dtype=bool)
        for wheel in wheels.values():
            delta=v-wheel["center"]
            inside |= ((abs(delta[:,0])<.84*wheel["width"]) &
                       (np.linalg.norm(delta[:,1:],axis=1)<1.04*wheel["radius"]))
        matches[i]=matches.get(i,True) and bool(inside.all())
    from collections import Counter
    counts=Counter(n.get("name") for n in nodes)
    return [nodes[i]["name"] for i,ok in matches.items() if ok and nodes[i].get("name")
            and counts[nodes[i]["name"]]==1]


def auto_fit(doc,blob,cfg):
    """Resolve the long axis first, then confirm direction from the source."""
    from project import reversed_axles
    trial=dict(cfg)
    result=inspect_scene(doc,blob,trial,refresh=True)
    lo,hi=result["bounds"]
    if len(result["wheels"])<4 and hi[1]-lo[1]>1.1*min(hi[0]-lo[0],hi[2]-lo[2]):
        # Try orthogonal non-Y up exports. Accept measured grounded tires only.
        x,y,z,w=trial["orientation"]
        for q in ((w+x,y-z,z+y,w-x),(x-w,y+z,z-y,w+x),
                  (x-y,y+x,z+w,w-z),(x+y,y-x,z-w,w+z)):
            rotated=dict(trial,orientation=[v*2**-.5 for v in q])
            found=inspect_scene(doc,blob,rotated,refresh=True)
            if len(found["wheels"])==4 and not any(tag in found["method"] for tag in ("proportions","arch","symmetry")):
                trial,result=rotated,found
                lo,hi=result["bounds"]
                break
    if hi[0]-lo[0]>1.45*(hi[2]-lo[2]):
        x,y,z,w=trial["orientation"]
        trial["orientation"]=[v*2**-.5 for v in (x+z,y+w,z-x,w-y)]
        result=inspect_scene(doc,blob,trial,refresh=True)
    from project import wheel_corner
    consistent = len(result["wheels"])==4 and all(wheel_corner(v["node"])==k
        for k,v in result["wheels"].items())
    if reversed_axles(result["wheels"]) or (not consistent and result["backwards"]):
        x,y,z,w=trial["orientation"]
        trial["orientation"]=[z,w,-x,-y]
        result=inspect_scene(doc,blob,trial,refresh=True)
    if not recovery.compatible(result["wheels"],*map(np.asarray,result["bounds"])) or reversed_axles(result["wheels"]):return {}
    return dict(orientation=trial["orientation"],wheel_measurements=result["wheels"],
                recovery_method=result["method"],anchor_only=[k for k,w in result["wheels"].items() if w.get("anchor_only")],
                ground_planes=result["ground_planes"],uniform_fit=True,
                wheels={k:dict(node=v["node"],point=v["point"][:]) for k,v in result["wheels"].items()},
                wheel_meshes=result["wheel_meshes"])


def estimated_axles(cfg):
    return bool(cfg.get("anchor_only") and
                set(str(cfg.get("recovery_method","")).split(" + ")) & {"arch","symmetry","proportions"})


def upgrade_drawable_roots(doc,blob,cfg):
    """Promote only an untouched measured assignment when real geometry became available."""
    recovered = getattr(doc,"_recovered_wheels",{})
    old = cfg.get("wheel_measurements")
    if (not recovered or cfg.get("import_mode")=="manual" or not isinstance(old,dict)
            or set(old)!=set(recovery.CORNERS)
            or any(not isinstance(w,dict) or cfg.get("wheels",{}).get(k)!=dict(node=w.get("node"),point=w.get("point"))
                   for k,w in old.items())):
        return False
    if not cfg.get("anchor_only") and len({w["node"] for w in old.values()})==4:
        return False
    result = inspect_scene(doc,blob,dict(cfg,wheel_source="native"),refresh=True)
    wheels = result["wheels"]
    if (not recovery.compatible(wheels,*map(np.asarray,result["bounds"]))
            or len({w["node"] for w in wheels.values()})!=4 or any(w.get("anchor_only") for w in wheels.values())):
        return False
    roots = {n["name"]:n for n in doc["nodes"]}
    update = {}
    for k,w in wheels.items():
        node = roots[w["node"]]
        pivot = node.get("extras",{}).get("pivot")
        if pivot is None:
            pivot = w["point"]
        update[k] = dict(node=w["node"],point=list(pivot))
    from wheel_assembly import plan
    try:
        plan(doc,blob,dict(cfg,wheel_source="imported",anchor_only=[],wheels=update))
    except ValueError:
        return False
    cfg.update(wheels=update,anchor_only=[],wheel_measurements=wheels,recovery_method=result["method"])
    return True


def upgrade_automatic_hubs(doc,blob,cfg):
    """Refresh only untouched, reproducible estimates in the working configuration."""
    if upgrade_drawable_roots(doc,blob,cfg):
        return True
    if (not estimated_axles(cfg) or cfg.get("wheel_source")!="native" or
            cfg.get("import_mode","auto") not in ("auto","compatibility")):
        return False
    old=cfg.get("wheel_measurements",{})
    if not isinstance(old,dict) or set(old)!=set(recovery.CORNERS) or any(
            not isinstance(w,dict) or cfg.get("wheels",{}).get(k)!=dict(node=w.get("node"),point=w.get("point"))
            for k,w in old.items()):
        return False
    before=inspect_scene(doc,blob,cfg)
    if (before["method"]!=cfg["recovery_method"] or set(before["wheels"])!=set(old)
            or set(before["wheel_meshes"])!=set(cfg.get("wheel_meshes",[]))
            or set(cfg["anchor_only"])!={k for k,w in before["wheels"].items() if w.get("anchor_only")}):
        return False
    for k,w in before["wheels"].items():
        if (w["node"]!=old[k].get("node") or not isinstance(old[k].get("point"),list)
                or len(old[k]["point"])!=3 or not all(type(v) in (float,int) for v in old[k]["point"])
                or not np.allclose(w["point"],old[k]["point"],rtol=1.e-6,atol=1.e-9)):
            return False
    result=inspect_scene(doc,blob,cfg,refresh=True)
    wheels=result["wheels"]
    repaired={k for k,w in wheels.items() if w.get("source_joint")}
    if not repaired or not repaired.issubset(cfg["anchor_only"]):
        return False
    for k in repaired:
        w=wheels[k]
        cfg["wheels"][k]=dict(node=w["node"],point=w["point"][:])
        old[k]=w
    cfg.update(recovery_method=result["method"],wheel_meshes=result["wheel_meshes"])
    return True


def inspect_scene(doc,blob,cfg,*,refresh=False):
    nodes=doc["nodes"]
    transforms={}
    pieces=[]
    planes=set()
    streams=[]
    parents={}
    def walk(i,parent):
        if i in transforms:raise ValueError("Ambiguous shared node")
        n=nodes[i]
        m=compose(parent,affine(n))
        transforms[i]=np.asarray(m)
        if "mesh" in n:
            mesh=doc["meshes"][n["mesh"]]
            for prim in mesh["primitives"]:
                v=array(doc,blob,prim["attributes"]["POSITION"])
                v=v@transforms[i][:3,:3].T+transforms[i][:3,3]
                mat=doc.get("materials",[])[prim["material"]] if "material" in prim else {}
                text=" ".join(x.get("name","") for x in (n,mesh,mat)).lower()
                if i in parents:text+=" "+nodes[parents[i]].get("name","").lower()
                if mat.get("alphaMode")=="BLEND":planes.add(i)
                streams.append(prim.get("indices"))
                pieces.append((i,v,text))
        for k in n.get("children",[]):
            parents[k]=i
            walk(k,m)
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        walk(i,affine({"rotation":cfg["orientation"]}))
    if not pieces:raise ValueError("No visible vehicle surfaces in the active scene.")
    low,high,ignored=recovery.bounds(pieces,planes)
    mid=(low+high)/2
    width,height,length=high-low
    # Compare complete subtrees, so a separate rim cannot replace its own tire.
    boxes={}
    for i,v,_ in pieces:
        a,b=v.min(0),v.max(0)
        while True:
            if i in boxes:
                x,y=boxes[i]
                boxes[i]=np.minimum(x,a),np.maximum(y,b)
            else:boxes[i]=(a,b)
            if i not in parents:break
            i=parents[i]
    candidates={}
    for i,(a,b) in boxes.items():
        w,h,d=b-a
        x,y,z=(a+b)/2-mid
        if not (.09*length<h<.24*length and .92*h<d<1.08*h and .15*h<w<.8*h
                and abs(x)>.28*width and abs(z)>.14*length and y<0 and a[1]<low[1]+.09*height):continue
        k=("l" if x<0 else "r")+("f" if z<0 else "r")
        candidates.setdefault(k,[]).append((i,(a+b)/2,(d+h)/4,w))
    wheels={}
    for k,options in candidates.items():
        i,c,r,w=max(options,key=lambda o:o[2])
        while i in parents and any(t[0]==parents[i] for t in options):i=parents[i]
        name=nodes[i].get("name")
        if not name or sum(n.get("name")==name for n in nodes)!=1:continue
        if any(np.linalg.norm(c-t[1])>.25*r for t in options):continue
        pt=(np.linalg.inv(transforms[i])@np.r_[c,1])[:3]
        wheels[k]=dict(node=name,point=pt.tolist(),center=c.tolist(),radius=float(r),width=float(w))
    method="individual hubs"
    if not wheels:
        wheels=combined_tires(pieces,nodes,transforms,low,high)
        method="combined tires"
    for k in ("f","r"):
        if "l"+k in wheels and "r"+k in wheels:
            a,b=wheels["l"+k],wheels["r"+k]
            if abs(a["radius"]-b["radius"])>.08*a["radius"] or np.linalg.norm(
                np.array(a["center"])[1:]-np.array(b["center"])[1:])>.13*a["radius"]:
                wheels.clear()
                break
    markers=scene_markers(doc,transforms,low,high)
    if len(wheels)<4 and cfg.get("wheel_source","native")=="native":
        indices=(array(doc,blob,key).reshape(-1) if key is not None else np.arange(len(v))
                 for key,(_,v,_) in zip(streams,pieces))
        wheels,method=recovery.recover(pieces,indices,nodes,transforms,low,high,wheels,
            markers=markers if refresh or not estimated_axles(cfg) else None)
    seats={}
    pair=[markers.get(key) for key in ("seat_dside_f","seat_pside_f")]
    if all(pair):
        left,right=sorted((p for _,p in pair),key=lambda p:p[0])
        if (left[0]<mid[0]<right[0] and abs(left[2]-right[2])<.1*length and
                abs(left[1]-right[1])<.12*height and
                all(abs(p[0]-mid[0])<.4*width and abs(p[2]-mid[2])<.28*length and
                    low[1]+.1*height<p[1]<mid[1]+.15*height for p in (left,right))):
            seats={side:dict(position=p.tolist(),yaw=0,confidence="Automatic source joint")
                   for side,p in (("left",left),("right",right))}
    for side,sign in (("left",-1),("right",1)):
        if side in seats:continue
        clouds=[]
        for i,v,text in pieces:
            if "seat" not in text:continue
            local=v-mid
            mask=(sign*local[:,0]>.04*width)&(sign*local[:,0]<.36*width)&(abs(local[:,2])<.2*length)
            if mask.sum()>20:clouds.append(v[mask])
        if clouds:
            pts=np.concatenate(clouds)
            lo,hi=np.percentile(pts,[3,97],axis=0)
            cushion=pts[pts[:,1]<lo[1]+.38*(hi[1]-lo[1])]
            if len(cushion)>10:
                seats[side]=dict(position=np.median(cushion,axis=0).tolist(),yaw=0,confidence="Low · cushion estimate")
    if not seats and len(wheels)==4 and cfg.get("wheel_source")=="native":
        # Preview only: native occupant placement remains inherited.
        base=np.mean([w["center"] for w in wheels.values()],axis=0)
        dashboards=[v.mean(0) for _,v,text in pieces if any(h in text for h in ("dashboard","steering_wheel"))]
        z=base[2] if not dashboards else float(np.clip(np.median(dashboards,axis=0)[2]+.12*length,
                                                       mid[2]-.1*length,mid[2]+.1*length))
        for side,sign in (("left",-1),("right",1)):
            seats[side]=dict(position=[float(mid[0]+sign*.19*width),float(low[1]+.32*height),float(z)],
                             yaw=0,confidence="Estimated · body bounds, native seating retained")
    for k,w in wheels.items():
        spec=cfg.get("wheels",{}).get(k,{})
        if spec.get("node")==w["node"]:
            idx=next(i for i,node in enumerate(nodes) if node.get("name")==w["node"])
            w["anchor"]=(transforms[idx]@np.r_[spec["point"],1])[:3].tolist()
    votes=set()
    for i,v,text in pieces:
        z=v[:,2]-mid[2]
        if z.min()<0<z.max():continue
        if "steering_wheel" in text and abs(z.mean())>.07*length:
            votes.add(bool(z.mean()>0))
        if abs(z.mean())<.18*length:continue
        if re.search(r"tail[ _-]?light|rear[ _-]?light|exhaust|trunk",text):votes.add(bool(z.mean()<0))
        if re.search(r"head[ _-]?light|front[ _-]?light|bonnet|steering[ _-]?wheel",text):votes.add(bool(z.mean()>0))
    if not votes and ignored and len(wheels)==4:
        # A low nose and set-back cabin are two separate directional cues.
        cloud=np.vstack([v for i,v,_ in pieces if i not in ignored])
        roof=cloud[cloud[:,1]>high[1]-.12*height,2]
        ends=[cloud[(cloud[:,2]-mid[2])*side>.39*length,1] for side in (-1,1)]
        if len(roof) and all(len(end) for end in ends):
            bias=np.median(roof)-mid[2]
            slope=ends[0].max()-ends[1].max()
            if abs(bias)>.07*length and abs(slope)>.09*height and bias*slope<0:
                votes.add(bool(slope>0))
    return dict(method=method,ground_planes=ignored,backwards=votes=={True},wheel_meshes=wheel_only_nodes(pieces,nodes,wheels,parents),matrices={nodes[i].get("name"):m for i,m in transforms.items()},bounds=[low.tolist(),high.tolist()],wheels=wheels,seats=seats,
                seat_markers={k:p.tolist() for k,(_,p) in markers.items() if k.startswith("seat_")})



def occupant_units(report):
    """Estimate source units per metre offline, without moving the seat base."""
    width,height,length=np.ptp(report["bounds"],axis=0)
    # Body proportions and tire envelopes vote independently. Ignore a
    # missing wheel or a bad mesh extent rather than using raw scene units.
    sizes=[width/2.,height/1.5,length/4.6]
    radii=[w["radius"] for w in report["wheels"].values() if w.get("radius",0)>0]
    if radii:
        sizes.append(np.median(radii)/.35)
    valid=[d for d in sizes if np.isfinite(d) and d>0]
    return float(np.median(valid)) if valid else 1.


def guide_frame(cfg,report,source_bounds=None):
    rot=np.asarray(affine({"rotation":cfg["orientation"]}))[:3,:3]
    if source_bounds is None:
        low,high=np.asarray(report["bounds"])
        mid=(low+high)/2
    else:
        # The source viewport centers the unrotated scene, including
        # any geometry omitted from the fitted vehicle bounds.
        low,high=np.asarray(source_bounds)
        mid=((low+high)/2)@rot.T
    return mid,rot*(3.1/max(max(high-low),1e-8))


def guides(doc,blob,cfg,report=None,*,occupants=True,frame=None,units=None,occupant_sides=None,corner=None):
    from itertools import product
    report=report or inspect_scene(doc,blob,cfg)
    for k,w in report["wheels"].items():
        spec=cfg["wheels"].get(k,{})
        if spec.get("node") in report["matrices"]:
            w["anchor"]=(report["matrices"][spec["node"]]@np.r_[spec["point"],1])[:3]
    low,high=np.asarray(report["bounds"])
    mid,basis=guide_frame(cfg,report) if frame is None else frame
    lines=[]
    def line(a,b,color=(.25,.84,.83)):
        lines.append((color,(np.asarray(a)-mid)@basis,(np.asarray(b)-mid)@basis))
    for vertex in (product([0,1],repeat=3) if corner is None else ()):
        a=np.where(vertex,high,low)
        for i,k in enumerate(vertex):
            if k:continue
            b=a.copy()
            b[i]=high[i]
            line(a,b,(.36,.44,.55))
    wheels=report["wheels"]
    for k,w in wheels.items():
        if corner is not None and corner in wheels and k!=corner:continue
        c=np.asarray(w.get("anchor",w["center"]))
        if corner is None and k.startswith("l") and "r"+k[1] in wheels:line(c,wheels["r"+k[1]].get("anchor",wheels["r"+k[1]]["center"]))
        for x in (-w["width"]/2,w["width"]/2):
            ring=[c+[x,w["radius"]*np.cos(t),w["radius"]*np.sin(t)] for t in np.linspace(0,2*np.pi,41)]
            for a,b in zip(ring,ring[1:]):line(a,b)
    if not occupants:return lines
    if units is None:units=occupant_units(report)
    for side,seat in cfg.get("seat_preview",{}).items():
        if occupant_sides is not None and side not in occupant_sides:continue
        base=np.asarray(seat["position"])
        angle=np.deg2rad(seat.get("yaw",0))
        turn=np.array([[np.cos(angle),0,np.sin(angle)],[0,1,0],[-np.sin(angle),0,np.cos(angle)]])
        def segment(a,b):
            line(base+units*(turn@a),base+units*(turn@b),OCCUPANT_COLOR)
        hip=[0,.07,0]
        neck=[0,.62,.08]
        segment(hip,neck)
        segment(neck,[0,.86,.06])
        for s in (-1,1):
            segment(hip,[s*.12,.11,-.39])
            segment([s*.12,.11,-.39],[s*.12,-.16,-.64])
            segment(neck,[s*.2,.54,.07])
            segment([s*.2,.54,.07],[s*.23,.31,-.12])
            segment([s*.23,.31,-.12],[s*.17,.46,-.38])
    return lines
