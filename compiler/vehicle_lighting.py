"""Oriented source-space lamp candidates and rigid joint assignment."""
import re
import numpy as np
from vehicle_scene import affine, compose
from glb_geometry import rows
from source_lamps import (channel_stream, extras, gta5_lamp_role, gta5_lighting,
                          has_switch_stream, island_channel, source_channel)


def array(doc, blob, key):
    kind = doc["accessors"][key]["type"]
    return np.asarray(rows(doc, blob, key, kind, (5126,) if kind=="VEC3" else (5121,5123,5125)))

ROLES = ("review", "ignore", "low", "high", "daytime", "tail", "brake",
         "reverse", "indicator", "side", "fog")
HINTS = (
    ("indicator", r"indicator|turn(?:ing)? ?(?:light|signal)|blinker"),
    ("reverse", r"revers(?:e|ing)|back ?up"),
    ("brake", r"(?:brake|stop) ?(?:light|lamp)|(?:light|lamp) ?brake"),
    ("high", r"high ?beam|head ?(?:light|lamp) (?:hi|high)\b"),
    ("daytime", r"\bdrls?\b|\bdrlights?\b|day ?time"),
    ("fog", r"fog ?(?:light|lamp)"),
    ("tail", r"tail ?(?:light|lamp)|rear ?(?:light|lamp)"),
    ("low", r"head ?(?:light|lamp)|low ?beam"),
)
# Keep part compounds (e.g. lampTrim, dashboardLED and headlightreflector)
# but don't reject letters embedded inside an unrelated word. Numbers are
# common part suffixes. The same test is used by Studio and the compiler.
_DECORATION = r"(?:reflector|logo|interior|dashboard|display|ambient|trim|badge|neon|decor|license|caliper|rotor|brake ?disc|light ?bar)"
EXCLUDE = re.compile(rf"(?<![a-z]){_DECORATION}|{_DECORATION}s?(?![a-z])")
GENERIC = re.compile(r"light|lamp|glow|\bled\b")


def label_text(name):
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return re.sub("[^a-z0-9]+", " ", words.casefold()).strip()


def label_roles(text):
    roles = [r for r, pattern in HINTS if re.search(pattern, text)]
    # A headlamp is a housing. A high-beam qualifier on it is more
    # specific, unless an actual low beam is also named.
    if "high" in roles and "low" in roles and not re.search(r"low ?beam", text):
        roles.remove("low")
    return roles


def legacy_gta5_lighting(doc):
    """Older converted GLBs discarded light IDs and original material tint."""
    return (gta5_lighting(doc)
            and "sourceLightingVersion" not in extras(doc)
            and any(any(m.get("emissiveFactor",())) for m in doc.get("materials",()))
            and not any(source_channel(p, True)
                        for mesh in doc.get("meshes",[]) for p in mesh["primitives"]))


def islands(indices):
    """Vertex-connected triangles. Never split a continuous cross-car strip."""
    parent = {}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for triangle in indices.reshape(-1, 3):
        a, b, c = triangle.tolist()
        for i in (a, b, c):
            parent.setdefault(i, i)
        for i in (b, c):
            x, y = root(a), root(i)
            if x != y:
                parent[max(x, y)] = min(x, y)
    groups = {}
    for i in parent:
        groups.setdefault(root(i), []).append(i)
    return groups


