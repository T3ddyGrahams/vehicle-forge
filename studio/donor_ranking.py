"""Deterministic physical matching. No ID, manufacturer or display-name hints."""
from dataclasses import dataclass, field
import math
from statistics import mean

import numpy as np

import donor_support
from donor_inventory import available, Cancelled
from donor_capabilities import DATA_ERRORS, LAMP
from donor_profiles import FIXED_PROFILES, LAYOUT_OPTIONS, RETAINED_PROFILES


def similarity(a,b):
    if a is None or b is None or not min(a,b)>0:
        return None
    return min(a,b)/max(a,b)


def fraction(wanted, actual):
    return len(set(wanted).intersection(actual))/len(wanted) if wanted else None


def proximity(points, targets, distance):
    if not len(points):
        return None
    errors = np.linalg.norm(np.asarray(points)-np.asarray(targets),axis=1)
    return float(np.mean(1/(1+(errors/distance)**2)))


def points(left, right, transform, tolerance):
    common = sorted(left.keys() & right.keys())
    return proximity([transform(left[k]) for k in common],[right[k] for k in common],tolerance)


@dataclass
class Match:
    key: str
    components: dict = field(default_factory=dict)
    blocked: list = field(default_factory=list)
    concerns: list = field(default_factory=list)
    differences: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)
    strengths: list = field(default_factory=list)
    measured: bool = False
    uncertain: bool = False

    def add(self, name, weight, *values):
        observed = [float(v) for v in values if v is not None]
        if not all(math.isfinite(v) for v in observed):
            raise ValueError("Invalid measurement for "+name)
        if observed:
            self.components[name] = (weight, min(1., max(0., mean(observed))))

    @property
    def score(self):
        if self.blocked or not self.components:
            return 0.
        total = sum(w for w,_ in self.components.values())
        return round(sum(w*q for w,q in self.components.values())*100./total,2)

    @property
    def confidence(self):
        if self.blocked:
            return "Incompatible"
        if self.measured and not self.uncertain and self.score>=82:
            return "High"
        return "Moderate" if self.score>=70 else "Limited"

    @property
    def summary(self):
        message = self.blocked or (self.concerns if self.uncertain else []) or self.strengths or self.concerns
        return " / ".join(message[:3]) if message else "Compare measurements and inspect the fit."

    @property
    def order(self):
        return (bool(self.blocked), self.confidence!="High", not self.measured, -self.score, self.key)


def _shared_glass_issue(row,mode):
    proof = row.get("proof",{}).get(mode)
    if not proof or donor_support.evidence(row["id"])["proof"].get(mode)!=proof:
        return "No matching donor and wheel mode evidence for the shared glass trial."


def restrictions(s, row):
    key = row["id"]
    if not available(row):
        return [row.get("reason") or "No verified compiler result for this build."]
    a = s.facts
    cfg, fit = s.config, s.project["fit"]
    problems = []
    # A missing stock material requires a trial on all actual fragments.
    # Only verified donor and wheel combinations may enter that trial.
    mode = a["wheelMode"]
    if a.get("glassMaterial") and row.get("missingTemplates",{}).get("glass") and mode in row["modes"]:
        if issue := _shared_glass_issue(row,mode):
            problems.append(issue)
    if a["wheelMode"] not in row["modes"]:
        problems.append(row.get("restrictions",{}).get(a["wheelMode"]) or
                        "Wheel mode unavailable. Review Donor Wheels without changing the source.")
    if bool(cfg.get("retain_donor_windows")) != (key in RETAINED_PROFILES):
        problems.append("Different window ownership. Review the retained glass profile separately.")
    if fit.get("occupant_layout") and fit["occupant_layout"] not in LAYOUT_OPTIONS.get(key,()):
        problems.append("Existing occupant layout requires a compatible seat profile.")
    if key in FIXED_PROFILES and (fit.get("paint") or (key==s.project["template"] and fit.get("omit_visuals")) or
                                  cfg.get("apply_seat_anchors") or cfg.get("panels") or
                                  fit.get("seat_group_offsets")):
        problems.append("Current body, panel or seat overrides conflict with the fixed profile.")
    if a.get("vehicleType") in {"VC_PLANES","VC_HELICOPTERS","VC_BOATS","VC_CYCLES",
                               "VC_MOTORCYCLES","VC_TRAINS"}:
        problems.append("Source is not a supported road vehicle. Check running gear and vehicle class.")
    if a["axles"] != row["axles"] or set(a["wheels"]) != set(row["wheels"]):
        problems.append(f"Wheel layout requires {a['axles']} axles / {len(a['wheels'])} wheels, "
                        f"found {row['axles']} / {len(row['wheels'])}.")
    for title, required, present in (
            ("door joints", a["doors"], row["doors"]),
            ("lid joints", set(a["panels"]) & {"hood","trunk"}, row["panels"]),
            ("seats", a["seats"], row["seats"])):
        missing = sorted(set(required)-set(present))
        if missing:
            problems.append(f"Missing {title}: "+", ".join(missing))
    if a["driver"] and a["driver"][0] > np.mean(a["bounds"],axis=0)[0] and row.get("driver"):
        if row["driver"][0]<np.mean(row["bounds"],axis=0)[0]:
            problems.append("Source driver and native controls are on opposite sides.")
    if not a["dimensions"].get("wheelbase") or not row["dimensions"].get("wheelbase"):
        problems.append("Cannot verify front and rear wheel spacing and left/right orientation.")
    for key in ("collision","damage","driver","steering"):
        if not row.get(key):
            problems.append(f"Required native {key} evidence is missing.")
    return problems


