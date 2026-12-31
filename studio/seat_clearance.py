"""Local shape checks in metres. Not an entry animation or collision simulation."""
from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class Check:
    name: str
    gap: float
    origin: np.ndarray
    hit: np.ndarray


def _intersection(triangles, origin, axis, sign):
    """First triangle pierced by this half line. Test both windings."""
    i,j=(axis+1)%3,(axis+2)%3
    x,y=origin[i],origin[j]
    subset=np.flatnonzero((triangles[:,:,i].min(1)<=x)&(triangles[:,:,i].max(1)>=x)&
                          (triangles[:,:,j].min(1)<=y)&(triangles[:,:,j].max(1)>=y))
    if not len(subset):return np.inf
    a,b,c=triangles[subset].transpose(1,0,2)
    u,v=b-a,c-a
    det=u[:,i]*v[:,j]-u[:,j]*v[:,i]
    inv=np.divide(1.,det,out=np.zeros_like(det),where=abs(det)>1.e-11)
    first=((x-a[:,i])*v[:,j]-(y-a[:,j])*v[:,i])*inv
    second=((y-a[:,j])*u[:,i]-(x-a[:,i])*u[:,j])*inv
    d=(a[:,axis]-origin[axis]+first*u[:,axis]+second*v[:,axis])*sign
    ok=(inv!=0)&(first>=-1.e-5)&(second>=-1.e-5)&(first+second<=1.00001)&(d>=0.)
    return d[ok].min(initial=np.inf)


def _probes(joints,size,width):
    head=joints["SKEL_Head"]
    yield "Headroom",head,1,1,.115*size
    for side,sign in (("L",-1),("R",1)):
        key="SKEL_"+side+"_"
        shoulder=joints[key+"UpperArm"]
        knee=joints[key+"Calf"]
        shin=.5*(knee+joints[key+"Foot"])
        yield "Head",head,0,sign,.082*size
        yield "Shoulders",shoulder,0,sign,.063*width
        yield "Knees",knee,2,-1,.063*width
        yield "Knees",knee,1,1,.063*width
        yield "Lower legs",shin,2,-1,.052*width
        yield "Lower legs",shin,0,sign,.052*width


def door_group(doc,keys,side,cfg):
    """Follow the source hierarchy, with explicit component choices first."""
    from articulation import role_name
    role="door_"+side.removeprefix("rear_")+("_rear" if side.startswith("rear") else "")
    match=cfg.get("articulation",{}).get("parts",{}).get(role)
    nodes=doc.get("nodes",[])
    parents={child:k for k,n in enumerate(nodes) for child in n.get("children",())}
    indices=set()
    for i,pair in enumerate(keys):
        if not pair:continue
        k=pair[0]
        seen=set()
        while k is not None and k not in seen and 0<=k<len(nodes):
            seen.add(k)
            name=nodes[k].get("name","")
            if (name==match if match else role_name(name)==role):
                indices.add(i)
                break
            k=parents.get(k)
    return indices


def inspect(parts,mid,basis,units,pose,side,doors=()):
    """Bounded working set, including dense scenes. No per-frame mesh queries."""
    points={k:v/units for k,v in pose.joints.items()}
    height=np.linalg.norm((pose.crown-pose.joints["SKEL_Head"])/units)/.115
    width=np.linalg.norm(points["SKEL_L_UpperArm"]-points["SKEL_R_UpperArm"])/.374
    probes=list(_probes(points,height,np.clip(width,.65,1.5)))
    inverse=np.linalg.inv(basis)/units
    centre=mid/units
    hip=points["SKEL_Pelvis"]
    outward=-1 if side.endswith("left") else 1
    # Use the upper and lower edges independently. A sloping window
    # commonly puts the roof well inboard of the sill. Only accept hits
    # near a measured edge and never intersect the opening panel itself.
    edges=[]
    for i in doors:
        group=parts[i][2]@inverse+centre
        strip=group[(abs(group[:,2]-hip[2])<.13)&((group[:,0]-hip[0])*outward>0)]
        if len(strip):edges.append(strip)
    entry_start=len(probes)
    levels={}
    if edges:
        edge=np.concatenate(edges)
        low,high=edge[:,1].min(),edge[:,1].max()
        if high-low>.55:
            for sign,y in ((1,high),(-1,low)):
                band=edge[abs(edge[:,1]-y)<.09]
                depth=(band[:,0]-hip[0])*outward
                inside,outside=np.percentile(depth,(5,85))
                levels[sign]=y
                for dist in np.linspace(max(.04,inside-.07),outside,5):
                    point=hip+np.array((dist*outward,.155,0.))
                    probes.append(("Entry",point,1,sign,0.))
    distances=np.full(len(probes),np.inf)
    for index,(_,_,v,_,indices) in enumerate(parts):
        if not len(v) or not indices.size:continue
        world=v@inverse+centre
        lo,hi=world.min(0),world.max(0)
        test=[]
        for i,(_,origin,axis,sign,radius) in enumerate(probes):
            if i>=entry_start and index in doors:continue
            a,b=(axis+1)%3,(axis+2)%3
            if (lo[a]<=origin[a]<=hi[a] and lo[b]<=origin[b]<=hi[b]
                    and (hi[axis] if sign>0 else lo[axis])*sign>=origin[axis]*sign
                    and (lo[axis] if sign>0 else hi[axis])*sign-origin[axis]*sign<min(.85 if i>=entry_start else .65,distances[i])):
                test.append(i)
        if not test:continue
        faces=indices.reshape(-1,3)
        for start in range(0,len(faces),16384):
            tri=world[faces[start:start+16384]]
            for i in test:
                _,origin,axis,sign,_=probes[i]
                distances[i]=min(distances[i],_intersection(tri,origin,axis,sign))
    result={}
    for (name,origin,axis,sign,radius),distance in zip(probes,distances):
        if name=="Entry" or distance>.65:continue
        gap=distance-radius
        if name in result and result[name].gap<gap:continue
        unit=np.eye(3)[axis]*sign
        result[name]=Check(name,gap,(origin+unit*radius)*units,(origin+unit*distance)*units)
    frame={}
    for i in range(entry_start,len(probes)):
        _,p,_,sign,_=probes[i]
        distance=distances[i]
        if not (.05<distance<.85):continue
        point=p+np.array((0.,distance*sign,0.))
        if abs(point[1]-levels[sign])>.12:continue
        if sign not in frame or distance<frame[sign][0]:
            frame[sign]=(distance,point)
    if len(frame)==2:
        upper,lower=frame[1][1],frame[-1][1]
        height=upper[1]-lower[1]
        if height>.6:
            space=upper[1]-pose.crown[1]/units[1]
            result["Opening"]=Check("Opening",height,lower*units,upper*units)
            result["Entry"]=Check("Entry",space,(upper-[0.,space,0.])*units,upper*units)
    return result