def detect(doc, blob, cfg, include=(), *, regions=None, front_emitters=None, led_regions=None, rear_regions=None, midline=None, vehicle_bounds=None, strip_shapes=None, side_guard=None, mirror_regions=None):
    nodes = doc["nodes"]
    seen, pieces, checked = set(), [], set()
    gta = gta5_lighting(doc)
    emitters = []
    lower, upper = np.full(3, np.inf), np.full(3, -np.inf)

    def visit(i, parent, ancestor=""):
        if i in seen:
            raise ValueError("Repeated lighting scene node")
        seen.add(i)
        node = nodes[i]
        matrix = np.asarray(compose(parent, affine(node)))
        name = node.get("name", "")
        context = label_text(name)
        if not (label_roles(context) or EXCLUDE.search(context) or "marker" in context or "clearance" in context):
            # LODs, assembly groups and generic lenses do not erase a role.
            if ancestor or not GENERIC.search(context):
                context = ancestor
        if "mesh" in node and i not in cfg.get("ground_planes", []):
            mesh = doc["meshes"][node["mesh"]]
            for j, prim in enumerate(mesh["primitives"]):
                v = array(doc, blob, prim["attributes"]["POSITION"])
                if not len(v):
                    continue
                pts = v @ matrix[:3, :3].T + matrix[:3, 3]
                if not np.isfinite(pts).all():
                    raise ValueError("Invalid source position")
                np.minimum(lower, pts.min(0), out=lower)
                np.maximum(upper, pts.max(0), out=upper)
                mat = doc["materials"][prim["material"]] if "material" in prim else {}
                label = " ".join((name, mesh.get("name", ""), mat.get("name", "")))
                text = label_text(label)
                hints = label_roles(text)
                if ancestor and not hints and not EXCLUDE.search(text):
                    text = f"{text} {ancestor}"
                    hints = label_roles(ancestor)
                factor = any(mat.get("emissiveFactor", ()))
                emission = factor or "emissiveTexture" in mat
                # A glTF emission map is multiplied by a black default factor.
                # A disabled map is distinct from an unlit diffuse-only atlas.
                strength = mat.get("extensions",{}).get("KHR_materials_emissive_strength",{}).get("emissiveStrength",1)
                # A retained GTA channel describes a function, not an instruction
                # to turn on a disabled glTF material. An ordinary diffuse-only
                # lens without a light stream may still have a recoverable mask.
                converted = gta and gta5_lighting(doc, prim) and (
                    emission or "emissiveFactor" in mat and (
                        "_GTA5_COLOUR0" in prim["attributes"] or "gta5LightChannel" in extras(prim)))
                masked = not factor and "unmappedEmission" in extras(mat) and gta5_lighting(doc, prim)
                dark = masked or ((emission or converted or mat.get("_authoredEmission"))
                                  and (strength == 0 or not factor))
                tag = source_channel(prim, converted)
                channels = channel_stream(doc, blob, prim, len(v)) if converted and not dark else None
                excluded = EXCLUDE.search(text)
                # A housing, texture or assembly name is weak evidence. Defer
                # that veto only for a real switch stream, then decide separately
                # for each connected island. A tag alone cannot override it.
                typed = channels is not None and has_switch_stream(doc, prim)
                if side_guard is not None:
                    # An explicitly authored marker or an unclassified emitter
                    # excluded by the normal selector must survive conversion.
                    if ("marker" in text or "clearance" in text or "marker" in ancestor.lower() or
                            "KHR_lights_punctual" in (node.get("extensions") or {}) or
                            (emission and excluded and not typed)):
                        side_guard["explicit"] = True
                if emission and front_emitters is not None:
                    emitters.append((prim["material"], pts.min(0), pts.max(0)))
                key = f"{i}:{j}"
                atlas = (led_regions is not None and "baseColorTexture" in mat.get("pbrMetallicRoughness", {})
                         and not EXCLUDE.search(text) and not re.sub(r"node vf [0-9]+", "", text).strip())
                rear_scan = (rear_regions is not None and "material" in prim and
                             not EXCLUDE.search(text.replace("light bar","lamp")) and
                             (emission or hints or GENERIC.search(text) or
                              "baseColorTexture" in mat.get("pbrMetallicRoughness",{}) or
                              mat.get("pbrMetallicRoughness",{}).get("baseColorFactor",[0])[0] > .1))
                if (key not in include and not masked and not rear_scan and not atlas and not typed
                        and (excluded or not (hints or GENERIC.search(text) or emission))):
                    continue
                ix = (array(doc, blob, prim["indices"]).reshape(-1)
                      if "indices" in prim else np.arange(len(v)))
                if not len(ix) or ix.size % 3 or ix.max() >= len(v) or prim.get("mode", 4) != 4:
                    raise ValueError(f"Invalid lamp triangles at {key}")
                areas = None
                if (strip_shapes is not None and emission and not hints and not EXCLUDE.search(text)
                        and not tag):
                    # Accumulate each triangle once in the oriented front view,
                    # independent of winding, shared vertices and UV seams.
                    faces = ix.reshape(-1,3)
                    a,b,c = pts[faces].transpose(1,0,2)
                    areas = np.bincount(faces[:,0], weights=abs(np.cross(b-a,c-a)[:,2])*.5,
                                        minlength=len(pts))
                for first, ids in islands(ix).items():
                    group = pts[ids]
                    channel, conflict = island_channel(tag, channels, ids)
                    function = gta5_lamp_role(channel, True)
                    veto = excluded and not (typed and function)
                    if veto and emission and side_guard is not None:
                        side_guard["explicit"] = True
                    roles = [function] if function else hints
                    ambiguous = len(roles) > 1
                    if dark or conflict or ambiguous:
                        # Keep conflicts editable. A white mask cannot settle an
                        # ambiguous function and must not turn it into a DRL.
                        pieces.append((f"{key}:{first}",label.strip(),["review"],False,
                                       group.min(0),group.max(0),prim.get("material", -1),ids,None))
                        if front_emitters is not None and emission:
                            front_emitters[prim["material"]] = False
                        continue
                    if typed and function:
                        checked.add(key)
                    if rear_scan or (typed and function and rear_regions is not None):
                        rear_regions[f"{key}:{first}"] = (prim["material"],roles,group.min(0),group.max(0),list(ids),
                                                          bool(roles or GENERIC.search(text)))
                    if key not in include and not atlas and (veto or not (roles or GENERIC.search(text) or emission)):
                        continue
                    if areas is not None and not channel:
                        strip_shapes[f"{key}:{first}"] = np.ptp(group,axis=0), areas[ids].sum()
                    pieces.append((f"{key}:{first}", label.strip(), roles, emission,
                                   group.min(0), group.max(0), prim.get("material", -1), ids, channel))
        for child in node.get("children", []):
            visit(child, matrix, context)

    for i in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(i, affine({"rotation": cfg["orientation"]}))
    span = upper - lower
    if not np.isfinite(span).all() or min(span) <= 0:
        return {}
    if rear_regions is not None:
        for key in list(rear_regions):
            idx,roles,lo,hi,ids,hint=rear_regions.pop(key)
            x,y,z=((lo+hi)*.5-lower)/span
            w,h,d=(hi-lo)/span
            if ((z>.76 or ("brake" in roles and z>.62 and y>.65)) and .25<y<.97 and h<.26 and d<.24 and
                    not set(roles)-{"tail","brake"} and (hint or any(doc["materials"][idx].get("emissiveFactor",())) or
                    (w>.02 and w>h and h<.12 and d<.1))):
                rear_regions[key]=(idx,roles,ids,x,y,z,w,h,hint)
    if front_emitters is not None:
        # Use the same oriented vehicle space as joint detection. A strip
        # spanning both sides is valid. Never retint a shared rear/interior slot.
        for idx, lo, hi in emitters:
            center = ((lo + hi) / 2 - lower) / span
            front = center[2] < .25 and .16 < center[1] < .89 and (hi-lo)[2] < .35*span[2]
            front_emitters[idx] = front_emitters.get(idx, True) and bool(front)
    # Split by connected region before clustering LED pieces and UV seams
    # within the same primitive, side and end. Keep continuous strips intact.
    clusters = {}
    middle = (upper + lower) / 2
    if vehicle_bounds is not None:
        vehicle_bounds.extend((lower,upper))
    if midline is not None:
        midline.append(float(middle[0]))
    for key, label, roles, emission, lo, hi, material, ids, channel in pieces:
        if (mirror_regions is not None and emission and (not roles or roles==["indicator"])
                and material>=0 and not channel):
            # Consider otherwise discarded islands individually before grouping
            # strips with unrelated dashboard and door trim on the same atlas.
            from mirror_emitters import ribbon
            candidate = ribbon(lo,hi,lower,span)
            if candidate:
                mirror_regions[key] = (material,ids,candidate,lo,hi,label)
        if side_guard is not None:
            side_guard["boxes"].append((lo,hi))
        side = -1 if hi[0]<middle[0] else 1 if lo[0]>middle[0] else 0
        # Classify disconnected islands before clustering. A side repeater
        # on the same atlas can stretch the aggregate past the front fascia.
        if led_regions is not None and material >= 0:
            x,y,z = ((lo+hi)/2-lower)/span
            front = z < .25 and .16 < y < .89 and not set(roles)-{"low","high","daytime"}
            reverse = z > .75 and .05 < y < .89 and roles == ["reverse"] and emission
            if (front or reverse) and (hi-lo)[2] < .35*span[2]:
                region = (material, {-1:"left",0:"center",1:"right"}[side], list(ids))
                if reverse or roles == ["daytime"]:
                    region += (False, roles[0])
                led_regions[key] = region
        # Do not let a mirror on the same atlas as the bumper move the
        # centre of its front indicator all the way back to the door.
        centre=(lo+hi)*.5
        repeater=roles==["indicator"] and abs(centre[2]-middle[2])<=.25*span[2]
        region = (key.rsplit(":",1)[0], side, centre[2] < middle[2], repeater, tuple(roles), channel)
        if region in clusters:
            old, a, b, *_, prev = clusters[region]
            if strip_shapes is not None and key in strip_shapes and old in strip_shapes:
                # Duplicate positions at UV seams often split the front, back
                # and edges of one ribbon. Test the full projected silhouette.
                area = strip_shapes.pop(key)[1] + strip_shapes.pop(old)[1]
                strip_shapes[min(old,key)] = np.maximum(hi,b)-np.minimum(lo,a),area
            prev.extend(ids)
            ids = prev
            key, lo, hi = min(key, old), np.minimum(lo,a), np.maximum(hi,b)
        clusters[region] = key, lo, hi, label, roles, emission, material, channel, ids
    result = {}
    for key, lo, hi, label, roles, emission, material, channel, ids in clusters.values():
        center = (lo + hi) / 2
        x, y, z = (center - lower) / span - .5
        front = z < 0
        side = "center" if lo[0] <= (upper[0]+lower[0])/2 <= hi[0] else "left" if x < 0 else "right"
        role = roles[0] if len(roles) == 1 else "review"
        plausible = (abs(z) > .25 and -.34 < y < .39 and
                     ((hi-lo)/span)[2] < .35 and
                     (role in ("fog", "indicator") or front == (role in ("low","high","daytime"))))
        # Side repeaters and mirror-mounted indicators often have the
        # same channel ID as the front signal. Keep the two owners distinct.
        if (role=="indicator" and emission and abs(x)>.31 and abs(z)<=.25 and
                -.32 < y < .39 and ((hi-lo)/span)[2] < .15):
            role,plausible = "side",True
        if not plausible or role == "review":
            if (not roles or roles==["review"]) and not plausible and key.rsplit(":",1)[0] not in include and abs(z)<.25:
                continue
            role = "review"
        if strip_shapes is not None and role=="low" and emission:
            strip_shapes[key] = hi-lo, None
        if regions is not None:
            regions[key] = ids
        result[key] = dict(label=label, role=role, side=side, position=center.tolist(),
                           yaw=0. if front else 180., material=material,
                           confidence="low" if role=="review" else "high" if emission else "medium")
        if gta:
            result[key]["sourceChannel"] = channel
            if channel and key.rsplit(":",1)[0] in checked and gta5_lamp_role(channel, front):
                result[key]["verifiedSwitch"] = True
        if roles == ["review"]:
            result[key]["unresolved"] = True
    return result


