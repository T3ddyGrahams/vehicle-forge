"""Resolve independently replaceable wheel parts before LOD reduction."""
import re
from typing import NamedTuple

import numpy as np

from glb_geometry import rows


CORNERS = frozenset(("lf","rf","lr","rr"))
FAMILIES = frozenset(("rims","tyres","brakediscs","calipers"))
ALIASES = {"fl":"lf","fr":"rf","rl":"lr","frontleft":"lf","frontright":"rf",
           "rearleft":"lr","rearright":"rr","leftfront":"lf","rightfront":"rf",
           "leftrear":"lr","rightrear":"rr"}
JOINT = re.compile(r"(hub|(?:brake)?call?iper|brakediscguard|(?:brake)?(?:dis[ck]|rotor)|rim|tyre|tire)"
                   r"("+"|".join(sorted(CORNERS | ALIASES.keys()))+r")?")


def assembly_node(name, inherited_corner):
    """Match explicit joint names, including siblings outside a wheel root."""
    # read_geometry_source disambiguates repeated GLB node names. Preserve
    # their original assembly roles when the same names recur on other hubs.
    original = re.sub(r"__vf_\d+_*$", "", name or "")
    key = re.sub(r"[ ._-]+", "", original.lower())
    match = JOINT.fullmatch(key)
    if not match:
        return None
    kind, corner = match.groups()
    corner = ALIASES.get(corner,corner) or inherited_corner
    if not corner:
        return None
    if kind == "hub":
        owner = "hub"
    elif kind in ("tyre","tire","rim"):
        owner = "rims" if kind=="rim" else "tyres"
    elif kind.endswith(("disc","disk","rotor")):
        owner = "brakediscs"
    else:
        owner = "calipers"
    return corner, owner


def validate_components(parts):
    if (not isinstance(parts,list) or not all(isinstance(part,str) for part in parts)
            or not set(parts) <= FAMILIES or not set(parts).intersection(("rims","tyres"))
            or len(parts)!=len(set(parts))):
        raise ValueError("Invalid imported wheel components")
    return frozenset(parts)


class WheelPlan(NamedTuple):
    components: tuple
    # (node, original primitive) -> joint prefix. An omitted primitive is
    # supplied by the native component selected in the appearance profile.
    bindings: dict
    # (outer wheel radius, rim radius) in source units, before simplification.
    radii: dict | None = None
    diagnostics: dict | None = None
    render_joints: dict | None = None
    scales: dict | None = None
    mounts: dict | None = None
    axial_offsets: dict | None = None


def visual_mounts(reference, assembly):
    """Absolute XYZ in native space. Apply a single rigid shift to all wheel families."""
    offsets = getattr(assembly,"axial_offsets",None) or {}
    return {m["bone"]:tuple(a+b for a,b in zip(m["centre"],offsets.get(m["bone"][6:],(0,0,0))))
            for m in reference["wheel_mounts"]}


def rolling_joints(names):
    """The native wheel socket on the right runs counter to the visible tread.

    The spacer and hub roll with the disc. Use the same-side spacer when
    present, or its coaxial hub. Never change a mechanical joint's pose.
    """
    names = list(names)
    result = {}
    for c in sorted(CORNERS):
        joint = "wheel_"+c
        if c.startswith("r"):
            joint = "spacer_wheel_"+c if "spacer_wheel_"+c in names else "hub_"+c
        if names.count(joint) != 1:
            raise ValueError(f"Missing or ambiguous wheel rendering joint {joint}")
        result[c] = joint
    return result


def brake_carriers(skeleton):
    """Use a stationary, steered socket, including on axles without a caliper mesh."""
    bones = {b["name"]: b for b in skeleton}
    fixed = {}
    for c in sorted(CORNERS):
        wheel,hub,caliper,carrier = (role+"_"+c for role in ("wheel","hub","caliper","camber"))
        parent = bones[wheel].get("parent")
        if caliper in bones and bones[caliper].get("parent")==parent:
            fixed[c] = caliper
        elif (parent is not None and carrier in bones and bones[carrier]["index"]==parent
              and hub in bones and bones[hub]["parent"]==parent):
            # Some authored caliper sockets descend from the rolling hub
            # or precede camber. A newly imported caliper needs neither spin
            # nor a second rigid offset. It is already in vehicle coordinates.
            fixed[c] = carrier
        else:
            raise ValueError(f"{c}: no verified stationary brake carrier. Choose Donor Wheels.")
    return fixed


