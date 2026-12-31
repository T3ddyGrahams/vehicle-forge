"""Optional comparison guides, in fitted vehicle metres until the viewport boundary."""
from dataclasses import dataclass
import math
import re
import numpy as np
from occupant_fit import AXES


NATIVE=(.30,.94,.82)
SUBJECT=(1.,.72,.23)
WARNING=(1.,.31,.27)
GRID=(.35,.61,.92)
HALF=(.42,.51,.61)
GROUPS={
    "clean":"No guides",
    "donor":"Donor points",
    "shell":"Body and donor bounds",
    "collision":"Collision hulls",
    "outside":"Unsupported geometry",
    "damage":"Deformation cells",
    "wheels":"Wheel centres and arches",
    "steer":"Steering clearance",
    "suspension":"Suspension and bump travel",
    "seats":"Occupants and steering",
    "doors":"Doors and hinges",
    "lids":"Hood and rear opening",
    "glass":"Glass and window guides",
    "lights":"Lamps and beam directions",
    "trim":"Plates, mirrors and exhaust",
}
EXPLANATIONS={
    "clean":"Drag to orbit. Scroll to zoom. Select a surface to highlight it.",
    "donor":"Blue ticks mark sampled vertices of the donor’s base body. No donor materials are shown.",
    "shell":"Amber is the imported shell. Blue is the original donor envelope.",
    "collision":"Outlines show fitted convex hulls along their principal views. Boxes mark other native shapes.",
    "outside":"Red crosses mark samples farther than 30 mm from their deformation cells.",
    "damage":"Connected corners show the fitted deformation lattice. Rigid owners have no flexible cells.",
    "wheels":"Amber rings at source centres. Teal at fitted outer tyre edges.",
    "steer":"Move the slider to inspect the front tyre sweep at the selected steering lock.",
    "suspension":"The slider tests vertical clearance in mm. It is an inspection offset. Actual damper travel depends on physics.",
    "seats":"Amber crosses are source positions. Green crosses are fitted native seats and the steering hub.",
    "doors":"Green indicates fitted door pivots. The angle illustrates sweep about the hinge, including rear doors.",
    "lids":"Check opening clearance at a sample angle. The game controls final travel and stops.",
    "glass":"Green marks a native glass record. Blue lines indicate a window mover. Red indicates unassigned glass.",
    "lights":"Green rays show the native beam direction. Red marks missing lamp controllers.",
    "trim":"Compare original source anchors with the fitted native plate, mirror and exhaust sockets.",
}
ADJUST={"suspension":(-120,120,0,"mm"),"steer":(-100,100,0,"%"),
        "doors":(0,90,35,"degrees"),"lids":(0,100,35,"degrees")}


def silhouette(pts, first, second):
    """Monotone chain along two axes. Keep the corresponding original 3D vertices."""
    values={(p[first],p[second]):p for p in pts}
    keys=sorted(values)
    def half(seq):
        chain=[]
        for c in seq:
            while len(chain)>=2:
                a,b=chain[-2:]
                if (b[0]-a[0])*(c[1]-a[1])>(b[1]-a[1])*(c[0]-a[0]):
                    break
                chain.pop()
            chain.append(c)
        return chain[:-1]
    return [values[k] for k in half(keys)+half(reversed(keys))]


def box(bound):
    return np.array([[x,y,z] for z in (bound[0][2],bound[1][2])
                     for y in (bound[0][1],bound[1][1]) for x in (bound[0][0],bound[1][0])])


def opening_axis(role, forward=None):
    """Native axes for both inspection cages and the current mesh preview."""
    if role.startswith("door_"):
        return 2, -1. if "left" in role else 1.
    if forward is None:
        forward = role=="hood"
    return 0, 1. if forward else -1.


def rotation(axis,radians):
    c,s=math.cos(radians),math.sin(radians)
    if axis==2:
        return np.array([[c,-s,0],[s,c,0],[0,0,1]])
    return np.array([[1,0,0],[0,c,-s],[0,s,c]])


@dataclass
class Scene:
    parts: object
    frame: list
    keys: list
    cfg: dict
    radius: dict
    steering: float
    donor: tuple = ()

    def normalized(self, xyz):
        low,high=self.frame
        return (np.asarray(xyz)@AXES-(low+high)*.5)*(3.1/max(max(high-low),1.e-8))


def imported(source):
    """Use the source preview including shared wheel meshes, regardless of the fit mode."""
    from viewport import preview_config, scene
    cfg=preview_config(source.config,0)
    frame,keys=[],[]
    parts,_=scene(source.doc,source.data,cfg,0,frame=frame,keys=keys)
    return Scene(parts,frame,keys,cfg,{},None)