def free_side_markers(fragment, bones, placement, detected):
    """Check post-fit marker positions against all possible imported lamp regions.

    A broad-phase intersection is a veto, never a reason to remove a light.
    Invert the same placement used by the emitter layout. Bounds include
    unclassified material islands and disconnected chips before clustering.
    """
    guard = detected.get("sideGuard")
    if not guard or guard.get("explicit") or not guard["boxes"] or len(detected["bounds"])!=2:
        return set()
    markers = [b for b in bones if b["name"].startswith(("marker_ls","marker_rs"))
               and not b["name"].endswith("_glass")]
    if not markers:
        return set()
    from physics_pose import frames
    world = frames(fragment,bones)
    inverse = np.linalg.inv(placement)
    lo,hi = detected["bounds"]
    mid = (lo+hi)*.5
    width = hi[0]-lo[0]
    boxes = np.asarray(guard["boxes"])
    clear = set()
    for b in markers:
        x,y,z = world[b["index"],3,:3]
        p = (inverse @ np.array([x,z,-y,1.]))[:3]
        # Only the outer rear quarter, with a full tenth of the vehicle
        # width clear around the contact. Preserve uncertain or mixed optics.
        side = -1 if b["name"].startswith("marker_l") else 1
        if not (side*(p[0]-mid[0])>width*.25 and p[2]>(hi[2]+mid[2])*.5
                and lo[1]<p[1]<(hi[1]+mid[1])*.5):
            continue
        distance = np.maximum(0,np.maximum(boxes[:,0]-p,p-boxes[:,1]))
        if np.all(np.linalg.norm(distance,axis=1)>width*.1):
            clear.add(b["name"])
    return clear