def bind_render_joints(assembly, skeleton):
    """Resolve visual ownership once before section splitting or simplification."""
    from copy import deepcopy
    joints = rolling_joints(b["name"] for b in skeleton)
    fixed = brake_carriers(skeleton) if "calipers" in assembly.components else {}
    bindings = dict(assembly.bindings)
    diagnostics = deepcopy(assembly.diagnostics)
    for c, corner in diagnostics.items():
        for part in corner["primitives"]:
            key = part["node"], part["primitive"]
            if bindings.get(key) == "wheel":
                bindings[key] = joints[c].rsplit("_", 1)[0]
                part["joint"] = joints[c]
            elif bindings.get(key) == "caliper":
                bindings[key] = fixed[c].rsplit("_",1)[0]
                part["joint"] = fixed[c]
    return assembly._replace(bindings=bindings, diagnostics=diagnostics, render_joints=joints)


def select_components(roles, *, retain_tyres=False):
    """The native selections are shared across corners, separately per family."""
    coverage = {part:set() for part in FAMILIES}
    for corner, parts in roles.values():
        for part in parts:
            coverage[part].add(corner)
    chosen = {part for part, corners in coverage.items() if corners == CORNERS}
    if retain_tyres:
        if "rims" not in chosen or any({"rims","tyres"}<=parts for _,parts in roles.values()):
            raise ValueError("Native tyres need separate imported rim geometry on all four wheels.")
        chosen.discard("tyres")
    # A fused rim/tyre cannot be drawn partially without duplicating a mesh.
    for _, parts in roles.values():
        if parts == {"rims","tyres"} and not parts <= chosen:
            chosen.difference_update(parts)
    if not chosen.intersection(("rims","tyres")):
        raise ValueError("No complete set of imported rims or tyres. Choose Donor Wheels.")
    bindings = {key:("caliper" if "calipers" in parts else "wheel")
                for key,(_,parts) in roles.items() if parts <= chosen}
    return WheelPlan(tuple(sorted(chosen)),bindings)


def classify(owner, xyz, radius, *, calipers=(), outer_face=None):
    """Resolve anonymous primitives relative to the measured axle, in source units."""
    if owner in FAMILIES:
        return {owner}
    yz = xyz[:,1:]
    extent = np.ptp(yz,axis=0)
    width = np.ptp(xyz[:,0])
    radial = np.linalg.norm(yz,axis=1)
    outer = radial.max()
    # Full circular coverage distinguishes a rotor from a hub-mounted
    # caliper, even if the caliper has several individually centred labels.
    centred = (extent.min()>0 and extent.min() >= .94*extent.max()
               and np.all(np.abs(yz.max(axis=0)+yz.min(axis=0)) <= .06*extent)
               and all(np.any((yz[:,0]*a>0)&(yz[:,1]*b>0))
                       for a in (-1,1) for b in (-1,1)))
    if owner=="hub":
        # Some meshes called "hub" are the wheel face itself. A concentric
        # flange crossing the outboard sidewall cannot be the inboard rotor.
        # This needs a measured tyre, not a nominal axle or a model name.
        if (centred and width < outer and outer_face is not None
                and xyz[:,0].min() <= outer_face <= xyz[:,0].max()
                and abs(outer_face) > width and outer < radius):
            return {"rims"}
        return {"brakediscs"} if centred and width < outer else {"calipers"}
    # A thin concentric inner band near the axle mid-plane is a rotor.
    # Exclude hubcaps, outer lips and the spokes on the outside face.
    if centred and .34*radius < outer < .79*radius and calipers:
        # A combined rotor and centre lock can span most of the dish. Its
        # swept friction ring must still be thin and inside an actual caliper.
        band = xyz[radial >= .85*outer]
        left,right = band[:,0].min(),band[:,0].max()
        phase = np.arctan2(band[:,1],band[:,2])
        if (right-left < .38*outer and width < outer and
                len(np.unique(np.floor(phase*6/np.pi).astype(int)%12)) >= 10 and
                any(lo<left<=right<hi and inner<outer<edge
                    for lo,hi,inner,edge in calipers)):
            return {"brakediscs"}
    if centred and .34*radius < outer < .79*radius and width < .38*outer:
        mid = (xyz[:,0].min()+xyz[:,0].max())/2
        if abs(mid) < .25*outer and radial.min() > .12*outer:
            return {"brakediscs"}
        # A solid rotor can include fan centres on the axle, and a deep
        # barrel can offset the brake plane. The caliper must straddle both
        # the disc face and its outer circumference to corroborate that fit.
        if any(lo < mid < hi and inner < outer < edge for lo,hi,inner,edge in calipers):
            return {"brakediscs"}
    if centred and outer >= .96*radius and width > .23*radius:
        # A tyre is an outer annulus. Allow a few inner vertices (valves).
        if np.quantile(radial,.10) > .52*radius:
            return {"tyres"}
        if np.any(radial < .45*radius) and np.any(radial > .95*radius):
            return {"rims","tyres"}
    return {"rims"}


