"""Read a live native pose associated with the exact installed local build."""
from pathlib import Path
import numpy as np

from occupant_pose_readback import samples, source_pose

CHAINS=(
    ("SKEL_Pelvis","SKEL_Spine_Root","SKEL_Spine0","SKEL_Spine1","SKEL_Spine2","SKEL_Spine3","SKEL_Neck_1","SKEL_Head"),
    *(("SKEL_Spine3",f"SKEL_{side}_Clavicle",f"SKEL_{side}_UpperArm",f"SKEL_{side}_Forearm",f"SKEL_{side}_Hand") for side in ("L","R")),
    *(("SKEL_Pelvis",f"SKEL_{side}_Thigh",f"SKEL_{side}_Calf",f"SKEL_{side}_Foot",f"SKEL_{side}_Toe0") for side in ("L","R")),
    *((f"SKEL_{side}_Hand",*(f"SKEL_{side}_Finger{digit}{joint}" for joint in range(3 if digit==0 else 4))) for side in ("L","R") for digit in range(5)),
)


def inputs(p):
    import project
    source=Path(p["source"]).resolve(strict=True)
    return {str(path.relative_to(source.parent)):project.digest(path) for path in project.assets(source)}


def placement(p,doc):
    from complex_drawable import scene_instances
    from reference_data import reference
    return np.asarray(scene_instances(doc,p["config"],reference(p["template"]+".zft")[1],placement_only=True))


def record_build(p,folder):
    import project
    from vehicle_runtime.package_status import revision
    row=project.load(folder/"native/package.json")
    doc,blob=project.read_geometry_source(Path(p["source"]))
    fit=project.load(folder/"resources"/"import.json")["occupantFit"]
    target=fit["steeringSource"]
    project.save(folder/"occupant-fit.json",dict(model=row["modelId"],modelHash=row["modelHash"],
        revision=revision(row),donor=p["template"],inputs=inputs(p),placement=placement(p,doc).tolist(),
        orientation=p["config"]["orientation"],seats=fit["seats"],steering=target,
        steeringNormal=p["config"].get("steering_normal"),
        compiledAnchors=bool(fit["offsets"]),compiledYaw=False,
        steeringBound=bool(fit["primitives"]),nativeFit=fit))


def cache_folder():
    import project
    from vehicle_runtime import package_storage
    return package_storage.builds(project.HOME)/"NativePoses"


def remember(capture,state):
    import project
    folder=cache_folder()
    folder.mkdir(exist_ok=True)
    project.save(folder/(capture["fit"]["revision"]+"-"+state+".json"),capture)


def cached(p,state):
    import project
    source=None
    candidates=[]
    for path in cache_folder().glob("*.json"):
        try:
            record=project.load(path)
            fit=record["fit"]
            pose=record["pose"]
            moving=(pose.get("speed") or 0)>.1
            if (fit["model"]!=p["model"] or fit["donor"]!=p["template"]
                    or not np.allclose(fit["orientation"],p["config"]["orientation"]) or pose["vehicle"]!=fit["modelHash"]):continue
            if state=="moving" and not moving or state=="stationary" and moving:continue
            if source is None:source=inputs(p)
            if fit["inputs"]!=source:continue
            candidates.append((path.stat().st_mtime,record))
        except (OSError,ValueError,KeyError,TypeError):continue
    if not candidates:raise ValueError("No recorded native pose for this project and pose state. Compile, enter the vehicle with the pose observer enabled, then read the native pose.")
    return max(candidates,key=lambda item:item[0])[1]