def running_pair(lamps, regions, led, shapes, bounds, rows, overrides):
    """Find a unique mirrored pair of unlabelled strips beside real headlamps."""
    if not shapes or len(bounds)!=2 or any(l["role"]=="daytime" for l in lamps.values()):
        return ()
    lower, upper = bounds
    span = upper-lower
    beams = [(lamps[k],size) for k,(size,area) in shapes.items()
             if area is None and rows[lamps[k]["material"]]["role"]=="light"]
    candidates = {}
    for key, (size, area) in shapes.items():
        lamp = lamps.get(key)
        if area is None or not lamp or key not in led or len(led[key][2])!=len(regions[key]):
            continue  # no inference across disconnected or clustered chips
        side = lamp["side"]
        row = rows[lamp["material"]]
        if (side=="center" or lamp["role"]!="review" or row["role"]!="light"
                or row.get("authoredEmission") or row["name"] in overrides
                or min(row["emission"])<=0 or len(set(row["emission"]))!=1
                or not binding_name(dict(lamp,role="daytime"),rows)):
            continue
        # A long narrow band, or a bent ribbon with low projected fill.
        # Solid bulbs, full lens faces and small badges are not strips.
        w,h,_ = size
        if (area<=0 or w<.04*span[0] or w>.28*span[0] or h>.25*span[1]
                or (w<4*h and area>.4*w*h)):
            continue
        center = np.asarray(lamp["position"])
        # Compare the gap between the two boxes, not the distance to the
        # beam centre. A running strip often sits along the top of a lens.
        if any(beam["side"]==side and np.all(abs(center-beam["position"])<=(size+extent)/2+.05*span)
               for beam,extent in beams):
            candidates.setdefault(side,[]).append((key,center,size))
    if any(len(candidates.get(s,()))!=1 for s in ("left","right")):
        return ()
    left,a,u = candidates["left"][0]
    right,b,v = candidates["right"][0]
    reflected = a.copy()
    reflected[0] = lower[0]+upper[0]-a[0]
    if np.any(abs(reflected-b)>.02*span) or np.any(abs(u-v)>.2*np.maximum(u,v)+.005*span):
        return ()
    return left,right