def measurements(xyz):
    """Oriented glTF dimensions about the wheel mount. X is the axle axis."""
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    radius = float(np.linalg.norm(xyz[:,1:],axis=1).max())
    return dict(radius=radius, diameter=2*radius, width=float(high[0]-low[0]),
                offset=float((high[0]+low[0])/2), dimensions=(high-low).tolist(),
                bounds=[low.tolist(),high.tolist()])


def check_clearance(corner, wheel, families):
    """Reject physically impossible brakes, without imposing a nominal disc size."""
    # The tyre outside diameter is only an upper bound if the rim was fused
    # or is retained from the donor. Never infer a bore from a trim piece.
    rim = None if "rims+tyres" in families else families.get("rims")
    limit = rim["radius"] if rim else wheel["radius"]
    tolerance = np.finfo(np.float32).eps * max(wheel["radius"],wheel["width"])
    for family in ("brakediscs","calipers"):
        part = families.get(family)
        if not part:
            continue
        if part["radius"] > limit+tolerance:
            raise ValueError(f"{corner} {family} radius {part['radius']:.6g} exceeds "
                             f"the wheel opening limit {limit:.6g}. Check pivot and scale.")
        # A caliper can extend inboard. Its swept envelope must still overlap
        # the wheel laterally. Do not reject an individual badge or cover.
        if (part["bounds"][0][0] > wheel["bounds"][1][0]+tolerance
                or part["bounds"][1][0] < wheel["bounds"][0][0]-tolerance):
            raise ValueError(f"Detached {family} at {corner}. Check wheel and hub transforms.")