def signal_quality(bindings):
    """Average independent functions and emitting islands. Do not count tiny bulbs as new functions."""
    if not bindings:
        return None
    required = {name for name,bound in bindings if name}
    working = {name for name,bound in bindings if name and bound}
    surfaces = sum(bool(bound) for _,bound in bindings)/len(bindings)
    return (len(working)/len(required)+surfaces)*.5 if required else surfaces


def attachments(facts,row):
    from signal_lamps import socket
    from articulation import BUMPERS
    moving = {name:part for name,part in row.get("movingLights",{}).items() if part not in BUMPERS}
    return [(req["name"],socket(req["name"],req["part"],row["lights"],moving))
            for req in facts.get("lightRequirements",[])]


def assess(s,row):
    result = Match(row["id"])
    result.blocked = restrictions(s,row)
    if result.blocked:
        return result
    a = s.facts
    native = row["dimensions"]
    dims = a["dimensions"]
    m = a["metres"]
    matrix,shift = s.placement(row)
    transform = lambda p: matrix@p+shift
    length, width, height = (native[k] for k in ("length","width","height"))
    scale = np.diag(matrix)
    if not np.all(np.isfinite(scale)) or min(scale)<=0:
        result.blocked.append("Invalid axle alignment or orientation.")
        return result
    spread = min(scale)/max(scale)
    result.differences.update(scale=scale.tolist(),shift=shift.tolist(),distortion=round(float(1-spread),6))
    result.add("Body proportions",9, similarity(dims["aspect"],native["aspect"]),
               similarity(dims["height_ratio"],native["height_ratio"]), spread)
    if spread < .88:
        result.concerns.append("Over 12% of the body proportions would change.")
        result.uncertain = True
    if m:
        measures = ("length","width","height","wheelbase","front_track","rear_track",
                    "front_overhang","rear_overhang","clearance")
        delta = {k:round(dims[k]*m-native[k],4) for k in measures if k in dims and k in native}
        result.differences["metres"] = delta
        result.add("Physical size",8,*(similarity(dims[k]*m,native[k]) for k in measures[:3]))
        result.add("Wheelbase and tracks",10,*(similarity(dims[k]*m,native[k]) for k in measures[3:6]))
        result.add("Overhang and ground",4,*(1/(1+abs(delta[k])/height)
                   for k in measures[6:] if k in delta and (k!="clearance" or min(dims[k],native[k])>=0)))
        if abs(delta.get("wheelbase",length))/native["wheelbase"] < .05:
            result.strengths.append("Wheelbase within 5%")
    else:
        result.concerns.append("Uncertain source units. Dimensions use axle proportions.")
    wheel_errors = {k:round(float(np.linalg.norm(transform(w["centre"])-row["wheels"][k]["centre"])),5)
                    for k,w in a["wheels"].items()}
    result.differences["hubs"] = wheel_errors
    ratios = [similarity(w["wheel_radius"]*scale[2],row["wheels"][k].get("wheel_radius"))
              for k,w in a["wheels"].items() if "wheel_radius" in w]
    radii = [w.get("wheel_radius") for w in row["wheels"].values() if w.get("wheel_radius")]
    radius = mean(radii) if radii else width/6
    result.add("Wheel and arch alignment",12, 1/(1+(max(wheel_errors.values())/(.35*radius))**2),
               mean(r for r in ratios if r is not None) if any(ratios) else None)
    if max(wheel_errors.values())>.35*radius:
        result.uncertain = True
        result.concerns.append("Hub offset exceeds 35% of the tyre radius. Inspect arch clearance.")
    if a["doors"]:
        d = len(a["doors"])/len(row["doors"])
        result.add("Door layout",15,d,points(a["panels"],row["panels"],transform,width*.18))
        if d==1:
            result.strengths.insert(0,f"Matching {len(a['doors'])}-door layout")
        else:
            result.concerns.append("Extra native door routes remain. Check passenger entry.")
            result.uncertain = True
    result.add("Moving parts",6,fraction(a["panels"],row["panels"]))
    if a.get("lidSpan"):
        lid = row.get("lidSpan")
        if lid:
            shape = [similarity(x,y) for x,y in zip(scale*a["lidSpan"],lid)]
            result.add("Rear opening",14,*shape)
            if a["tailgate"] and lid[2]<.55*scale[2]*a["lidSpan"][2]:
                result.concerns.append("The native lid is shallow relative to the source tailgate.")
                result.uncertain = True
            elif a["tailgate"] and min(v for v in shape if v is not None)>.70:
                result.strengths.append("Tall rear opening")
    if a["seats"]:
        result.add("Seating",12,len(a["seats"])/len(row["seats"]),
                   points(a["seats"],row["seats"],transform,width*.15))
        if set(a["seats"]) == set(row["seats"]):
            result.strengths.append(f"All {len(a['seats'])} seat anchors")
    if a["steering"] is not None:
        result.add("Cockpit",5,proximity([transform(a["steering"])],[row["steering"]],width*.16))
    missing = set(a["windows"])-row["windows"].keys()
    if missing:
        result.concerns.append("Check unmatched panes: "+", ".join(sorted(missing)))
    movers = {"window_lf","window_rf","window_lr","window_rr"}.intersection(a["windows"])
    result.add("Glass",7,fraction(a["windows"],row["windows"]),
               fraction(movers,[k for k,w in row["windows"].items() if w["mover"]]))
    if a.get("rearGlassSupport") and "windscreen_r" in row["windows"]:
        from pane_parts import native_support
        support = native_support("windscreen_r",row.get("groups",{}),row.get("bindings",{}))
        if support:
            same = support == a["rearGlassSupport"]
            result.add("Rear glass motion",12,same)
            if not same:
                result.concerns.append("Rear glass and its native opening move independently. "
                                       "Inspect the fixed pane or choose another donor.")
                result.uncertain = True
    # The compiler places emitters on the import. Stock coordinates and
    # exact joint names would penalize compatible alternate controllers.
    result.add("Surface controllers",14,signal_quality(attachments(a,row)))
    if a["roofJoints"]:
        result.add("Roof linkage",4,bool(row["roofJoints"]))
        result.concerns.append("Convertible roof motion needs a verified linkage.")
        result.uncertain = True
    if a["sliding"]:
        result.concerns.append("Sliding travel is unverified. Review the original door mechanism.")
        result.uncertain = True
    if a["backwards"]:
        result.concerns.append("Source cues disagree on the forward axis. Check orientation.")
        result.uncertain = True
    def box_similarity(box,target):
        low,high = [transform(p) for p in box]
        na,nb = np.asarray(target)
        inter = np.maximum(0,np.minimum(high,nb)-np.maximum(low,na)).prod()
        return inter/max(1e-10,np.prod(high-low)+np.prod(nb-na)-inter)
    result.add("Contact and damage extent",9,
               box_similarity(a["collision"].get("chassis",a["bodyBounds"]),row["collision"]["bounds"]),
               box_similarity(a["bodyBounds"],row["damage"]["bounds"]))
    # Count lamp joints only through the supported functions above.
    structure = [k for k in a["joints"] if not LAMP.match(k)]
    result.add("Skeleton and suspension",3,fraction(structure,row["joints"]),
               fraction(a["suspension"],row["suspension"]))
    drive, targets = row["drive"], a["drive"]
    result.add("Drive",4,similarity(targets.get("mass"),drive["mass"]),
               similarity(targets.get("ratios"),drive["ratios"]),
               similarity(targets.get("steering"),drive["steering"]),
               1-abs(targets["bias"]-drive["bias"]) if targets.get("bias") is not None else None)
    if a.get("engine") and row.get("engine"):
        result.add("Engine placement",4,proximity([transform(a["engine"])],[row["engine"]],length*.2))
    if a["exhausts"]:
        result.add("Exhaust",3,points(a["exhausts"],row["exhausts"],transform,width*.22),
                   similarity(len(a["exhausts"]),len(row["exhausts"])) if row["exhausts"] else 0)
    classes = a["classification"]["categories"]
    if classes:
        result.add("Body class",3,float(row["category"] in classes))
    result.add("Evidence",3,1 if row["stage"]=="gameplay" else .75)
    if not a["doors"] and row["doors"]:
        result.concerns.insert(0,"No separate source door detected. Review the door meshes before choosing a donor.")
        result.uncertain = True
    if not a["doors"] and not a["seats"]:
        result.concerns.append("Limited source structure. Inspect seating and moving parts first.")
        result.uncertain = True
    return result