def neutral_clusters(regions, led, neutral):
    """Collect complete, UV-verified light clusters once for both decisions."""
    # A missing UV island or a coloured neighbour within the clustered
    # primitive disqualifies the entire lamp, even if its largest face is white.
    covered = {}
    for key in neutral:
        idx, side, ids, *_ = led[key]
        covered.setdefault((key.rsplit(":",1)[0],idx,side),set()).update(ids)
    qualified = {}
    for key in regions:
        if key not in neutral:
            continue
        idx,side = led[key][:2]
        ids = covered.get((key.rsplit(":",1)[0],idx,side))
        if ids and ids==set(regions[key]):
            qualified[key] = idx,side,regions[key]
    return qualified


def secondary_running_pair(lamps, regions, clusters, shapes, bounds, rows, overrides):
    """Extra, fully mapped ribbons, independent of the primary daytime source."""
    if not shapes or {l["side"] for l in lamps.values() if l["role"]=="daytime"}!={"left","right"}:
        return ()
    qualified = {key:clusters[key] for key in shapes if key in lamps and key in clusters
                 and lamps[key]["role"]=="review"}
    if not qualified:
        return ()
    # Reuse the primary test for opposed sides, width, projected fill,
    # matching extents, uniqueness and proximity to actual left/right beams.
    other = {k:v for k,v in lamps.items() if v["role"]!="daytime"}
    return running_pair(other,regions,qualified,shapes,bounds,rows,overrides)


