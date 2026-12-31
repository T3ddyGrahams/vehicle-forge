"""Shortlist trials use private in-memory fragments and the production rig solvers."""
from collections import defaultdict
from copy import deepcopy

import numpy as np

import articulation
from complex_drawable import scene_instances
from deformation_lattice import DamageMap, RIGID, rigid_coordinates
from donor_capabilities import numbers
from donor_probe import stock_tiers
from drawable_plan import source_keys
import emitter_layout
import lamp_pose
import light_assignments
import native_materials
import occupant_pipeline
import physics_pose
import signal_lamps
from vehicle_glass import GLASS_SHADER
from vehicle_lighting import bindings
import wheel_fit


def verify_glass(fragment,shaders,tier):
    """Check the compiler's private descriptor before measuring the intact donor."""
    size = len(fragment.v)
    try:
        template,_ = native_materials.local_glass(fragment,shaders,tier)
        offset = template["record_off"]
        if (type(offset) is not int or not size<=offset<=len(fragment.v)-4 or
                int.from_bytes(fragment.v[offset:offset+4],"little")!=GLASS_SHADER):
            raise ValueError("Invalid shared glass descriptor in the "+(tier or "base")+" fragment.")
    finally:
        del fragment.v[size:]


def read_native(archive,name,*,glass=False,shared_glass=None):
    """Stream three LODs, retain just the base and the authenticated ownership map."""
    first = []
    def tiers():
        for suffix,fragment,ref in stock_tiers(archive,name):
            if not suffix:
                first.extend([fragment,ref])
            if glass:
                shaders = ref["drawable"]["shaders"]
                if not any(s["name_hash"]==f"{GLASS_SHADER:08x}" for s in shaders):
                    verify_glass(fragment,shaders,suffix)
                    if shared_glass is not None:
                        shared_glass.append(suffix or "base")
            yield suffix,fragment,ref
    damage = DamageMap.from_tiers(tiers())
    return *first,damage


def signal_bindings(requirements, switches):
    """Match by source region, including chips retained without a native switch."""
    wanted = {r["key"]:r["name"] for r in requirements}
    for key,item in switches.items():
        if item["requested"]:
            wanted.setdefault(key,item["requested"])
    result = {}
    for key,name in wanted.items():
        item = switches.get(key)
        result[key] = (name,item["joint"] if item and item["requested"]==name else None)
    return result


def lamp_fit(s,config,ref,fragment,rig,damage,*,archive=None):
    import plate_lamps
    data = s.lighting
    base = ref["drawable"]["skeleton"]
    appearance = dict(automotive=list(s.materials),materials=list(s.doc["materials"]))
    white = data["white"].copy()
    slots = native_materials.front_variants(appearance,data["leds"],config.get("material_overrides",{}),white)
    light_assignments.apply_edits(appearance,data["edits"],slots,white,{})
    lamps, regions = data["lamps"],data["regions"]
    selected = bindings(lamps,s.materials,base,regions)
    donor = config.get("donor")
    surfaces,switches = signal_lamps.resolve(s.doc,config,donor,appearance,data,selected,slots,
                                             base,rig,damage,archive=archive)
    for pair,_,vertices,item in data["edits"].values():
        if item["role"]=="ignore":
            for vertex in vertices:
                selected.get(pair,{}).pop(vertex,None)
    placement = np.asarray(scene_instances(s.doc,config,ref,placement_only=True))
    plate = plate_lamps.plan(s.doc,s.data,config,base,placement,rig,donor,archive=archive)
    positions,owners,aims = emitter_layout.pose(fragment,base,s.doc,config,data,selected,
                                                placement,rig,switches,plate)
    lamp_pose.verify_lamp_pose(fragment,base,positions,owners,aims)
    unlit = [key for key,v in switches.items() if not v["joint"]]
    return source_keys(s.doc,surfaces), dict(positions={k:numbers(v) for k,v in positions.items()},
                                             owners=owners,aim=aims,unlit=unlit,switches=switches,
                                             plateWarnings=plate.warnings)