def refine(s,row,result,reader):
    """No cached fit can pass this step without the original reference streams."""
    from donor_adaptation import measure
    try:
        detail = measure(s,row,reader)
        # The qualification summary covers High and Medium. A missing Base
        # material can first become apparent while measuring the actual tiers.
        if detail.get("sharedGlass") and (issue := _shared_glass_issue(row,s.facts["wheelMode"])):
            raise ValueError(issue)
    except (OSError,*DATA_ERRORS) as exc:
        result.blocked.append(str(exc) or "The native adaptation did not validate.")
        return result
    result.details = detail
    result.measured = True
    result.concerns.extend(detail["warnings"])
    result.blocked.extend(detail["errors"])
    result.uncertain |= bool(detail["review"])
    result.add("Measured damage coverage",28,detail["coverage"],detail["nearCoverage"])
    result.add("Fitted opening positions",18,detail["articulation"],detail["hinges"])
    result.add("Fitted occupant anchors",10,detail["reach"])
    result.add("Fitted contact envelope",15,detail["contact"])
    result.add("Pane owners",6,detail["glass"])
    # A switched surface does not require its own projector. Keep separate
    # origin coverage in the diagnostics without scoring the same function twice.
    if detail.get("switched") is not None:
        # Replace the skeleton estimate with actual material and damage ownership.
        result.components.pop("Surface controllers",None)
        result.add("Fitted signal surfaces",21,detail["switched"])
    if detail["coverage"] >= .95:
        result.strengths.append(f"{detail['coverage']:.0%} sampled body coverage")
    return result


