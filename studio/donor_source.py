"""Measure an imported scene once, before comparing it to any native donor."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np

import articulation as art
from automotive import plan
from complex_drawable import scene_nodes, scene_instances
from donor_capabilities import dimensions, numbers, SEAT, WHEEL, EXHAUST, count_axles
from drive_selection import targets
from donor_profiles import requested_wheels
from fit_scene import inspect_scene, source_markers
from light_assignments import analyze_emitters
from material_edits import apply
from occupant_fit import AXES
from seat_group import steering_target
import vehicle_lighting
from vehicle_scene import IDENTITY


@dataclass
class Source:
    """Source axes are lateral, forward, up. Keep raw scene units until native fitting."""
    project: dict
    doc: dict
    data: bytes
    facts: dict
    materials: list
    sections: dict
    lighting: dict

    @property
    def config(self):
        return self.project["config"]

    def placement(self, row):
        ref = {"wheel_mounts":[dict(bone="wheel_"+k,centre=w["centre"])
                               for k,w in row["wheels"].items()]}
        matrix = np.asarray(scene_instances(self.doc,self.config,ref,placement_only=True))
        return AXES @ matrix[:3,:3] @ AXES.T, AXES @ matrix[:3,3]


def unit_scale(bounds,wheels):
    """Estimate units only for physical comparisons. Actual fitting uses the source matrix."""
    length = bounds[1,1]-bounds[0,1]
    radii = [w["wheel_radius"] for w in wheels.values() if w.get("wheel_radius",0)>0]
    if not radii:
        return None
    guesses = [factor for factor in (1.,.01,.001,.0254)
               if .16 <= np.median(radii)*factor <= .85 and 1.7 <= length*factor <= 18.]
    if len(guesses) == 1:
        return guesses[0]
    # Some exported scenes have already applied a centimetre conversion to
    # metre coordinates. A tiny shell alone is insufficient evidence. Use
    # both tracks, both axle spans and all four measured rolling surfaces.
    corners = ("lf", "rf", "lr", "rr")
    if guesses or not 1.7 <= length*100 <= 18.:
        return None
    if not all(.16 <= wheels.get(k, {}).get("wheel_radius", 0)*100 <= .85
               and wheels[k].get("centre") is not None for k in corners):
        return None
    hubs = np.array([wheels[k]["centre"] for k in corners], float)
    if hubs.shape != (4,3) or not np.isfinite(hubs).all():
        return None
    width = bounds[1,0]-bounds[0,0]
    tracks = hubs[1::2,0]-hubs[::2,0]
    bases = hubs[:2,1]-hubs[2:,1]
    diameter = max(wheels[k]["wheel_radius"] for k in corners)*2
    if (diameter < min(tracks) <= max(tracks) <= width
            and diameter < min(bases) <= max(bases) <= length
            and np.all(hubs[:,:2] >= bounds[0,:2]) and np.all(hubs[:,:2] <= bounds[1,:2])):
        return 100.
    return None


def source_anchors(doc, matrices, bounds):
    found, names = source_markers(doc, matrices, bounds)
    return {name:numbers(value) for name,(_,value) in found.items()}, names


def _rear_profile(facts):
    """Distinguish a glazed tail from a saloon deck without inventing a hinge."""
    if facts.get("tailgate") is not None:
        return facts["tailgate"]
    screen = facts.get("panelBoxes",{}).get("windscreen_r")
    if screen is None:
        return False
    low, high = np.asarray(facts["bounds"])
    a,b = (np.asarray(screen)-low)/(high-low)
    # The whole pane is in the last fifth, close to the back face.
    # This also recognises an estate with its gate welded to the shell.
    return bool(a[1]<.075 and b[1]<.20 and a[2]>.45 and b[2]>.75)


def _utility_body(facts, tall, gate, declared):
    dims = facts["dimensions"]
    if tall and declared in (2,9):
        return True
    if not gate:
        return False
    radii = [w["wheel_radius"] for w in facts["wheels"].values() if w.get("wheel_radius",0)>0]
    scale = facts.get("metres")
    if scale and radii:
        # Short hatchbacks have high roof/length and tyre/length ratios
        # too. Use measured size when the import units are established.
        height = dims["height_ratio"] * (dims["length"]*scale)
        tyre = float(np.median(radii))*scale
        return height>=1.60 and (tall or tyre>=.37)
    return tall


def classify(facts):
    """Structural cues take precedence over a contradictory game class hint."""
    dims = facts["dimensions"]
    doors = len(facts["doors"])
    tall = dims["height_ratio"] >= .335 or dims["height"]/dims["width"] >= .82
    low = dims["height_ratio"] < .295
    gate = _rear_profile(facts)
    engine = facts.get("engine")
    rear_engine = bool(engine and engine[1]<np.mean(facts["bounds"],axis=0)[1]-.08*dims["length"])
    declared = facts["drive"].get("category")
    if facts["axles"] and facts["axles"] > 2:
        label, types = "Multi-axle road vehicle", (10,11,17,20)
    elif facts.get("bed"):
        label, types = "Pickup", (28,29)
    elif doors >= 3 and tall and (facts["sliding"] or dims["height_ratio"]>.41):
        label, types = "Passenger van", (12,17)
    elif doors >= 3 and _utility_body(facts,tall,gate,declared):
        label, types = "Four-door SUV", (2,9)
    elif doors >= 3 and gate:
        label, types = "Five-door hatch or estate", (0,1,2)
    elif doors >= 3:
        label, types = "Four-door saloon", (1,6)
    elif doors == 2 and rear_engine and low:
        label, types = "Mid or rear-engine sports car", (6,7)
    elif doors == 2 and tall:
        label, types = "Tall two-door vehicle", (2,9,12)
    elif doors == 2:
        label, types = "Two-door coupe", (3,4,5,6,7)
    elif tall:
        label, types = "Tall body", (2,9,12,17,20)
    elif low:
        label, types = "Low sports body", (3,5,6,7)
    else:
        label, types = "Road vehicle", ()
    confidence = "High" if doors >= 2 and facts["seats"] and facts["axles"]==2 else (
        "Moderate" if doors or facts["seats"] else "Limited")
    return dict(label=label, categories=list(types), confidence=confidence)


def wheel_data(config, anchors, scene, extra):
    result = {}
    for corner, position in anchors.items():
        wheel = dict(centre=numbers(AXES @ position))
        src = scene["wheels"].get(corner,{})
        for key in ("radius","width"):
            if src.get(key,0)>0 and np.isfinite(src[key]):
                wheel["wheel_"+key] = float(src[key])
        result[corner] = wheel
    for name,position in extra.items():
        match = WHEEL.fullmatch(name)
        if match and match[1] not in result and name not in config.get("wheel_meshes",[]):
            result[match[1]] = dict(centre=position)
    return result


def cloud(doc, data, instances, helpers):
    """Deterministic vertex samples include every submesh and its axial extrema."""
    samples = {}
    for i, transform, wheel in instances:
        if wheel or i in helpers:
            continue
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        ids = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for j,prim in zip(ids,mesh["primitives"],strict=True):
            raw = vehicle_lighting.array(doc,data,prim["attributes"]["POSITION"])
            v = art._fit_points(transform,raw)
            if not len(v):
                continue
            index = np.unique(np.r_[v.argmin(0),v.argmax(0),np.arange(0,len(v),max(1,(len(v)+47)//48))])
            samples[i,j] = (len(v),index,v[index])
    return samples


def source(project, doc, data, scene=None):
    """Use the compiler's selectors, transforms, material rules and light islands."""
    cfg = project["config"]
    source_doc = doc
    doc = apply(source_doc,cfg)
    scene = scene if scene is not None else inspect_scene(doc,data,cfg)
    instances, anchors = scene_nodes(doc,cfg)
    if not {"lf","rf","lr","rr"}.issubset(anchors):
        raise ValueError("Set the four wheel anchors or run wheel detection before matching a donor.")
    controls = art.options(cfg)
    materials = plan(doc,cfg.get("material_overrides",{}))
    explicit = art.assignments(doc,cfg,instances)
    nodes,guides,matrices,hints = art._source_nodes(doc,cfg,IDENTITY,controls)
    subsets = {}
    owned,boxes,visible = art._bounds_by_part(doc,data,instances,materials,nodes,guides,explicit,controls,hints,subsets,matrices=matrices)
    if visible is None:
        raise ValueError("No body geometry remains after excluding wheel and collision guides.")
    measured = numbers(visible)
    body = np.asarray(scene["bounds"])
    oriented = body @ AXES.T
    envelope = np.array([oriented.min(0),oriented.max(0)])
    extra,names = source_anchors(doc,matrices,envelope)
    wheels = wheel_data(cfg,anchors,scene,extra)
    steering = steering_target(doc,data,cfg)
    details = dict(bounds=numbers(envelope),bodyBounds=measured,wheels=wheels,
                   wheelMode=requested_wheels(cfg),axles=count_axles(wheels),
                   dimensions=dimensions(envelope,wheels),metres=unit_scale(envelope,wheels),
                   rootMethod=scene["method"],backwards=bool(scene["backwards"]),
                   seats={k:v for k,v in extra.items() if SEAT.fullmatch(k)},
                   entry={k:v for k,v in extra.items() if k.startswith("entry_")},
                   driver=extra.get("seat_dside_f"),engine=extra.get("engineblock",extra.get("engine")),
                   controls={k:v for k,v in extra.items() if k.startswith(("handle_","door_handle_"))},
                   plates={k:v for k,v in extra.items() if k.startswith(("plate_","numberplate"))},
                   suspension={k:v for k,v in extra.items() if k.startswith("suspension_")},
                   exhausts={k:v for k,v in extra.items() if EXHAUST.fullmatch(k)}, joints=names,
                   roofJoints=[k for k in names if re.match(r"(?:roof_mover|roof_open|roof_retract|convertible_roof)",k)],
                   sliding=any(re.search(r"(?:slide|sliding)_?door|door_?slid",k) for k in names),
                   bed=any(k in ("truck_bed","pickup_bed","bed_mesh","truckbed") for k in names),
                   steering=numbers(AXES @ steering) if steering is not None else None,
                   drive=targets(project),panels={},windows={},panelBoxes={},selection={},warnings=[],
                   mirrored=sum(bool(np.linalg.det(np.asarray(m)[:3,:3])<0) for m in matrices.values()))
    extras = doc.get("extras",{})
    hulls = extras.get("collisionBounds",[])
    if not isinstance(hulls,list):
        raise ValueError("Invalid source collision bounds")
    details["collision"] = {k:numbers(v) for k,v in boxes.items()}
    lid_roles = {root:role for role in ("hood","trunk") for root,_ in owned.get(role,{}).values()}
    for i,matrix in matrices.items():
        node = doc["nodes"][i]
        hull = art._source_hull(node,matrix,hulls)
        if hull is None:
            continue
        name = node.get("name","").casefold()
        role = lid_roles.get(i) or art.role_name(name) or name
        details["collision"].setdefault(role,numbers(hull))
    from pane_parts import rear_support
    details["rearGlassSupport"] = rear_support(owned,nodes,visible)
    for role, parts in owned.items():
        manual = role in explicit.values() or role in controls.get("parts",{})
        parts = art._panel_subset(parts,role,visible,manual,details["warnings"])
        from pane_parts import separate
        parts,_ = separate(role,parts,doc,data,manual,subsets)
        if not parts:
            continue
        pts = np.vstack([v for _,v in parts.values()])
        box = art._bounds(pts)
        roots = {i for i,_ in parts.values()}
        details["selection"][role] = list(min(parts))
        details["panelBoxes"][role] = numbers(box)
        if role in art.PANES:
            details["windows"][role] = numbers(art._pane_centre(pts))
            continue
        pivot = art.panel_pivot(doc,matrices,roots,box)
        if pivot is None or np.linalg.norm(pivot-np.clip(pivot,*box)) > .25*np.linalg.norm(box[1]-box[0]):
            pivot = box.mean(0)
            pivot[1] = box[int(role!="hood"),1]
            if role in ("hood","trunk"):
                pivot[2] = box[1,2]
        details["panels"][role] = numbers(pivot)
    details["doors"] = sorted(r for r in details["panels"] if r in art.DOORS)
    if "trunk" in details["panelBoxes"]:
        span = np.diff(details["panelBoxes"]["trunk"],axis=0)[0]
        details["lidSpan"] = numbers(span)
        details["tailgate"] = bool(span[2] > details["dimensions"]["height"]*.42)
    if "chassis" in details["collision"]:
        from donor_capabilities import ground_clearance
        clearance = ground_clearance(details["collision"]["chassis"][0][2],wheels)
        if clearance is not None:
            details["dimensions"]["clearance"] = clearance
    details["vehicleType"] = extras.get("vehicle",{}).get("vehicleClass")
    details["classification"] = classify(details)
    lighting = analyze_emitters(Path(project["source"]),doc,data,cfg,materials,source_doc=source_doc)
    lights = defaultdict(list)
    for key,light in lighting["lamps"].items():
        name = vehicle_lighting.joint_name(light)
        if name:
            lights[name].append(numbers(AXES @ light["position"]))
    from signal_lamps import requirements
    details["lights"] = dict(lights)
    details["lightRequirements"] = requirements(doc,cfg,materials,lighting,owned)
    details["glassMaterial"] = any(row["shader"]=="fa9cc069" for row in materials)
    sections = cloud(doc,data,instances,guides)
    return Source(project,doc,data,details,materials,sections,lighting)