def beams(index,key,fragment,bones):
    """Use only the default trim selected by the native startup writer."""
    import struct
    import lamp_catalog
    from late_vehicle_package import directory,system,u
    from startup_family import native_family
    bins = directory(index.stock)
    profile = lamp_catalog.fitted(fragment,bones)
    if not profile["joints"]:
        return []

    def rows(pool,stride):
        _,size,p = bins[pool-1]
        if size%stride:
            raise ValueError("Truncated stock family")
        start = system(p)
        return [index.stock[i:i+stride] for i in range(start,start+size,stride)]

    group,_,_ = native_family(index.stock,bins,rows,key)
    if not u("I",group,196):
        return []
    _,raw = lamp_catalog.source(index.stock,bins,group)
    fitted = lamp_catalog.transform(raw,profile,archive=index.archive,donor=key)
    headlamps = []
    for pos in range(0,len(fitted),lamp_catalog.STRIDE):
        names = lamp_catalog.KINDS.get(struct.unpack_from("<II",fitted,pos+48),())
        if "headlight_l" in names:
            headlamps.append(dict(point=numbers(struct.unpack_from("<3f",fitted,pos)),
                                  direction=numbers(struct.unpack_from("<3f",fitted,pos+16))))
    return headlamps


def hinge_offsets(panels, anchors, original, fitted, transform):
    """Distinguish final fit error from the motion imposed on the native hinge."""
    error, displacement = {},{}
    for role,anchor in anchors.items():
        current = np.asarray(fitted[anchor],dtype=float)
        error[role] = float(np.linalg.norm(transform(panels[role])-current))
        if role in original:
            displacement[role] = float(np.linalg.norm(current-original[role]))
    return error,displacement


def coverage(s, rig, bones, damage, transform, steering, surfaces, grip=None):
    """Sample by vertex index for each primitive. Weight each observation by represented count."""
    table = {b["name"]:b["index"] for b in bones}
    batches = defaultdict(list)
    for pair,(count,indices,v) in s.sections.items():
        region = getattr(steering,"regions",{}).get(pair)
        joint = "steeringwheel" if pair in steering and not region else rig.panes.get(pair,"chassis")
        if pair in rig.selected:
            joint = rig.joints[rig.selected[pair]]
        fixed = rig.static_vertices.get(pair,())
        surrounds = rig.fixed_glass.get(pair,{})
        lights = surfaces.get(pair,{})
        by_joint = defaultdict(list)
        fitted = transform(v)
        for i,p in zip(indices,fitted):
            owner = lights.get(i,surrounds.get(i,"chassis" if i in fixed else joint))
            if region and i in region:
                owner = "steeringwheel"
            if owner=="steeringwheel" and grip is not None:
                p = p@grip[:3,:3].T+grip[:3,3]
            by_joint[owner].append(p)
        for owner,p in by_joint.items():
            idx = table[owner]
            if idx not in damage.regions:
                raise ValueError(f"No deformation owner for {owner}")
            region = damage.regions[idx]
            batches[region].append((owner,p,count/len(v)))
    total = actual = close = 0.
    grid = damage.grid
    outside = []
    maximum = 0.
    samples = solid = 0
    for region,parts in batches.items():
        xyz = np.vstack([p for _,p,_ in parts])
        if region>=RIGID:
            rigid_coordinates(xyz,grid)
            solid += len(xyz)
            continue
        weights = np.repeat([w for _,_,w in parts],[len(p) for _,p,_ in parts])
        decoded = grid.decode(grid.project(region,xyz))
        delta = np.linalg.norm(xyz-decoded,axis=1)
        samples += len(xyz)
        total += float(weights.sum())
        actual += float(weights[delta<=.001].sum())
        close += float(weights[delta<=.03].sum())
        maximum = max(maximum,float(delta.max()))
        for i in np.flatnonzero(delta>.03):
            outside.append((float(delta[i]),numbers(xyz[i])))
    if total==0:
        raise ValueError("No body vertices have a measurable native deformation region.")
    return dict(coverage=actual/total,nearCoverage=close/total,samples=samples,rigidSamples=solid,
                maxGap=maximum,outside=[p for _,p in sorted(outside,reverse=True)[:150]])


def world_anchors(f,bones):
    frames = physics_pose.frames(f,bones)
    return {b["name"]:numbers(frames[i,3,:3]) for i,b in enumerate(bones)}


def grid_edges(grid):
    # Native corner order uses binary lattice coordinates x,y,z.
    edges = set()
    for row in grid.indices:
        for i in range(8):
            for bit in (1,2,4):
                if not i&bit:
                    edges.add(tuple(sorted((int(row[i]),int(row[i+bit])))))
    return dict(points=numbers(grid.points),edges=sorted(edges))