def summary(lamps):
    from collections import Counter
    counts = Counter(l["role"] for l in lamps.values())
    detail = ", ".join(f"{r}: {n}" for r, n in sorted(counts.items())) or "no candidates"
    return f"Lamp candidates ({detail}). Check Vehicle > Lighting for missing or ambiguous groups."


def single_optics(lamps, switches, records):
    """Single visible pair, no independent high sockets. Not proof of a high-beam switch."""
    if not switches or any(item.get("role")=="high" for item in lamps.values()):
        return {}
    origins = {row[0]:row[3] for row in records.values()}
    if any(name.startswith("headlight_hi_") for name in origins):
        return {}
    found = {}
    for key, decision in switches.items():
        lamp = lamps.get(key,{})
        side = lamp.get("side")
        if (lamp.get("role")!="low" or side not in ("left","right") or lamp.get("explicit")
                or not lamp.get("verifiedSwitch") or decision.get("mode")!="switch"):
            continue
        joint = "headlight_"+side[0]
        if (decision.get("requested")==decision.get("joint")==joint
                and lamp.get("sourceChannel")==decision.get("channel") in (1,2)
                and origins.get(joint) in ("Imported joint","Detected geometry")):
            found[key] = "headlight_hi_"+side[0]
    return found if len(found)==2 and len(set(found.values()))==2 else {}


def diagnostics(lamps, *, rows=None, regions=None, shared_beams=()):
    from collections import Counter
    if rows is None or regions is None:
        counts = Counter(joint_name(lamp) for lamp in lamps.values())
    else:
        # Count independent projector candidates. A cover shares the role but
        # has a distinct glass socket. An unresolved top-priority tie stays visible.
        counts = Counter(binding_name(lamp,rows) for lamp in lamps.values())
        selected = bindings(lamps,rows,(),regions,offline=True)
        for mapping in selected.values():
            for joint in set(mapping.values()):
                counts[joint] = 1
    for lamp in lamps.values():
        if lamp.get("combinedTurn") and lamp["role"]=="brake" and lamp["side"] in ("left","right"):
            counts["indicator_"+lamp["side"][0]+"r"] += 1
    notes = []
    for side in ("l","r"):
        for stem in ("headlight","taillight","headlight_hi","brakelight","reversinglight","indicator"):
            for end in (("f","r") if stem=="indicator" else ("",)):
                name = stem+"_"+side+end
                if counts[name]==0 and name not in shared_beams:
                    notes.append(f"{name}: no candidate. Inspect source groups or include a mesh.")
                elif counts[name]>1:
                    notes.append(f"{name}: multiple candidates. Check covers and shared materials.")
    if any(l["role"] in ("fog","daytime") for l in lamps.values()):
        notes.append("Daytime switching requires a dedicated joint. Fog projection is preview only.")
    return [summary(lamps), *notes, "Light projection and switching require native validation."]


def joint_name(lamp):
    """Match the named primary skeleton, never a fixed donor joint number."""
    suffix = {"left":"l", "right":"r"}.get(lamp["side"])
    prefix = {"low":"headlight", "high":"headlight_hi", "brake":"brakelight",
              "tail":"taillight", "reverse":"reversinglight", "indicator":"indicator"}.get(lamp["role"])
    if lamp["side"]=="center" and lamp["role"] in ("brake","tail"):
        return prefix+"_m"
    if suffix and lamp["role"]=="daytime":
        return "drlight_"+suffix+"f"
    if suffix and lamp["role"]=="side":
        return "indicator_"+suffix+"m"
    if not suffix or not prefix:
        return None
    if prefix == "indicator":
        suffix += "f" if lamp["yaw"] == 0 else "r"
    return prefix+"_"+suffix


