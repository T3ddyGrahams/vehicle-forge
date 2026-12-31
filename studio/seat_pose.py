"""Preview-only articulation in the compiler's oriented seat frame (+Y up, -Z forward)."""
from dataclasses import dataclass

import numpy as np

from mannequin_mesh import DEFAULT_HEIGHT, EYE_OFFSET, CROWN_OFFSET


@dataclass(frozen=True)
class Body:
    height: float = DEFAULT_HEIGHT
    width: float = 1.
    recline: float = 14.
    grip: float = 17.
    pedal: str = "accelerator"


@dataclass(frozen=True)
class Rim:
    centre: np.ndarray
    axis: np.ndarray
    radius: float                 # metres, independent of the source scale
    measured: bool = True


@dataclass
class Pose:
    joints: dict
    eye: np.ndarray
    crown: np.ndarray
    yaw: float
    driver: bool
    contact: dict
    reach: dict
    origin: str


def _unit(a):
    return a/max(1.e-10,np.linalg.norm(a))


def facing(degrees):
    a=np.deg2rad(degrees)
    c,s=np.cos(a),np.sin(a)
    return np.array(((c,0,s),(0,1,0),(-s,0,c)))


def _chain(a, target, bend, upper, lower):
    """Two rigid segments. Too-distant goals must produce a visible reach gap."""
    extent=target-a
    distance=np.linalg.norm(extent)
    axis=extent/distance if distance>1.e-7 else np.array((0.,0.,-1.))
    amount=np.clip(distance,abs(upper-lower)+.0001,upper+lower-.0001)
    along=(upper*upper-lower*lower+amount*amount)/(2*amount)
    height=np.sqrt(max(0.,upper*upper-along*along))
    off=bend-axis*(axis@bend)
    if off@off<1.e-9:
        off=np.cross(axis,np.eye(3)[np.argmin(np.abs(axis))])
    return a+axis*along+_unit(off)*height,a+axis*amount


def rim_frame(rim):
    normal=_unit(np.asarray(rim.axis,float))
    up=np.array([0.,1.,0.])
    if abs(normal[1])>.97:
        up=np.array([0.,0.,-1.])
    right=_unit(np.cross(up,normal))
    if right[0]<0:right=-right
    top=_unit(np.cross(normal,right))
    if top[1]<0:top=-top
    return right,top


def seated(position,yaw,units,body,*,driver=False,rear=False,rim=None,pedals=None,
           reference=None,origin="Estimated"):
    """Pose a generic articulated mannequin or follow a local reference verbatim.

    All limb lengths and reach tests use metres. Positions returned to the
    editor use source units. No body dimensions are stored in the vehicle.
    """
    axes=facing(yaw)
    right,up,back=axes.T
    units=np.broadcast_to(np.asarray(units,float),(3,))
    base=np.asarray(position,float)/units
    ref={name:np.asarray(p,float) for name,p in (reference or {}).items()
         if name.startswith("SKEL_") and p is not None}
    # A two-marker capture is a useful trace, but not a full body measurement.
    recorded=all(k in ref for k in ("SKEL_Head","SKEL_Pelvis","SKEL_Neck_1")) and all(
        "SKEL_"+side+"_"+part in ref for side in "LR"
        for part in ("UpperArm","Forearm","Hand","Thigh","Calf","Foot"))
    if recorded:body=Body()
    scale=body.height/DEFAULT_HEIGHT
    width=body.width*scale
    a=np.radians(body.recline)
    spine=up*np.cos(a)+back*np.sin(a)
    pelvis=base+up*.069*scale
    neck=pelvis+spine*.514*scale
    head=neck+(.145*up-.049*back)*scale
    joints={"SKEL_Pelvis":pelvis,"SKEL_Neck_1":neck,"SKEL_Head":head,
            "SKEL_Spine0":pelvis+.085*scale*spine,
            "SKEL_Spine1":pelvis+.19*scale*spine,
            "SKEL_Spine2":pelvis+.312*scale*spine,
            "SKEL_Spine3":pelvis+.422*scale*spine}
    goals={}
    reach={}
    if driver:
        if rim is None:
            rim=Rim((base+(.363*up-.396*back)*scale)*units,back,.175,False)
        across,vertical=rim_frame(rim)
        grip=np.radians(body.grip)
    for sign,side in ((-1,"L"),(1,"R")):
        name="SKEL_"+side+"_"
        lateral=right*sign
        shoulder=pelvis+.435*scale*spine+.187*lateral*width
        if driver:
            target=rim.centre/units+rim.radius*(across*sign*np.cos(grip)+vertical*np.sin(grip))
            goals[side]=target
            hand_axis=_unit(target-(shoulder-up*.11*scale))
            wrist=target-hand_axis*.076*scale
        else:
            wrist=pelvis-.286*back*scale+.12*up*scale+.139*lateral*width
        elbow,wrist=_chain(shoulder,wrist,-up+.38*lateral+.12*back,.298*scale,.261*scale)
        joints[name+"UpperArm"]=shoulder
        joints[name+"Forearm"]=elbow
        joints[name+"Hand"]=wrist
        if driver:
            joints[name+"Grip"]=wrist+hand_axis*.076*scale
        hip=pelvis+.093*lateral*width
        bend=(.46 if rear else .605)
        ankle=base+(.128*lateral*width-(.184 if rear else .19)*up*scale-bend*scale*back)
        shoe=scale*(-.154*back-.041*up)
        if driver and sign==1 and body.pedal!="rest":
            # A pedal joint locates the hinge, not the foot pad. Approximate
            # contact below it and expose that distinction in the inspector.
            shoe=scale*(-.135*back+.084*up)
            for pedal,x in (("accelerator",.129),("brake",-.006)):
                hinge=(pedals or {}).get(pedal)
                pad=base+scale*(x*right-.123*up-.746*back)
                if hinge is not None:
                    pivot=hinge/units
                    pad=pivot+np.array((0.,-.23,.094))
                goals[pedal]=pad
            ankle=goals[body.pedal]-shoe
        knee,ankle=_chain(hip,ankle,up+.065*lateral-.16*back,.416*scale,.421*scale)
        joints[name+"Thigh"]=hip
        joints[name+"Calf"]=knee
        joints[name+"Foot"]=ankle
        joints[name+"Toe0"]=ankle+shoe
    if recorded:
        joints={k:v/units for k,v in ref.items()}
        for side in "LR":
            if driver:
                prefix="SKEL_"+side+"_"
                wrist=joints[prefix+"Hand"]
                joints[prefix+"Grip"]=wrist+.076*_unit(wrist-joints[prefix+"Forearm"])
        head=joints["SKEL_Head"]
    if driver:
        for side in "LR":
            reach[side]=float(np.linalg.norm(joints["SKEL_"+side+"_Grip"]-goals[side]))
        if body.pedal in goals and "SKEL_R_Toe0" in joints:
            reach["foot"]=float(np.linalg.norm(joints["SKEL_R_Toe0"]-goals[body.pedal]))
    return Pose({k:v*units for k,v in joints.items()},
                (head+scale*(axes@EYE_OFFSET))*units,(head+scale*(axes@CROWN_OFFSET))*units,
                yaw,driver,{k:v*units for k,v in goals.items()},reach,origin if recorded else "Estimated")