def contact(f,body):
    """Measure contact after native refitting, including independent child shapes."""
    from collision_fit import read_envelope
    _,envelope,_ = read_envelope(f)
    overlap = np.maximum(0,np.minimum(envelope[1],body[1])-np.maximum(envelope[0],body[0])).prod()
    span = lambda b:float(np.prod(b[1]-b[0]))
    ratio = overlap/max(span(body)+span(envelope)-overlap,1.e-10)
    return dict(contact=float(ratio),overhang=numbers((envelope-body)*np.array([[-1.],[1.]])),
                contactBounds=numbers(envelope))


def joint_shapes(f,bones):
    _,_,transforms,shapes,groups = physics_pose._physical_parts(f,bones)
    records = []
    for name,g in groups.items():
        for i in g["children"]:
            frame = transforms[i]
            lo,hi = physics_pose._box(f,shapes[i])
            corners = np.array([[x,y,z] for z in (lo[2],hi[2]) for y in (lo[1],hi[1])
                                for x in (lo[0],hi[0])])
            hull=[]
            if f.v[shapes[i]+16]==4:
                count=physics_pose.word(f.v,shapes[i]+208,"I")
                if 0 < count <= 65535:
                    hull=numbers(physics_pose._mesh(f,shapes[i],frame,count,176))
            records.append(dict(joint=name,type=f.v[shapes[i]+16],hull=hull,
                                corners=numbers(corners@frame[:3]+frame[3])))
    return records