def prefer_source_channels(doc, lamps, regions, manual, overrides):
    """Rank competing GTA V emitters only. Leave manual or uncertain groups alone."""
    # Older first-party lamp lists were saved before sourceModel existed.
    if doc.get("asset", {}).get("generator") != "Vehicle Forge" and not gta5_lighting(doc):
        return lamps
    expected = {"low":(1,2), "tail":(3,4), "indicator":(5,6,7,8),
                "brake":(9,10), "reverse":(12,13)}
    groups = {}
    edited = {pair for pair,_,_,_ in manual.values()}
    for key, lamp in lamps.items():
        joint = joint_name(lamp)
        if joint and lamp["role"] in expected:
            groups.setdefault(joint,[]).append(key)
    selected = lamps.copy()
    for keys in groups.values():
        if len(keys)<2:
            continue
        scores = {}
        for key in keys:
            i,j,_ = map(int,key.split(":"))
            if (i,j) in edited:
                scores.clear()
                break
            prim = doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
            channel = source_channel(prim, True, lamps[key])
            material = doc["materials"][prim["material"]]
            if material.get("_authoredEmission") or material.get("name") in overrides:
                scores.clear()
                break
            if channel in expected[lamps[key]["role"]]:
                mat = doc["materials"][lamps[key]["material"]]
                scores[key] = ("emissiveTexture" in mat, len(regions[key]))
        if scores:
            best = max(scores.values())
            winners = [k for k in scores if scores[k]==best]
            if len(winners)==1:
                for key in keys:
                    if key!=winners[0] and lamps[key]["material"]>=0:
                        # Keep covers available for their separate glass joint.
                        if doc["materials"][lamps[key]["material"]].get("alphaMode")!="BLEND":
                            selected.pop(key)
    return selected


def binding_name(lamp, rows):
    """Classify a single lamp independently of competing projector origins."""
    name = joint_name(lamp)
    if not name or lamp["material"] < 0:
        return None
    surface = "light" if lamp.get("manual") else rows[lamp["material"]]["role"]
    if surface == "glass":
        return name+"_glass"
    if surface == "light" and lamp.get("verifiedSwitch"):
        return name
    if surface not in ("light","matte","gloss","accent") or re.search(
            "glass|cover|housing|case|lens|carbon|plastic",lamp.get("label",""),re.I):
        return None
    return name


def bindings(lamps, rows, skeleton, regions, *, offline=False):
    """Match unique emitters and covers separately, preserving ambiguous geometry."""
    from collections import Counter, defaultdict
    joints = None if offline else Counter(b["name"] for b in skeleton)
    candidates = defaultdict(list)
    from emitter_layout import OPTIONAL
    covers = {} if offline else {b["name"]:[c["name"] for c in skeleton if c.get("parent")==b.get("index")]
                                for b in skeleton if b["name"] in OPTIONAL}
    for key, lamp in lamps.items():
        name = binding_name(lamp, rows)
        if not name:
            continue
        joint = name.removesuffix("_glass")
        if joint in OPTIONAL and not offline and covers.get(joint)!=[joint+"_glass"]:
            continue
        if offline or joints[name] == 1:
            light = bool(lamp.get("manual")) or rows[lamp["material"]]["role"]=="light"
            # An explicit user-assigned island wins over a nearby automatically
            # inferred light. Keep equal-priority ambiguities unbound.
            candidates[name].append(((lamp.get("explicit", False), light),key))
    result = {}
    for name, options in candidates.items():
        best = max(priority for priority,_ in options)
        keys = [k for priority,k in options if priority==best]
        if len(keys) != 1:
            continue
        key = keys[0]
        node, primitive, _ = map(int,key.split(":"))
        target = result.setdefault((node,primitive),{})
        for vertex in regions[key]:
            if vertex in target:
                raise ValueError("Overlapping lamp regions")
            target[vertex] = name
    return result


def partition(indices, mapping, default):
    if not mapping:
        return {default:indices}
    groups = {}
    for i in range(0,len(indices),3):
        triangle = indices[i:i+3]
        names = {mapping.get(v,default) for v in triangle}
        if len(names)!=1:
            raise ValueError("Triangle crosses lamp joint boundaries")
        groups.setdefault(names.pop(),[]).extend(triangle)
    return groups


def is_lamp_joint(name):
    return bool(re.fullmatch(r"(?:(?:headlight(?:_hi)?|taillight|brakelight|reversinglight)_[lr]|indicator_[lr][fr])(?:_glass)?",name))