def plan(doc, data, config):
    """Resolve the unsimplified source only once for every compiled tier."""
    from complex_drawable import scene_nodes
    from vehicle_scene import affine
    instances, anchors = scene_nodes(doc,config,with_owner=True)
    if set(anchors)-CORNERS or any(c and c not in CORNERS for _,_,c,_ in instances):
        raise ValueError("Additional wheel stations require Donor Wheels.")
    by_corner = {corner:[] for corner in sorted(CORNERS)}
    duplicates = {}
    seen = set()
    for corner in by_corner:
        if corner not in anchors or not np.isfinite(anchors[corner]).all():
            raise ValueError(f"Missing or invalid wheel anchor at {corner}")
    for node,matrix,corner,owner in instances:
        if not corner:
            continue
        source = doc["nodes"][node]
        mesh = doc["meshes"][source["mesh"]]
        indices = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        overrides = config["wheels"][corner].get("material_bones",{})
        transform = np.asarray(matrix,dtype=float)
        det = np.linalg.det(transform[:3,:3]) if np.isfinite(transform).all() else np.nan
        if not np.isfinite(det) or det == 0:
            raise ValueError(f"Invalid wheel transform at {corner}, node {node}")
        local = np.asarray(affine(source),dtype=float)
        parent = transform @ np.linalg.inv(local)
        for index,prim in zip(indices,mesh["primitives"],strict=True):
            tag = overrides.get(str(prim.get("material")))
            role = {"caliper":"calipers","brakedisc":"brakediscs","wheel":"wheel"}.get(tag,owner)
            key = (node,index)
            # A wheel mesh can be instanced on different corners. Only reject
            # identical draws, including material, winding and attribute streams.
            signature = (corner,tuple(transform.flat),tuple(sorted(prim["attributes"].items())),
                         prim.get("indices"),prim.get("material"),prim.get("mode",4))
            if key in seen or signature in duplicates:
                raise ValueError(f"Duplicate wheel geometry at {corner}: "
                                 f"{duplicates.get(signature,key)} and {key}")
            seen.add(key)
            duplicates[signature] = key
            points = np.asarray(rows(doc,data,prim["attributes"]["POSITION"],"VEC3",(5126,)))
            if "indices" in prim:
                used = np.unique(rows(doc,data,prim["indices"],"SCALAR",(5121,5123,5125)))
                if used[-1] >= len(points):
                    raise ValueError(f"Invalid wheel index at {corner}, primitive {key}")
                points = points[used]
            # The wheel anchor is the steering/suspension centre. A separate
            # hub node may have its origin on the stationary caliper itself.
            xyz = points @ transform[:3,:3].T + transform[:3,3] - anchors[corner]
            if not np.isfinite(xyz).all():
                raise ValueError(f"Invalid wheel coordinates at {corner}, primitive {key}")
            record = dict(node=node,name=source.get("name"),mesh=source["mesh"],primitive=index,
                          material=prim.get("material"),owner=role,local=local.tolist(),
                          parent=parent.tolist(),world=transform.tolist(),
                          mirrored=bool(det<0),**measurements(xyz))
            by_corner[corner].append((key,xyz,record))
    roles = {}
    for corner,primitives in by_corner.items():
        radius = max((r["radius"] for _,_,r in primitives
                      if r["owner"] in ("wheel","rims","tyres")),default=0)
        if not np.isfinite(radius) or radius <= 0:
            raise ValueError(f"No usable wheel geometry at {corner}")
        calipers = []
        side = -1 if corner[0]=="l" else 1
        edges = [float((side*xyz[:,0]).max()) for _,xyz,record in primitives
                 if record["owner"] in ("wheel","tyres")
                 and classify(record["owner"],xyz,radius)=={"tyres"}]
        face = side*max(edges) if edges and max(edges)>0 else None
        for _,xyz,record in primitives:
            if (record["owner"] in ("hub","calipers")
                    and classify(record["owner"],xyz,radius)=={"calipers"}):
                calipers.append((xyz[:,0].min(),xyz[:,0].max(),
                                 np.linalg.norm(xyz[:,1:],axis=1).min(),record["radius"]))
        for key,xyz,record in primitives:
            parts = classify(record["owner"],xyz,radius,calipers=calipers,outer_face=face)
            roles[key] = (corner,parts)
            record["families"] = sorted(parts)
    retain = config.get("retain_native_tyres",False)
    if type(retain) is not bool:
        raise ValueError("Invalid option for native tyres")
    result = select_components(roles,retain_tyres=retain)
    radii, diagnostics = {}, {}
    for corner,primitives in by_corner.items():
        available = set()
        groups = {}
        for key,xyz,record in primitives:
            parts = roles[key][1]
            available.update(parts)
            record["joint"] = None
            if key in result.bindings:
                record["joint"] = result.bindings[key]+"_"+corner
                groups.setdefault("+".join(sorted(parts)),[]).append(xyz)
        # Exclude unused partial sets from both the clearance test and socket
        # sizing. A fused mesh provides no independent rim measurement.
        families = {name:measurements(np.vstack(group)) for name,group in groups.items()}
        rolling = [xyz for name,group in groups.items() if name in ("rims","tyres","rims+tyres")
                   for xyz in group]
        wheel = measurements(np.vstack(rolling))
        check_clearance(corner,wheel,families)
        rim = None if "rims+tyres" in families else families.get("rims",{}).get("radius")
        radii[corner] = (wheel["radius"],rim or 0.)
        diagnostics[corner] = dict(center=list(anchors[corner]),wheel=wheel,rimRadius=rim,
                                   families=families,missing=sorted(FAMILIES-available),
                                   retained=sorted(FAMILIES.difference(result.components)),
                                   primitives=[r for _,_,r in primitives])
    return result._replace(radii=radii,diagnostics=diagnostics)