def stock_points(fragment,scene):
    """A bounded sample of actual base vertices, not a reconstruction from the fit."""
    from donor_deformation import rigid_samples
    from donor_capabilities import DATA_ERRORS
    try:
        sections=[pts for _,pts,_ in rigid_samples(fragment,0) if len(pts)]
    except DATA_ERRORS:
        # Some native layouts have no readable rigid subset. Bounds and all
        # other guides remain available, but a point view must not be offered.
        return ()
    if not sections:
        return ()
    points=np.vstack(sections)
    if not np.isfinite(points).all():
        return ()
    # Bound the CPU cost of drawing the auxiliary markers even on dense tiers.
    if len(points)>4096:
        points=points[np.linspace(0,len(points)-1,4096,dtype=int)]
    pts=scene.normalized(points)
    # A short stroke at each measured vertex in normalized viewport space.
    # Do not infer a body or put triangles between unrelated native sections.
    ticks=np.array([.0035,.0035,0.])
    return tuple((GRID,a,b) for a,b in zip(pts-ticks,pts+ticks))


def fitted(comparison, key):
    """Decode only for a requested preview. Do not persist alternative donor files."""
    from donor_probe import stock_tiers
    from viewport import scene
    from drive_profiles import choice
    index=comparison.index
    index.check()
    match=comparison.inspect(key)
    if match.blocked or not match.measured:
        raise ValueError(match.summary)
    s=comparison.source
    row=comparison.rows[key]
    cfg=dict(s.config,donor=key)
    _,fragment,ref=next(stock_tiers(index.archive,key))
    frame,keys=[],[]
    parts,_=scene(s.doc,s.data,cfg,1,frame=frame,keys=keys,reference=ref)
    # Use measured fitted tyre geometry when it replaces the native tyre.
    radii={}
    for corner,original in row["wheels"].items():
        radius=original.get("wheel_radius")
        width=original.get("wheel_width")
        if s.facts["wheelMode"]=="imported":
            src=s.facts["wheels"][corner]
            lateral_scale=match.differences["scale"][0]
            if "wheel_radius" in src and "wheel_width" in src:
                radius=src["wheel_radius"]*lateral_scale
                width=src["wheel_width"]*lateral_scale
        if radius and width:
            radii[corner]=(radius,width)
    fit=s.project["fit"]
    drive=comparison.rows.get(choice(fit,key),row).get("drive",{})
    steering=fit.get("handling_overrides",{}).get("fSteeringLock",drive.get("steering"))
    result=Scene(parts,frame,keys,cfg,radii,steering)
    result.donor=stock_points(fragment,result)
    index.check()
    return result