def measure(s,row,index):
    from donor_ranking import fraction, signal_quality
    from donor_profiles import FIXED_PROFILES
    key = row["id"]
    shared_glass = []
    f, ref, damage = read_native(index.archive,key,glass=s.facts["glassMaterial"],shared_glass=shared_glass)
    bones = ref["drawable"]["skeleton"]
    config = deepcopy(s.config)
    config["donor"] = key
    if key in FIXED_PROFILES:
        config.setdefault("cabin",{"mode":"auto"})
        config.setdefault("apply_seat_anchors",False)
    matrix,shift = s.placement(row)
    transform = lambda p:np.asarray(p) @ matrix.T+shift
    a = s.facts
    if a["wheelMode"]!="native":
        wheel_fit.resolve(s.doc,s.data,config,key,ref,
                          {"archive":str(index.archive),"catalog":str(index.fallback)})
    rig = articulation.plan(s.doc,s.data,config,ref,f,s.materials,damage)
    if rig is None:
        raise ValueError("Legacy or retained panel settings require manual review.")
    cabin = occupant_pipeline.prepare(s.doc,s.data,config,ref,s.project)
    surfaces,lamps = lamp_fit(s,config,ref,f,rig,damage,archive=index.archive)
    occupant_pipeline.apply(f,bones,cabin)
    import grip_regions
    import lamp_support
    steering = grip_regions.selected(s.doc,s.data,config,cabin)
    light_fit = lamp_support.plan(s.doc,s.data,config,ref,rig,damage,surfaces,lamps["switches"],steering)
    damage.grid,physics = physics_pose.sync(f,bones,damage.grid,targets=rig.targets,panes=rig.contact_panes,
                                            lamp_fit=light_fit)
    actual = world_anchors(f,bones)
    lamps["beams"]=beams(index,key,f,bones)
    mounts={k:v for k,v in actual.items() if k.startswith(
        ("plate_", "mirror_", "exhaust","suspension","spring_","shock_","camber_","hub_","window"))}
    from steering_geometry import grip_fit
    from occupant_fit import AXES
    grip = grip_fit(s.doc,s.data,config,ref) if steering else None
    if grip is not None:
        axes = np.eye(4)
        axes[:3,:3] = AXES
        grip = axes@grip@axes.T
    detail = coverage(s,rig,bones,damage,transform,steering,surfaces,grip)
    detail.update(contact(f, transform(a["bodyBounds"])))
    warnings = list(rig.warnings)+list(cabin["diagnostics"].get("warnings",[]))+lamps["plateWarnings"]
    errors = []
    review = []
    def flag(message):
        review.append(message)
        warnings.append(message)
    required = (set(articulation.DOORS) | {"hood","trunk"}) & a["panels"].keys()
    missing = required - rig.joints.keys()
    if missing:
        errors.append("No fitted movement for "+", ".join(sorted(missing)))
    # A shared primitive can contain several separately bound glass skins.
    panes = sorted(set(articulation.PANES).intersection(rig.details))
    missing_panes = a["windows"].keys()-set(panes)
    if missing_panes:
        warnings.append("Static or shared pane: "+", ".join(sorted(missing_panes)))
        if not panes:
            flag("The detected panes stay on their panels or body. "
                 "No independent glass motion or breakage was fitted.")
    if detail["nearCoverage"]<.90:
        flag("Over 10% of sampled geometry is farther than 30 mm from its damage grid.")
    if detail["contact"]<.60:
        flag("Low overlap between the visible body and fitted contact envelope.")
    matched = signal_bindings(a.get("lightRequirements",()), lamps["switches"])
    switches = list(matched.values())
    lamps.update(requested=len(matched),bound=sum(bool(joint) for _,joint in switches),
                 alternates={key:joint for key,(name,joint) in matched.items() if joint and joint!=name},
                 unassigned=sorted(matched.keys()-lamps["switches"].keys()))
    unserved = {name for name,joint in switches if not joint} - {name for name,joint in switches if joint}
    if lamps["unassigned"]:
        warnings.append(f"{len(lamps['unassigned'])} source regions have no verified native switch. "
                        "Review their emission in Lighting.")
    if lamps["unlit"]:
        warnings.append(f"{len(lamps['unlit'])} emitting regions lack a controller on the matching panel.")
    if unserved:
        names = ", ".join(sorted(unserved))
        text = "No switched source surface for "+names+". Check the lamp positions and native functions."
        if any(n.startswith(("headlight_", "indicator_", "brakelight_", "taillight_", "reversinglight_"))
               and not n.endswith(("_m","lm","rm")) for n in unserved):
            flag(text)
        else:
            warnings.append(text)
    clipped = [n for n,item in physics.get("lampSupport",{}).items() if item["outsideAfter"]]
    if clipped:
        warnings.append("Some lamp surfaces extend beyond the panel's deformation cells. "
                        "Check damage and panel movement for "+", ".join(sorted(clipped))+".")
    anchors = {role:rig.details[role]["anchor"] for role in rig.joints if role in required}
    hinge_errors,relocation = hinge_offsets(a["panels"],anchors,row["panels"],actual,transform)
    seats = {name:actual[name] for name in row["seats"]}
    seat_errors = {k:float(np.linalg.norm(transform(p)-seats[k])) for k,p in a["seats"].items() if k in seats}
    reach = list(seat_errors.values())
    if a["steering"]:
        reach.append(float(np.linalg.norm(transform(a["steering"])-actual["steeringwheel"])))
        if cabin["steering"] is None:
            flag("The source steering wheel cannot follow a verified column.")
    width = row["dimensions"]["width"]
    if max(reach,default=0)>width*.16:
        flag("Large cabin offset. Inspect entry and steering reach.")
    if max(hinge_errors.values(),default=0)>width*.17:
        flag("Fitted pivot misses its source target. Inspect panel travel.")
    moved = max((v for k,v in relocation.items() if k in articulation.DOORS),default=0.)
    if moved > width*.17:
        flag(f"A door hinge moved {moved*100:.1f} cm from its native position. Inspect door and glass travel.")
    def agreement(errors,tolerance):
        return float(np.mean([1/(1+(e/tolerance)**2) for e in errors])) if errors else None
    resolved = set(lamps["positions"])
    expected = set(a["lights"])
    if expected-resolved:
        warnings.append("No separate fitted light origin for "+", ".join(sorted(expected-resolved))+
                        ". Surface switching is evaluated separately.")
    if {"headlight_l","headlight_r"}.intersection(expected) and not lamps["beams"]:
        flag("No headlamp projection records on the selected native trim. Check the beams in the game.")
    detail.update(warnings=warnings,errors=errors,review=review,
                  glass=fraction(a["windows"],panes),sharedGlass=shared_glass,signals=fraction(expected,resolved),
                  switched=signal_quality(switches),inactive=sorted(unserved),
                  articulation=fraction(a["panels"],rig.joints),reach=agreement(reach,width*.09),
                  hinges=agreement(hinge_errors.values(),width*.09),seatErrors=seat_errors,
                  hingeErrors=hinge_errors,hingeRelocation=relocation,panes=panes,animated=sorted(rig.joints),
                  steeringBound=bool(steering),steering=actual["steeringwheel"],
                  seats=seats,panels={k:actual[v["joint"] if "liftRest" in v else v["anchor"]]
                                      for k,v in rig.details.items() if "anchor" in v},
                  grid=grid_edges(damage.grid),shapes=joint_shapes(f,bones),lights=lamps,physics=physics,
                  mounts=mounts, paneOwners={k:actual[k] for k in panes if k in actual},
                  controllers={str(key):value for key,value in rig.joints.items()})
    return detail