def current(p,key,state="latest"):
    import project
    from vehicle_runtime import package_storage
    from vehicle_runtime import runners,library
    from vehicle_runtime.package_status import revision,process_stamp
    base=runners.require(key)
    active=project.load(base/"studio-active.json")
    if not active.get("stamp") or process_stamp(active["pid"])!=active["stamp"]:
        raise ValueError("Launch the locally compiled vehicle with Studio first.")
    row=library.check_build(library.installed(base)/p["model"])
    digest=revision(row)
    if active.get("revisions",{}).get(p["model"])!=digest:
        raise ValueError("The installed package differs from the active game. Restart the runner.")
    matches=[]
    source_inputs=inputs(p)
    for path in package_storage.builds(project.HOME).glob("*/occupant-fit.json"):
        try: record=project.load(path)
        except (OSError,ValueError):continue
        if record.get("revision")==digest and record.get("modelHash")==row["modelHash"] and record.get("inputs")==source_inputs and record.get("donor")==p["template"]:
            orientation=record.get("orientation",[])
            if len(orientation)==4 and np.allclose(orientation,p["config"]["orientation"]):matches.append(record)
    if not matches:raise ValueError("No matching build placement record. Compile & Install and restart the game.")
    fit=matches[-1]
    if any(not np.allclose(record["placement"],fit["placement"]) for record in matches):
        raise ValueError("Ambiguous source fit for captured package. Recompile the current project.")
    log=runners.executable(key).parent/"vise.log"
    found=None
    seat_samples={}
    for sample in samples(log):
        if sample["vehicle"].lower()!=row["modelHash"].lower() or not any(sample["occupants"].values()):continue
        speed=sample.get("speed")
        if state=="moving" and (speed is None or speed<=.1):continue
        if state=="stationary" and (speed is None or speed>.1):continue
        found=sample
        for seat,occupant in sample["occupants"].items():
            if occupant is not None:seat_samples[seat]=sample
    if found is None:raise ValueError("No matching native pose for this state. Load the local observer and enter or drive this vehicle.")
    pose=source_pose(found,fit["placement"],row["modelHash"])
    pose["seatSamples"]={}
    for seat,sample in seat_samples.items():
        pose["occupants"][seat]=source_pose(sample,fit["placement"],row["modelHash"])["occupants"][seat]
        pose["seatSamples"][seat]=dict(sample=sample["sample"],speed=sample.get("speed"))
    capture=dict(pose=pose,fit=fit)
    try:remember(capture,state)
    except (OSError,ValueError):pass
    return capture


def positioned(capture,seat,cfg):
    """Use exactly the same projected joints for the rig and the measured trace."""
    occupant=capture["pose"]["occupants"].get(seat)
    if not occupant:return {},False
    side="left" if seat=="driver" else "right"
    old=capture["fit"]["seats"].get(side)
    new=cfg.get("seat_preview",{}).get(side)
    if new is None:return {},False
    base=np.asarray(old["position"]) if old else np.asarray(new["position"])
    if not capture["fit"].get("compiledAnchors",True) and occupant["joints"].get("origin") is not None:
        base=np.asarray(occupant["joints"]["origin"])
    target=np.asarray(new["position"])
    yaw=np.deg2rad(new.get("yaw",0)-((old or {}).get("yaw",0) if capture["fit"].get("compiledYaw") else 0))
    turn=np.array([[np.cos(yaw),0,np.sin(yaw)],[0,1,0],[-np.sin(yaw),0,np.cos(yaw)]])
    moved=not np.allclose(target,base) or not np.isclose(yaw,0)
    return {name:target+turn@(np.asarray(value)-base)
            for name,value in occupant["joints"].items() if value is not None},moved


def lines(capture,mid,basis,cfg):
    """Draw one captured or edited pose per occupied seat without duplicate guides."""
    from viewport import OCCUPANT_COLOR
    result=[]
    prediction=False
    def segment(a,b,color):result.append((color,(a-mid)@basis,(b-mid)@basis))
    for seat,occupant in capture["pose"]["occupants"].items():
        if occupant is None:continue
        points,moved=positioned(capture,seat,cfg)
        prediction|=moved
        for chain in CHAINS:
            joints=[points[name] for name in chain if name in points]
            for a,b in zip(joints,joints[1:]):
                segment(a,b,OCCUPANT_COLOR)
    wheel=capture["pose"]["vehicleJoints"].get("steeringwheel")
    if wheel is not None:
        p=np.asarray(wheel)
        for d in np.eye(3)*.035:result.append(((.1,1.,.75),(p-mid)@basis-d,(p-mid)@basis+d))
    target=cfg.get("steering_target",capture["fit"].get("steering"))
    if target is not None:
        requested=np.asarray(target,dtype=float)
        for d in np.eye(3)*.035:result.append(((.34,.82,1.),(requested-mid)@basis-d,(requested-mid)@basis+d))
    return result,prediction