def ranking(s, records, reader, *, progress=lambda index,total,name:None, cancelled=lambda:False,
            extra=(), depth=5):
    """Evaluate every structure. Compare a bounded shortlist with the actual compiler."""
    results = {}
    for key in sorted(records):
        if cancelled():
            raise Cancelled("Donor comparison cancelled.")
        try:
            results[key] = assess(s,records[key])
        except DATA_ERRORS as exc:
            results[key] = Match(key, blocked=[f"Cannot establish fit: {exc}"])
    ranked = sorted((r for r in results.values() if not r.blocked),key=lambda r:r.order)
    checked = 0
    found = False
    for i,match in enumerate(ranked):
        if i>=depth*2 or (checked>=depth and found):
            break
        if cancelled():
            raise Cancelled("Donor comparison cancelled.")
        # An estimated socket can fail on the actual moving panel. Use
        # the remaining trial budget until one candidate qualifies.
        if checked>=depth and match.uncertain:
            continue
        progress(checked+1,depth if checked<depth else depth*2,match.key)
        refine(s,records[match.key],match,reader)
        checked += int(not match.blocked)
        found |= match.confidence=="High"
    for key in extra:
        if key in results and not results[key].blocked and not results[key].measured:
            if cancelled():
                raise Cancelled("Donor comparison cancelled.")
            refine(s,records[key],results[key],reader)
    return sorted(results.values(),key=lambda r:r.order)


def recommended(matches):
    return next((r for r in matches if r.confidence=="High"),None)
