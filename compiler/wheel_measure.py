"""Shared source-space hub evidence for wheel fitting and reconstruction."""
import numpy as np

CORNERS=("lf","rf","lr","rr")


def bounds(pieces, transparent):
    spans=[(v.min(0),v.max(0)) for _,v,_ in pieces]
    lo=np.min([a for a,b in spans],0)
    hi=np.max([b for a,b in spans],0)
    size=hi-lo
    keep=[]
    ignored=[]
    for (i,v,_),(a,b) in zip(pieces,spans):
        d=b-a
        if (i in transparent and len(v)<=8 and d[1]<.002*size[1] and
            abs(a[1]-lo[1])<.025*size[1] and d[0]>.8*size[0] and d[2]>.8*size[2]):
            ignored.append(i)
        else:
            keep.append((a,b))
    if ignored and keep:
        return np.min([a for a,b in keep],0),np.max([b for a,b in keep],0),ignored
    return lo,hi,[]


def circular(v,low,high):
    if len(v)<12:return None
    a,b=v.min(0),v.max(0)
    width,height,length=high-low
    w,h,d=b-a
    c=(a+b)/2
    x,y,z=c-(low+high)/2
    if not (.08*length<h<.26*length and .88*h<d<1.12*h and .05*h<w<.92*h
            and abs(x)>.23*width and abs(z)>.14*length and y<0
            and a[1]<low[1]+.1*height):return None
    r=(d+h)/4
    section=v[:,1:]-c[1:]
    rho=np.linalg.norm(section,axis=1)
    if rho.max()>1.1*r:return None
    ring=section[rho>.85*r]
    if len(ring)<8:return None
    bins=np.floor(np.arctan2(ring[:,0],ring[:,1])*6/np.pi).astype(int)%12
    if len(set(bins))<8:return None
    return ("l" if x<0 else "r")+("f" if z<0 else "r"),c,r,w


def compatible(wheels,low,high):
    if set(wheels)!=set(CORNERS):return False
    width,height,length=high-low
    pts=np.array([wheels[k]["center"] for k in CORNERS])
    radii=np.array([wheels[k]["radius"] for k in CORNERS])
    if not np.isfinite(pts).all() or not (radii>0).all():return False
    track=pts[[1,3],0]-pts[[0,2],0]
    base=pts[2:,2]-pts[:2,2]
    return bool((track>.46*width).all() and (track<1.08*width).all() and
                (base>.35*length).all() and (base<.88*length).all() and
                np.ptp(track)<.2*width and np.ptp(base)<.1*length and
                np.ptp(pts[:,1]-radii)<.12*height and
                (radii>.035*length).all() and (radii<.14*length).all())


def joint_hubs(partial, markers, nodes, matrices, low, high):
    """Fill absent visuals only with corroborated source pivots. Never synthesize a tire."""
    out = dict(partial)
    mid = (low+high)*.5
    width, height, length = high-low
    names = [node.get("name") for node in nodes]
    for k in CORNERS:
        if k in out:
            continue
        wheel, hub = markers.get("wheel_"+k), markers.get("hub_"+k)
        if wheel is None or hub is None:
            return None
        i,c = wheel
        transform = matrices[i]
        if (not names[i] or names.count(names[i]) != 1 or
                abs(np.linalg.det(transform[:3,:3])) <= 1.e-18):
            return None
        dims = nodes[i].get("extras",{}).get("discDimensions")
        if dims is not None:
            # Physics box is X width, Y length, Z height before glTF axis conversion.
            try:
                box = np.asarray(dims,float)
            except (TypeError, ValueError):
                return None
            if box.shape != (3,) or not np.isfinite(box).all() or min(box) <= 0:
                return None
            w,h,d = box[[0,2,1]]*np.linalg.norm(transform[:3,:3],axis=0)
            if abs(d-h) > .12*h:
                return None
            radius = .5*h
        else:
            # Geometry on another wheel must independently support the inferred radius.
            mate = partial.get(("r" if k[0]=="l" else "l")+k[1]) or partial.get(k[0]+("r" if k[1]=="f" else "f"))
            if not mate and len(partial)==1 and all("hub_"+c in markers and "wheel_"+c in markers for c in CORNERS):
                # A single real wheel and four corroborated stations also
                # establish the diagonal. The axle checks below still apply.
                mate = next(iter(partial.values()))
            if not mate:
                return None
            radius,w = mate["radius"],mate["width"]
        if not (.1*radius < w < 1.84*radius and
                np.linalg.norm(hub[1]-c) < .1*radius and
                abs(c[1]-radius-low[1]) < .15*radius and
                (c[0]-mid[0])*(-1 if k[0]=="l" else 1) > .2*width and
                (c[2]-mid[2])*(-1 if k[1]=="f" else 1) > .13*length):
            return None
        local = np.linalg.solve(transform,np.r_[c,1])[:3]
        out[k] = dict(node=names[i],point=local.tolist(),center=c.tolist(),
                      radius=float(radius),width=float(w),anchor_only=True,source_joint=True)
    for end in ("f","r"):
        a,b = out["l"+end],out["r"+end]
        if (abs(a["radius"]-b["radius"]) > .08*a["radius"] or
                np.linalg.norm(np.subtract(a["center"],b["center"])[1:]) > .13*a["radius"]):
            return None
    return out if compatible(out,low,high) else None


def wheel_clusters(v,low,high):
    """Split a merged drawable by the four possible wheel regions."""
    width,_,length=high-low
    mid=(low+high)/2
    for side in (-1,1):
        for end in (-1,1):
            yield v[((v[:,0]-mid[0])*side>.22*width)&((v[:,2]-mid[2])*end>.13*length)]