def check_lamp_sections(v, group, materials, joints, layout):
    import struct
    from vehicle_glass import is_glass
    active = set()
    for slot, bone in enumerate(joints):
        name, parent, _ = layout[bone]
        if not is_lamp_joint(name) and not re.fullmatch(
                r"(?:indicator_[lr](?:m|[mrf][12])|drlight_(?:[lr]f|mf[123]?)|(?:brake|tail|reversing)light_m[12]?)(?:_glass)?",name):
            continue
        cover = name.endswith("_glass")
        if cover and (parent >= len(layout) or layout[parent][0] != name[:-6]):
            raise ValueError(f"Invalid lamp cover parent for {name}")
        material, = struct.unpack_from("<H",v,materials+2*slot)
        if cover != is_glass(v,group,material):
            raise ValueError(f"Incorrect lamp cover shader for {name}")
        active.add(name)
    return active

def fit_emitters(doc, blob, cfg, lamps, regions, *, bounds=None):
    """Use projected triangle area, independent of vertex density and winding."""
    import emitter_groups
    assemblies = emitter_groups.candidates(lamps, cfg, doc)
    samples = {}
    grouped = {}
    for key in lamps:
        lamps[key].pop("projectionAssembly", None)
        lamps[key].pop("projectionLocal", None)
        grouped.setdefault(tuple(map(int,key.split(":")[:2])), []).append(key)

    def visit(i, parent):
        node = doc["nodes"][i]
        matrix = np.asarray(compose(parent, affine(node)))
        if "mesh" in node:
            for j, prim in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
                keys = grouped.get((i,j))
                if not keys:
                    continue
                vertices = array(doc, blob, prim["attributes"]["POSITION"])
                points = vertices @ matrix[:3,:3].T + matrix[:3,3]
                ix = array(doc,blob,prim["indices"]) if "indices" in prim else np.arange(len(points))
                faces = ix.reshape(-1,3)
                owner = np.full(len(points), -1)
                for k, key in enumerate(keys):
                    owner[regions[key]] = k
                tags = owner[faces]
                valid = (tags[:,0]>=0) & (tags==tags[:,:1]).all(axis=1)
                triangles = points[faces[valid]]
                normals = np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
                # A side-facing surface has zero front-view area. Its centre
                # still has to follow the triangles left after manual edits.
                areas = np.linalg.norm(normals, axis=1)
                normals *= np.sign(normals[:,2,None])
                centers = triangles.mean(axis=1)
                groups = tags[valid,0]
                weights = np.bincount(groups,weights=normals[:,2],minlength=len(keys))
                def sums(values):
                    return np.column_stack([np.bincount(groups,weights=v,minlength=len(keys))
                                            for v in values.T])
                totals = sums(centers * normals[:,2,None])
                directions = sums(normals)
                for k,key in enumerate(keys):
                    lamp = lamps[key]
                    if not joint_name(lamp) and lamp["role"] not in ("daytime","fog","brake","tail"):
                        continue
                    if not weights[k]:
                        owned = groups == k
                        if areas[owned].sum() > 0:
                            lamp["position"] = np.average(centers[owned], axis=0, weights=areas[owned]).tolist()
                        else:
                            retained = points[regions[key]]
                            if len(retained):
                                lamp["position"] = ((retained.min(0) + retained.max(0)) * .5).tolist()
                        continue
                    lamp["position"] = (totals[k]/weights[k]).tolist()
                    if key in assemblies:
                        selected = (groups==k) & (normals[:,2]>0)
                        samples[key] = (triangles[selected], weights[k], lamp["position"])
                    if (lamp["role"]=="tail" and lamp.get("side")=="center"
                            and not lamp.get("explicit") and bounds is not None):
                        from bilateral_lens import bilateral_tail
                        mask = groups==k
                        pair = bilateral_tail(faces[valid][mask],triangles[mask],bounds)
                        if pair:
                            lamp["tailPair"] = pair
                    rear = lamp["role"] in ("tail","brake","reverse") or lamp["yaw"]==180.
                    x,y,z = directions[k] * (1 if rear else -1)
                    lamp["aim"] = float(np.degrees(np.arctan2(x,-z)))
                    lamp["pitch"] = float(np.degrees(np.arctan2(y,np.hypot(x,z))))
        for child in node.get("children",()):
            visit(child,matrix)

    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        visit(i,affine({"rotation":cfg["orientation"]}))
    emitter_groups.mark(lamps, assemblies, samples)