def lines(source,row,match,scene,layer,travel=0,*,only=None):
    """Return regular View.lines triples, with the same axes and normalization as View.parts."""
    if layer=="clean":
        return []
    if layer=="donor":
        return list(scene.donor)
    d=match.details
    a=source.facts
    scale=np.array(match.differences["scale"])
    shift=np.array(match.differences["shift"])
    def place(x):
        return np.asarray(x)*scale+shift
    strokes=[]
    def add(a,b,color=NATIVE):
        strokes.append((color,a,b))
    def ring(coords,color):
        if len(coords)>1:
            for i,p in enumerate(coords):
                add(coords[i-1],p,color)
    def cross(p,color=NATIVE,r=.047):
        p=np.asarray(p)
        for axis in np.eye(3):
            add(p-axis*r,p+axis*r,color)
    def pair(src,target):
        if src is not None:
            cross(place(src),SUBJECT if target is not None else WARNING,.038)
        if target is not None:
            cross(target)
            if src is not None:
                add(place(src),target,HALF)
    def cage(c,color=NATIVE):
        for i in range(8):
            for bit in (1,2,4):
                if not i&bit:
                    add(c[i],c[i+bit],color)
    def circle(p,r,color,angle=0):
        t=np.linspace(0,math.tau,37)[:-1]
        coords=np.array([np.zeros_like(t),r*np.sin(t),r*np.cos(t)])
        ring((rotation(2,angle)@coords).T+p,color)
    if layer=="shell":
        cage(box(row["bounds"]),GRID)
        cage(place(box(a["bodyBounds"])),SUBJECT)
    elif layer in ("damage","outside"):
        if layer=="damage":
            points=d["grid"]["points"]
            for i,j in d["grid"]["edges"]:
                add(points[i],points[j],GRID)
        for p in d["outside"]:
            cross(p,WARNING,.025)
    elif layer=="collision":
        for shape in d["shapes"]:
            if only and only!=shape["joint"]:
                continue
            if len(shape["hull"])>=3:
                for i in range(3):
                    ring(silhouette(shape["hull"],i,(i+1)%3),NATIVE)
            else:
                cage(shape["corners"],GRID)
    elif layer in ("wheels","steer","suspension"):
        for key,(radius,width) in scene.radius.items():
            w=row["wheels"][key]
            p=np.asarray(w["centre"])
            src=a["wheels"][key]
            angle=0.
            direction=-1. if key.startswith("l") else 1.
            if layer=="wheels":
                pair(src["centre"],p)
                if src.get("wheel_radius"):
                    circle(place(src["centre"]),src["wheel_radius"]*scale[2],SUBJECT)
            elif layer=="steer":
                if "wheel_turn_"+key not in row["joints"] or scene.steering is None:
                    continue
                angle=travel*.01*scene.steering
                circle(p,radius,HALF)
            else:
                members={k:np.asarray(pt) for k,pt in d["mounts"].items()
                         if k.endswith("_"+key) and k.startswith(("spring_", "shock_", "suspension"))}
                for name,pt in members.items():
                    cross(pt,GRID,.027)
                    peer=name.replace("lookat","target")
                    if "lookat" in name:
                        peer=peer.replace("_female_", "_male_") if "_female_" in peer else peer.replace("_male_","_female_")
                        if peer in members:
                            add(pt,members[peer],GRID)
                cross(p,HALF)
                add(p,p+[0,0,travel*.001])
                p=p+[0,0,travel*.001]
            offset=rotation(2,angle)[:,0]*width*.5
            circle(p+direction*offset,radius,NATIVE,angle)
            if layer!="wheels":
                circle(p-direction*offset,radius,NATIVE,angle)
                for vector in ([0,0,1.],[0,0,-1.],[0,1.,0],[0,-1.,0]):
                    centre=p+rotation(2,angle)@vector*radius
                    add(centre-offset,centre+offset)
    elif layer=="seats":
        for key,target in d["seats"].items():
            pair(a["seats"].get(key),target)
        pair(a["steering"],d["steering"])
    elif layer in ("doors","lids"):
        for role,src in a["panels"].items():
            door=role.startswith("door_")
            if role not in ("hood","trunk") and not door:
                continue
            if (layer=="doors")!=door:
                continue
            pivot=d["panels"].get(role)
            pair(src,pivot)
            c=place(box(a["panelBoxes"][role]))
            if pivot is None:
                cage(c,WARNING)
                continue
            axis,sign=opening_axis(role,c[:,1].mean()>pivot[1])
            hinge=np.eye(3)[axis]
            add(pivot-hinge*.24,pivot+hinge*.24,GRID)
            def opened(degrees):
                return (c-pivot) @ rotation(axis,math.radians(sign*degrees)).T+pivot
            cage(opened(travel))
            if travel:
                index=int(np.argmax(np.linalg.norm((c-pivot)*(1-hinge),axis=1)))
                prev=c[index]
                for degrees in np.linspace(0,travel,12)[1:]:
                    nxt=opened(degrees)[index]
                    add(prev,nxt,SUBJECT)
                    prev=nxt
    elif layer=="glass":
        for role,position in a["windows"].items():
            c=place(box(a["panelBoxes"][role]))
            native=row["windows"].get(role,{})
            active=role in d["panes"]
            cage(c,NATIVE if active else WARNING)
            if native.get("mover") and active:
                top=place(position)
                add(top,top-[0,0,np.ptp(c[:,2])],GRID)
            pair(position,d["paneOwners"].get(role))
    elif layer=="lights":
        lamps=d["lights"]
        for key,points in a["lights"].items():
            pair(np.mean(points,axis=0),lamps["positions"].get(key))
        for pt in lamps["positions"].values():
            cross(pt)
        for beam in lamps["beams"]:
            point=np.asarray(beam["point"])
            add(point,point+np.asarray(beam["direction"])*row["dimensions"]["length"]*.4)
        for key in d["inactive"]:
            if key in row["lights"]:
                cross(lamps["positions"].get(key,row["lights"][key]),WARNING,.08)
    elif layer=="trim":
        source_points={**a["exhausts"],**a["plates"]}
        for key,value in d["mounts"].items():
            if re.fullmatch("plate_[fr]|exhaust(?:_[0-9]+)?|mirror_[lr]",key):
                pair(source_points.pop(key,None),value)
        for p in source_points.values():
            cross(place(p),SUBJECT)
    if not strokes:
        return []
    coords=scene.normalized([[start,end] for _,start,end in strokes])
    if not np.isfinite(coords).all():
        raise ValueError("Invalid guide position")
    return [(v[0],x,y) for v,(x,y) in zip(strokes,coords)]