def _read_wheel_section(fragment, geometry, expected):
    """Read back native rigid and deformation owners, independent of the planner."""
    from donor_deformation import records
    from native_preflight import check_wheel_owner
    from panels import word
    from position_buffer import decode_positions
    from reference_fragment import PHYSICAL
    f = fragment
    vb = f.ptr(geometry+8)
    decl = f.ptr(vb+64)
    width = f.v[decl+208+20]
    start = word(f.v,decl+20*4,"I")
    count = word(f.v,decl+312,"Q") >> 10
    offset = word(f.v,vb+24,"Q") - PHYSICAL
    length = 4*word(f.v,vb+8,"I")
    if (width not in (1,2) or not count or not 0 <= offset <= len(f.p)-length
            or not 128 <= start <= length-width*count):
        raise ValueError(f"Invalid wheel stream at joint {expected}")
    joints = np.frombuffer(f.p,"<u"+str(width),count,offset+start)
    if not np.all(joints == expected):
        raise ValueError(f"Unexpected wheel vertex binding at joint {expected}")
    check_wheel_owner(expected,width,f.v[decl+260+20],records(f.v,f.p,decl,offset,length,count))
    return decode_positions(f.p,offset,length,count)


def check_bounds(key, source, points, scale, center, grid):
    """Only original vertices may survive LOD reduction. No source envelope may grow."""
    bounds = np.asarray(source["bounds"])*scale
    scale = np.broadcast_to(scale,(3,))[1]
    # Positions are packed with at least 16 bits per axis, after rounding
    # both the absolute position and quantisation origin to float32.
    tol = ((bounds[1]-bounds[0])/65535 +
           4*np.finfo(np.float32).eps*(np.abs(center)+np.abs(bounds).max(axis=0)))
    actual = np.array([points.min(axis=0),points.max(axis=0)])
    if (not np.isfinite(actual).all() or np.any(actual[0]<bounds[0]-tol)
            or np.any(actual[1]>bounds[1]+tol)
            or (not grid and np.any(np.abs(actual-bounds)>tol))
            or np.linalg.norm(points[:,1:],axis=1).max() > source["radius"]*scale+np.linalg.norm(tol)):
        raise ValueError(f"Compiled wheel bounds disagree with source primitive {key}")


