"""Source and fitted seat references. No edits to game data or project settings."""
from dataclasses import dataclass, field
import numpy as np

from seat_pose import Rim, seated


SIDES=("left","right","rear_left","rear_right")
_FRONT={"left":"seat_dside_f","right":"seat_pside_f"}


@dataclass
class Layout:
    locations: dict
    pedals: dict
    wheel: Rim | None
    driver: str
    native: str | None
    known: bool
    fitted: dict
    details: tuple
    roles: dict = field(default_factory=dict)
    origins: dict = field(default_factory=dict)

    def labels(self):
        titles={"rear_left":"Rear left","rear_right":"Rear right"}
        for k in _FRONT:
            titles[k]="Driver" if k==self.driver else "Passenger"
        return titles

    def position(self,side,cfg,fitted):
        if fitted and side in self.fitted:
            return self.fitted[side]
        if side in _FRONT:
            s=cfg.get("seat_preview",{}).get(side)
            if s:return np.asarray(s["position"],float)
        return self.locations.get(side)

    def steering(self,cfg,units):
        wheel=self.wheel
        centre=cfg.get("steering_target")
        axis=cfg.get("steering_normal")
        if centre is None and axis is None:return wheel
        if wheel is None and centre is None:return
        if axis is not None:
            # Convert plane normals with the inverse transpose of the fit.
            normal=np.asarray(axis,float)*units
            if np.linalg.norm(normal)<1.e-7:normal=None
        else:normal=None
        if normal is None:normal=wheel.axis if wheel else np.array([0.,0.,1.])
        return Rim(np.asarray(centre,float) if centre is not None else wheel.centre,
                   normal, wheel.radius if wheel else .175,bool(wheel and wheel.measured))


def resolve(doc,data,cfg,info,units,reference=None,placement=None):
    """Reuse the actual mount plan and the scene's measured rim if available."""
    from steering_geometry import fit_ring
    from seat_group import steering_component
    from occupant_rig import TARGETS
    from occupant_fit import AXES
    points=info.get("seat_markers",{})
    mid=np.mean(np.asarray(info["bounds"],float),axis=0)[0]
    def side(p):
        return "left" if p[0]<mid else "right"
    locations={}
    roles={}
    origins={}
    notes=[]
    for role,name in TARGETS.items():
        if role.startswith("rear") and name in points:
            pos=np.asarray(points[name],float)
            locations["rear_"+side(pos)]=pos
            origins["rear_"+side(pos)]="Source"
    wheel=None
    native=None
    pedals={}
    fitted={}
    try:
        ring=steering_component(doc,data,cfg)
        geom=fit_ring(ring/units) if ring is not None else None
        if geom is not None:
            centre,axis,radius=geom
            if .055<radius<.5:
                wheel=Rim(centre*units,axis,float(radius))
    except (ValueError,TypeError,KeyError,IndexError,np.linalg.LinAlgError) as exc:
        notes.append(str(exc))
    target=cfg.get("steering_target")
    if target is None and wheel:target=wheel.centre
    if target is None:target=points.get("seat_dside_f")
    drive=side(target) if target is not None else None
    if reference is not None and placement is not None:
        from occupant_pipeline import prepare
        try:
            inverse=np.linalg.inv(placement)
            def source(p):
                return (inverse@np.r_[AXES.T@np.asarray(p,float),1.])[:3]
            bones={b["name"]:b["pivot"] for b in reference["drawable"]["skeleton"]}
            if "seat_dside_f" in bones:
                native=side(source(bones["seat_dside_f"]))
            # This also respects disabled seat fitting and rejected markers.
            plan=prepare(doc,data,cfg,reference)
            notes.extend(plan["diagnostics"].get("warnings",()))
            for key,name in _FRONT.items():
                if name in bones:
                    pos=source(np.add(bones[name],plan["offsets"].get(key,0.)))
                    physical=side(pos)
                    fitted[physical]=pos
                    locations[physical]=pos
                    origins[physical]="Fitted" if key in plan["offsets"] else "Donor"
            for key,name in TARGETS.items():
                if name not in bones:continue
                pos=source(plan["mounts"].get(name,bones[name]))
                if key.startswith("rear"):
                    physical="rear_"+side(pos)
                    fitted[physical]=pos
                    roles[physical]=key
                    edited=key in cfg.get("cabin",{}) and name in plan["mounts"]
                    if edited or physical not in locations:
                        locations[physical]=pos
                        origins[physical]="Edited" if edited else "Donor"
                else:
                    pedals[key]=pos
            if wheel is None and "steeringwheel" in bones and (drive is None or native==drive):
                wheel=Rim(source(bones["steeringwheel"]),np.array([0.,0.,1.]),.175,False)
        except (ValueError,TypeError,KeyError,IndexError,OSError,np.linalg.LinAlgError) as exc:
            notes.append(str(exc))
    if drive and native and native!=drive:
        notes.insert(0,"Driver sides differ. Check the donor before installation.")
        pedals.clear()
    return Layout(locations,pedals,wheel,drive or native or "left",native,
                  drive is not None,fitted,tuple(dict.fromkeys(notes)),roles,origins)


def checked_rear(layout,side,cfg,doc,data,reference,placement):
    """Keep edits in source coordinates until the normal mount plan accepts the change."""
    from copy import deepcopy
    from occupant_fit import AXES
    from occupant_rig import TARGETS
    from occupant_pipeline import prepare
    role=layout.roles.get(side)
    if not role or not role.startswith("rear_") or placement is None or reference is None:
        raise ValueError("Check the seat layout and donor.")
    updated=deepcopy(cfg)
    entry=updated.setdefault("cabin",{})
    if entry.get("mode","auto")!="auto":
        raise ValueError("Choose automatic fitting under Rear seats and pedals.")
    target=AXES@(placement@np.r_[layout.locations[side],1.])[:3]
    entry[role]=target.tolist()
    plan=prepare(doc,data,updated,reference)
    actual=plan["mounts"].get(TARGETS[role])
    if actual is None or not np.allclose(target,actual,atol=1.e-6,rtol=0.):
        raise ValueError("This position needs a matching rear seat.")
    return updated


def pose(layout,side,cfg,units,body,*,fitted=False,capture=None,driver=None,passenger=None):
    where=layout.position(side,cfg,fitted)
    if where is None:return
    steering=(layout.native or layout.driver) if fitted else layout.driver
    is_driver=side==steering
    data=cfg.get("seat_preview",{}).get(side,{})
    yaw=0. if fitted else data.get("yaw",0.)
    measured=None
    tag="Estimated"
    native=layout.native or "left"
    if side in _FRONT and side in cfg.get("seat_preview",{}) and steering==native:
        clip=driver if is_driver else passenger
        if capture is not None:
            from occupant_pose import positioned
            role="driver" if is_driver else "passenger"
            if native=="left":
                measured,moved=positioned(capture,role,cfg)
                tag="Adjusted capture" if moved else "Recorded pose"
                if measured and not np.allclose(where,data["position"]):
                    difference=where-np.asarray(data["position"])
                    measured={k:v+difference for k,v in measured.items()}
                    tag="Adjusted capture"
        if not measured and clip is not None and native=="left":
            tag="Reference pose"
            measured={k:where+v for k,v in clip[1].items()}
            yaw=0.
    return seated(where,yaw,units,body,driver=is_driver,rear=side.startswith("rear"),
                  rim=layout.steering(cfg,units),pedals=layout.pedals,reference=measured,origin=tag)