def verify_native_wheels(writer, assembly, reference, scale, grid):
    """Trace each imported primitive into every native level of a compiled tier."""
    from native_preflight import WHEEL_SECTIONS
    from panels import word
    f = writer.f
    bones = {b["name"]:b for b in reference["drawable"]["skeleton"]}
    joints = {b["index"] for name,b in bones.items() if name in WHEEL_SECTIONS}
    mounts = {m["bone"][6:]:np.asarray(m["centre"]) for m in reference["wheel_mounts"]}
    visual = {name[6:]:np.asarray(p) for name,p in visual_mounts(reference,assembly).items()}
    sources = {(p["node"],p["primitive"]):(c,p) for c,r in
               (assembly.diagnostics if assembly else {}).items() for p in r["primitives"]}
    result = {}
    seen = set()
    for lod in range(4):
        field = f.draw+80+8*lod
        if not word(f.v,field,"Q"):
            continue
        level = f.ptr(field)
        batches = {}
        for model in range(word(f.v,level+8)):
            model_at = f.ptr(f.ptr(level)+8*model)
            for section in range(word(f.v,model_at+16)):
                geom = f.ptr(f.ptr(model_at+8)+8*section)
                origin = writer.section_sources.get(geom)
                if origin is None:  # Retained donor glass, outside the imported section map.
                    continue
                key = origin[:2]
                if key not in sources:
                    if origin[4] in joints:
                        raise ValueError(f"Unexpected imported wheel section {key}")
                    continue
                corner,part = sources[key]
                if geom in seen or not part["joint"] or origin[4] != bones[part["joint"]]["index"]:
                    raise ValueError(f"Duplicate or unexpected wheel binding for {key}")
                seen.add(geom)
                points = _read_wheel_section(f,geom,origin[4]) - visual[corner]
                # Native Z-up back to the planner's oriented Y-up frame.
                batches.setdefault(key,[]).append(points[:,[0,2,1]]*[1,1,-1])
        if assembly and batches.keys() != assembly.bindings.keys():
            raise ValueError(f"Missing imported wheel primitives in level {lod}: "
                             f"{sorted(assembly.bindings.keys()-batches.keys())}")
        grouped = {corner:{} for corner in mounts}
        for key,blocks in batches.items():
            corner,part = sources[key]
            points = np.vstack(blocks)
            check_bounds(key,part,points,(assembly.scales or {}).get(corner,scale),visual[corner][[0,2,1]],grid)
            grouped[corner].setdefault("+".join(part["families"]),[]).append(points)
        result[str(lod)] = {
            c:dict(nativeCenter=mounts[c].tolist(),visualCenter=visual[c].tolist(),
                   families={k:measurements(np.vstack(v)) for k,v in groups.items()},
                   joints={name:dict(index=b["index"],parent=b["parent"]) for name,b in bones.items()
                           if name in WHEEL_SECTIONS and name.endswith("_"+c)})
            for c,groups in grouped.items()}
    if not result:
        raise ValueError("No native wheel level to check")
    return result


def retained_brake_scales(assembly, radial_scale, samples, skeleton):
    """Fit only retained socket attachments. Source rotors stay on the rolling joint."""
    keep = {"brakediscs","calipers"} - set(assembly.components)
    if not keep or assembly.scales:
        # A partial import fitted to the measured native rim preserves
        # the donor's full braking clearance and untouched native sockets.
        return {}
    bones = {b["name"]:b for b in skeleton}
    scales = {}
    for corner in sorted(CORNERS):
        if assembly.mounts:
            native = assembly.mounts[corner]
            outer,lip = native.wheel_radius,native.rim_radius
        else:
            # Offline geometry analysis without a catalogue. The compiler
            # uses the exact per-station dimensions for every LOD.
            wheel = bones["wheel_"+corner]
            points,_ = samples[wheel["index"]]
            radial = np.linalg.norm((points-wheel["pivot"])[:,1:],axis=1)
            outer = radial.max()
            # The base donor skin has concentric rings at the hub, rim and tread.
            # Separate the outer tread from the lip at the largest radial gap in
            # the outer half. Use the complete wheel for a single-band reference.
            rings = np.sort(radial[radial >= outer/2])
            if not np.isfinite(outer) or outer <= 0 or not len(rings):
                raise ValueError(f"Unusable wheel reference at {corner}")
            lip = rings[np.argmax(np.diff(rings))] if len(rings)>1 else outer
        radius,rim = assembly.radii[corner]
        ratios = []
        if "tyres" in assembly.components:
            ratios.append(radius*radial_scale/outer)
        if "rims" in assembly.components and rim:
            ratios.append(rim*radial_scale/lip)
        if not ratios or not all(np.isfinite(v) and v>0 for v in ratios):
            raise ValueError(f"Unusable brake clearance at {corner}")
        # The registered mount already gives the rotor its authored radius.
        # Preserve its original clearance ratio, only contracting for a
        # smaller wheel. An imported rotor or caliper is never fitted here.
        factor = min(1.,float(min(ratios)))
        for family in keep:
            socket = family[:-1]+"_"+corner
            if socket in bones:
                scales[socket] = factor
        guard = "brakedisc_guard_"+corner
        if "brakediscs" in keep and guard in bones:
            scales[guard] = factor
    return scales
