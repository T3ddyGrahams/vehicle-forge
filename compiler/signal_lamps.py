"""Compile native switching independently from projector and cover placement.

Only verified functions use the state-dependent family. Static artwork, authored
colour edits, reflectors and the original lamp covers keep their own material.
"""
from collections import Counter

from vehicle_lighting import binding_name, joint_name
from source_lamps import gta5_lamp_role, gta5_lighting, source_channel


FAMILY = "29648098"
NATIVE = "Native switch"


def _moving_owner(name, skeleton):
    # A door skin and its mirror can be siblings under the same hinge.
    # Resolve the shared root, including the direct single-joint layouts.
    found = None
    for _ in range(len(skeleton)+1):
        key = name.casefold()
        if key.startswith(("door_dside_", "door_pside_")) or key in ("bonnet","boot"):
            found = key
        parent = skeleton.get(name,{}).get("parent")
        if parent is None or parent not in skeleton:
            return found
        name = skeleton[parent]["name"]
    raise ValueError("Circular light joint ancestry")


def socket(name, owner, points, moving):
    """Select a surface controller only. Do not duplicate or move a projector.

    A factory auxiliary pair can be named _m and _m1, or _m1 and _m2.
    Numeric suffixes do not encode side. A single centred taillight strip
    can instead share one running-light state on the same panel.
    """
    import math
    import re
    if not name:
        return None
    if name in points and moving.get(name)==owner:
        return name
    if re.fullmatch(r"indicator_[lr][mrf]", name):
        options = [k for k in (name+"1",name+"2") if k in points and moving.get(k)==owner]
        return options[0] if len(options)==1 else None
    pair = re.fullmatch(r"(reversinglight|brakelight|taillight)_([lr])", name)
    # A continuous centre stop strip can use the first of a confirmed
    # pair of auxiliary stop controllers on its own panel. Do not split
    # its triangles or infer a new independent damage or projection state.
    centre_stop = name=="brakelight_m"
    if not pair and not centre_stop:
        return None
    stem = "brakelight" if centre_stop else pair[1]
    if stem=="taillight" and moving.get("taillight_m")==owner:
        # Some lids have a single bilateral running-light strip. Reuse
        # only that function, with no side-specific damage or extra beam.
        centre = points.get("taillight_m")
        if (centre is not None and len(centre)==3 and all(map(math.isfinite,centre))
                and abs(centre[0])<=.001 and not any(
                    key.startswith("taillight_") and key!="taillight_m"
                    and not key.endswith(("_glass","_mesh")) and moving.get(key)==owner
                    for key in points)):
            return "taillight_m"
    near = {}
    for suffix in ("_m","_m1","_m2"):
        key = stem+suffix
        p = points.get(key)
        if p is None or moving.get(key)!=owner:
            continue
        if len(p)!=3 or not all(map(math.isfinite,p)):
            return None
        if abs(p[0])<=.001:
            continue
        side = "l" if p[0]<0 else "r"
        if side in near:
            return None
        near[side] = key
    if len(near)!=2:
        return None
    left,right = points[near["l"]],points[near["r"]]
    if math.dist((-left[0],left[1],left[2]),right) > .05*(right[0]-left[0]):
        return None
    if centre_stop:
        return "brakelight_m1"
    return near[pair[2]]


def surface_name(lamp, primitive, gta):
    """The source circuit can span the centreline without moving its projector."""
    name = joint_name(lamp)
    if name is None and lamp["role"]=="reverse" and lamp["side"]=="center" and not lamp.get("explicit"):
        channel = source_channel(primitive, gta, lamp)
        if channel in (12,13):
            return "reversinglight_l" if channel==12 else "reversinglight_r"
    return name


def eligible(lamp, rows, primitive, gta, overrides, matched):
    row = rows[lamp["material"]]
    value = source_channel(primitive, gta, lamp)
    function = gta5_lamp_role(value,lamp["yaw"]==0)
    role = lamp["role"]
    tagged = (function and (function==role or (role=="side" and function=="indicator")))
    if role=="indicator" and lamp.get("rearIndicator") and not value and not lamp.get("manual"):
        tagged = True  # complete matching pair of rear-facing amber islands
    if role=="side" and lamp.get("mirrorIndicator") and not value and not lamp.get("manual"):
        tagged = True  # independent strip/atlas/normal and paired door evidence
    if gta and role=="side" and lamp.get("pairedIndicator"):
        tagged = True  # complete reflected geometry with the same atlas corners
    name = joint_name(lamp)
    inferred = (role=="daytime" and lamp.get("pairedDaytime") and not value
                and name and matched in (None,name) and binding_name(lamp,rows)==name)
    controlled = (row["role"]=="light" and row["name"] not in overrides and
                  not row.get("authoredEmission") and (tagged or inferred or
                  (not gta and lamp.get("confidence")=="high" and name and
                   matched in (None,name) and binding_name(lamp,rows)==name)))
    return value, bool(controlled)


def requirements(doc, cfg, rows, lighting, panels):
    """Uncollapsed surface requirements. A lens and its beam are distinct."""
    from vehicle_lighting import bindings
    from articulation import BUMPERS
    regions = lighting["regions"]
    anchors = bindings(lighting["lamps"],rows,(),regions,offline=True)
    gta = gta5_lighting(doc)
    edits = {(pair,v):item for pair,_,ids,item in lighting["manual"].values() for v in ids}
    owners = {key:role for role,parts in panels.items() if role not in BUMPERS for key in parts}
    wanted = []
    for key,lamp in lighting["all_emitters"].items():
        if lamp["material"]<0 or not regions[key]:
            continue
        node,index,_ = map(int,key.split(":"))
        pair = node,index
        first = regions[key][0]
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        primitive = mesh["primitives"][index]
        name = surface_name(lamp,primitive,gta)
        if not name:
            continue
        src = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
        edit = edits.get((pair,first))
        if edit is not None:
            if edit.get("role")=="ignore" or edit.get("mask")!=NATIVE:
                continue
        else:
            _,controlled = eligible(lamp,rows,primitive,gta,
                                    cfg.get("material_overrides") or {},anchors.get(pair,{}).get(first))
            if not controlled:
                continue
        part = owners.get(src)
        if lamp.get("pairedIndicator"):
            from signal_pairs import panel
            part = panel(lamp,src,owners)
            if part is None:
                continue
        wanted.append(dict(key=key,name=name,part=part,manual=edit is not None))
    return wanted


def _fixed_pair(stem, points, table, moving, damage):
    """Both sockets must belong to the same fixed damage region as the source."""
    import math
    sides = (stem+"_l",stem+"_r")
    if not damage or "chassis" not in points:
        return None
    shell = damage.regions[table["chassis"]["index"]]
    for name in sides:
        point = points.get(name)
        if (moving.get(name) or point is None or len(point)!=3
                or not all(map(math.isfinite,point)) or damage.regions[table[name]["index"]]!=shell):
            return None
    left,right = map(points.get,sides)
    if not left[0]<0<right[0] or math.dist((-left[0],left[1],left[2]),right)>.05*(right[0]-left[0]):
        return None
    return sides


def _fixed_stop(cfg, points, table, moving, decisions, damage, *, moving_centre=False, archive=None):
    """Share a brake state only, never relocate a projection or a lens."""
    from light_circuits import independent_stop_pair
    if "brakelight_m" in table and not (moving_centre and moving.get("brakelight_m")):
        return None
    active = {item["joint"] for item in decisions.values()
              if item["role"]=="brake" and item["joint"]==item["requested"]}
    sides = _fixed_pair("brakelight",points,table,moving,damage)
    if sides and active.issuperset(sides) and independent_stop_pair(cfg.get("donor"),archive):
        return sides[0]
    return None


def _fixed_tail(cfg, lamp, channel, points, table, moving, damage, skeleton, decisions, *, archive=None):
    """Use one verified state for an uninterrupted strip, with two origins."""
    from light_circuits import independent_tail_pair
    pair = lamp.get("tailPair")
    if not pair or any(s["role"]=="tail" and s.get("joint") for s in decisions.values()):
        return None
    sides = _fixed_pair("taillight",points,table,moving,damage)
    if not sides or set(pair)!=set(sides):
        return None
    # Moving an origin is safe only when the unique branch carries no
    # unrelated joints. A verified bare leaf or its own glass is allowed.
    for name in sides:
        children = [b for b in skeleton if b.get("parent")==table[name]["index"]]
        if children:
            if len(children)!=1 or children[0]["name"]!=name+"_glass":
                return None
            if any(b.get("parent")==children[0]["index"] for b in skeleton):
                return None
    if independent_tail_pair(cfg.get("donor"),archive):
        return sides[1 if channel==4 else 0]
    return None


def _automatic_centre(doc,cfg,manual,leds,candidates):
    if (cfg.get("import_mode")=="manual" or "KHR_lights_punctual" in (doc.get("extensions") or {})
            or "KHR_lights_punctual" in doc.get("extensionsUsed",())
            or any(cfg.get(k) for k in ("light_positions","headlamp_aim","inactive_lamp_edits"))):
        return False
    changes = (cfg.get("lighting") or {}).get("changes") or {}
    if not manual:
        return not changes
    # The source scan identifies front islands before manual edits replace
    # their grouped candidates. Its LED table also contains reverse lights.
    # Require exact source coverage and fail closed for mixed rear primitives.
    if not leds or not changes:
        return False
    rear = {k.rsplit(":",1)[0] for k,lamp in candidates.items()
            if lamp["role"] in ("tail","brake","reverse") or lamp.get("yaw")==180.}
    covered = set()
    for key,(pair,idx,ids,item) in manual.items():
        parent = "%s:%s" % pair
        edit = key if key in changes else parent
        if (parent in rear or key not in leds or changes.get(edit)!=item
                or item["role"] not in ("daytime","low","high","front","fog")):
            return False
        material,_,vertices,*flags = leds[key]
        if (idx!=material or not ids or set(ids)!=set(vertices)
                or (len(flags)>1 and flags[1]!="daytime")):
            return False
        covered.add(edit)
    return covered==changes.keys()


def _attach_lenses(doc, rows, rig, damage, owners, decisions, table, moving, manual, slots):
    """Use a verified lamp cover only for a geometrically matched whole lens."""
    if damage is None or not getattr(rig,"pane_lenses",None):
        return
    from vehicle_glass import GLASS_SHADER
    edited = {pair for pair,_,_,_ in manual.values()}

    def filtered(source):
        node,index = source
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        ids = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        i = ids.index(index)
        return (node,i),mesh["primitives"][i]

    for lens,emitter in rig.pane_lenses.items():
        part = rig.selected.get(lens)
        if part not in rig.joints or part!=rig.selected.get(emitter):
            continue
        pair,prim = filtered(lens)
        light,source = filtered(emitter)
        if (pair in edited or light in edited or owners.get(pair) or slots.get(pair)
                or rows[prim["material"]]["shader"]!=f"{GLASS_SHADER:08x}"):
            continue
        # A partial assignment or two functions on this source primitive
        # cannot safely identify one native parent for the whole cover.
        prefix = "%s:%s:" % light
        matches = [v for k,v in decisions.items() if k.startswith(prefix)]
        targets = {v["joint"] for v in matches}
        if len(targets)!=1 or None in targets or any(v.get("sharedSwitch") for v in matches):
            continue
        target, = targets
        cover = target+"_glass"
        assignment = owners.get(light,{})
        if (len(assignment)!=doc["accessors"][source["attributes"]["POSITION"]]["count"]
                or set(assignment.values())!=targets or cover not in table
                or table[cover]["parent"]!=table[target]["index"]
                or table[cover]["index"] not in damage.regions
                or moving.get(cover)!=_moving_owner(rig.joints[part],table)):
            continue
        count = doc["accessors"][prim["attributes"]["POSITION"]]["count"]
        owners[pair] = dict.fromkeys(range(count),cover)
        for record in matches:
            record["lensJoint"] = cover


def _split_switches(doc,candidates,regions,rig):
    """Split a clustered light by the physical owners of its complete islands.

    Detection deliberately combines LED chips by side and function. On a
    liftgate the same signal can span a fixed wing and a moving lid. Keep
    one source projector and its original key. Each detached section needs
    its own compatible switch, or it remains unlit on its assigned parent.
    """
    inserts = getattr(rig,"fixed_glass",{})
    if not inserts:
        return candidates,regions
    lamps,sections = dict(candidates),dict(regions)
    for key,lamp in candidates.items():
        node,index,_ = map(int,key.split(":"))
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        src = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
        if src not in inserts or lamp.get("pairedIndicator"):
            continue
        base = rig.joints.get(rig.selected.get(src),"chassis")
        groups = {}
        for v in regions[key]:
            groups.setdefault(inserts[src].get(v,base),[]).append(v)
        if len(groups)<2:
            continue
        # The original projector belongs to the primary surface regardless
        # of source vertex order. Extra switch IDs are for diagnostics only.
        primary = base if base in groups else next(iter(groups))
        sections[key] = groups.pop(primary)
        for ids in groups.values():
            subkey = next((f"{node}:{index}:{v}" for v in ids
                           if f"{node}:{index}:{v}" not in sections),None)
            if subkey is None:
                raise ValueError("Overlapping movable light assignments")
            lamps[subkey] = lamp
            sections[subkey] = ids
    return lamps,sections


def _running_outlines(doc,cfg,candidates,regions,decisions,explicit,points,moving,skeleton,rig,damage,*,archive=None):
    """Use a separate verified contact on each housing or leave both strips intact."""
    if not rig or not damage or cfg.get("import_mode")=="manual":
        return {}
    from light_circuits import secondary_daytime, shared_daytime
    pair = secondary_daytime(cfg.get("donor"),skeleton,archive)
    shared = False
    if not pair:
        # A proven separate indicator pair frees the existing daytime
        # switches for the full white strip, without another projector.
        from front_contacts import CONTACTS
        if {v["contact"]:v["joint"] for v in decisions.values() if v.get("contact")}==CONTACTS:
            pair = {n:n for n in ("drlight_lf","drlight_rf")}
        else:
            if any(not l.get("neutralDaytime") for l in candidates.values() if l.get("secondaryRunning")):
                return {}
            pair = shared_daytime(cfg.get("donor"),decisions,cfg,archive,
                                  joints=(b["name"] for b in skeleton))
            if not pair:
                return {}
        shared = True
    primary = {(v["joint"],v["channel"]) for v in decisions.values()
               if v["mode"]=="switch" and v["role"]=="daytime" and v["joint"]==v["requested"]}
    if primary!={("drlight_lf",14),("drlight_rf",15)}:
        return {}
    targets = {}
    for key,lamp in candidates.items():
        if not lamp.get("secondaryRunning"):
            continue
        node,index,_ = map(int,key.split(":"))
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        source = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
        main = joint_name(dict(lamp,role="daytime"))
        target = pair.get(main)
        part = rig.joints.get(rig.selected.get(source),"chassis")
        if (lamp.get("explicit") or lamp["role"]!="review" or target not in points
                or (not shared and target+"_glass" not in points) or moving.get(target) or moving.get(main)
                or part!="chassis" or source in rig.fixed_glass or source in rig.panes
                or any(((node,index),v) in explicit for v in regions[key])
                or any(k in cfg.get(field,{}) for k in (key,"joint:"+target)
                       for field in ("light_positions","headlamp_aim","inactive_lamp_edits"))):
            return {}
        targets[key] = target
    return targets if len(targets)==2 and set(targets.values())==set(pair.values()) else {}


def resolve(doc, cfg, donor, appearance, detected, anchors, slots, skeleton, rig, damage,
            *, sections=None, archive=None):
    """Resolve the same contact opportunities in a trial, preview and native export.

    A trial can read verified tiers straight from the active game. Never use a
    previous selection's configuration to select a candidate's electrical circuit.
    """
    import mirror_contacts
    candidates,regions = detected["all_emitters"],detected["regions"]
    if donor and cfg.get("donor")!=donor:
        cfg = dict(cfg,donor=donor)
    contacts = mirror_contacts.plan(doc,cfg,candidates,regions,rig,damage,donor,archive=archive)
    return surfaces(doc,cfg,appearance,candidates,regions,anchors,detected["rear"],detected["manual"],
                    slots,skeleton,rig,damage,contacts=contacts,sections=sections,archive=archive,
                    leds=detected.get("leds"))


def surfaces(doc, cfg, appearance, candidates, regions, anchors, automatic, manual,
             slots, skeleton, rig=None, damage=None, *, contacts=None, sections=None, archive=None, leds=None):
    """Split only selected triangles, allowing several chips per native output."""
    from light_assignments import surface_bindings
    owners = surface_bindings(anchors,automatic,manual)
    candidates,regions = _split_switches(doc,candidates,regions,rig)
    roles = Counter(b["name"] for b in skeleton)
    table = {k:b for b in skeleton if roles[b["name"]]==1
             for k in (b["name"],b["index"])}
    points = {b["name"]:b.get("pivot") for b in skeleton if b["name"] in table and
              (damage is None or b["index"] in damage.regions)}
    moving = ({name:_moving_owner(name,table) for name in points
               if name.startswith(("indicator_","headlight_","drlight_","reversinglight_",
                                   "brakelight_","taillight_"))} if rig is not None else {})
    rows,materials = appearance["automotive"],appearance["materials"]
    explicit = {(pair,v):item for pair,_,ids,item in manual.values() for v in ids}
    overrides = cfg.get("material_overrides") or {}
    gta = gta5_lighting(doc)
    variants, decisions = {}, {}
    if not contacts and not manual:
        from front_contacts import plan as front_contacts
        contacts = front_contacts(doc,cfg,rows,candidates,regions,anchors,rig,damage,skeleton,slots,
                                  archive=archive)
    requested = {k for k,item in explicit.items() if item.get("role")!="ignore"
                 and item.get("mask")==NATIVE}
    items = candidates.items()
    auto_centre = _automatic_centre(doc,cfg,manual,leds,candidates)
    missing_stop = "brakelight_m" not in table or (auto_centre and moving.get("brakelight_m"))
    if missing_stop and "brakelight_l" in points and "brakelight_r" in points:
        # A missing fixed centre can only share an already assigned pair.
        items = sorted(items,key=lambda item: joint_name(item[1])=="brakelight_m")
    strips = [key for key,lamp in candidates.items() if lamp.get("tailPair")
              and lamp["material"]>=0 and rows[lamp["material"]]["role"]=="light"]
    strip = strips[0] if (auto_centre and len(strips)==1 and roles["taillight_m"]==0) else None
    if strip:
        # An independently assigned side is always more specific than the
        # inferred origins of a single bilateral surface.
        items = sorted(items,key=lambda item:item[0]==strip)
    outlines = None
    if any(lamp.get("secondaryRunning") for lamp in candidates.values()):
        items = sorted(items,key=lambda item: bool(item[1].get("secondaryRunning")))
    for key, lamp in items:
        node, index, _ = map(int,key.split(":"))
        pair = node,index
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        prim = mesh["primitives"][index]
        src = lamp["material"]
        if src<0 or not regions[key]:
            continue
        row = rows[src]
        name = surface_name(lamp,prim,gta)
        role = lamp["role"]
        matched = anchors.get(pair,{})
        value,controlled = eligible(lamp,rows,prim,gta,overrides,matched.get(regions[key][0]))
        if lamp.get("secondaryRunning"):
            if outlines is None:
                outlines = _running_outlines(doc,cfg,candidates,regions,decisions,explicit,points,moving,
                                             skeleton,rig,damage,archive=archive)
            if key not in outlines:
                continue
            name,role,controlled = outlines[key],"daytime",True
        source_pair = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
        owner = None
        paired = lamp.get("pairedIndicator")
        if paired:
            from signal_pairs import panel
            if (not controlled or rig is None or damage is None or source_pair in rig.panes
                    or source_pair in rig.fixed_glass or source_pair in rig.static_vertices
                    or owners.get(pair) or slots.get(pair)
                    or any((pair,v) in explicit for v in regions[key])):
                continue
            part = rig.joints.get(panel(lamp,source_pair,rig.selected))
            if part not in points or not _moving_owner(part,table):
                continue
            owner = _moving_owner(part,table)
        elif rig is not None:
            part = rig.joints.get(rig.selected.get(source_pair),"chassis")
            # A single indexed surface can carry both lid and wing lamps.
            # Resolve this island before selecting its electrical socket.
            inserts = getattr(rig,"fixed_glass",{}).get(source_pair)
            if inserts:
                part = inserts.get(regions[key][0],part)
            owner = _moving_owner(part,table)
        target = socket(name,owner,points,moving) if rig is not None else (name if name in points else None)
        shared = bool(lamp.get("secondaryRunning") and name in ("drlight_lf","drlight_rf"))
        if (target is None and name in ("brakelight_m","taillight_m") and controlled
                and not lamp.get("explicit") and rig is not None and part=="chassis" and owner is None
                and source_pair not in getattr(rig,"fixed_glass",{})
                and not any((pair,v) in explicit for v in regions[key])):
            if name=="brakelight_m" and roles[name]<=1:
                certain = value==11 if gta else lamp.get("confidence")=="high"
                target = _fixed_stop(cfg,points,table,moving,decisions,damage,
                                     moving_centre=auto_centre and certain,archive=archive)
            elif name=="taillight_m" and key==strip:
                target = _fixed_tail(cfg,lamp,value,points,table,moving,damage,skeleton,decisions,archive=archive)
            shared = target is not None
        contact = (contacts or {}).get(key)
        if (contact and target is None and controlled and name
                and ((owner and role=="side") or
                     (not owner and role=="indicator" and rig is not None and part=="chassis"
                      and name in ("indicator_lf","indicator_rf")))
                and contact["contact"] in (name,name+"1") and contact["joint"] in points
                and _moving_owner(contact["joint"],table)==owner
                and not any((pair,v) in explicit for v in regions[key])):
            target = contact["joint"]
        compatible = target is not None
        if paired and not compatible:
            # The isolated insert still belongs on the opposite door. Keep
            # its original trim material when that mirror has no switch.
            owners[pair] = dict.fromkeys(regions[key],part)
            decisions[key] = dict(joint=None,requested=name,role=role,channel=None,
                                  pairedFrom=paired["source"],mode="unlit",slot=prim["material"])
            continue
        # Repeated functions can occur on adjacent panels. A native switch
        # on one of them must not drag the other panel's geometry along.
        red_mask = lamp.get("redMaskSha256") if compatible and controlled and role in ("tail","brake") else None
        for v in regions[key]:
            # A cover or static edit may have a projector anchor too. It must
            # stay on the original panel if that anchor is on a different one.
            prior = owners.get(pair,{}).get(v)
            if prior and (prior not in points or moving.get(prior)!=owner):
                del owners[pair][v]
            user = explicit.get((pair,v))
            if user is not None:
                if (pair,v) not in requested:
                    continue
                # Two explicitly selected chips may share one controller
                # even if neither can uniquely position a projector.
                if not compatible or matched.get(v) not in (None,name):
                    continue
                requested.remove((pair,v))
            elif not controlled:
                continue
            if not compatible:
                if lamp.get("pairedDaytime") or (role in ("daytime","low","tail") and name not in table):
                    continue  # preserve existing DRL and running-light alternatives
                owners.get(pair,{}).pop(v,None)
            else:
                owners.setdefault(pair,{})[v]=target
            proof = red_mask if not user else None
            optics = lamp.get("opticalMask") if compatible and controlled and not user else None
            variant = src, compatible, bool(user), proof, optics
            if variant not in variants:
                variants[variant] = len(rows)
                notes = list(row["notes"])
                extra_row = dict(row,notes=notes)
                if optics:
                    extra_row["opticalMask"] = optics
                    notes.append("Separate optical mask measured on switched source UV triangles")
                if proof:
                    notes.append("R-only source emission mask verified on the switched rear lamp")
                    extra_row["redMaskSha256"] = proof
                if compatible:
                    notes.append("Native switch and colour on the matching lamp joint")
                    extra_row.update(shader=FAMILY,role="light",nativeSignal=True,
                                     emission=[1.,1.,1.],solidSignal=bool(user))
                else:
                    notes.append("No matching moving lamp joint. Retained an unlit lens on its panel.")
                    extra_row.update(shader="412da645",role="gloss",emission=[0.,0.,0.])
                material = dict(materials[src])
                if not compatible or user:
                    material.pop("emissiveTexture",None)
                material["emissiveFactor"]=extra_row["emission"]
                rows.append(extra_row)
                materials.append(material)
            slots.setdefault(pair,{})[v] = variants[variant]
            decisions[key] = dict(joint=target, requested=name, role=role, channel=value,
                                  mode="switch" if compatible else "unlit",slot=variants[variant])
        if key in decisions and rows[decisions[key]["slot"]].get("opticalMask"):
            decisions[key]["measuredOptics"] = True
        if (role=="daytime" and compatible and controlled and key in decisions
                and lamp.get("neutralDaytime") and not lamp.get("explicit")
                and not any((pair,v) in explicit for v in regions[key])):
            decisions[key]["neutralDaytime"] = True
        if shared and key in decisions:
            decisions[key]["sharedSwitch"] = True
        if contact and key in decisions and target==contact["joint"]:
            decisions[key].update(contact)
        if paired and key in decisions:
            decisions[key]["pairedFrom"] = paired["source"]
    if requested:
        pairs = sorted({f"{i}:{j}" for (i,j),_ in requested})
        raise ValueError("No compatible native lamp socket at "+", ".join(pairs[:8])+
                         ". Check side, moving panel and donor, or choose a surface mask in Lighting.")
    if sections is not None:
        # A moving panel can split a source cluster into several switch
        # decisions. Expose the resulting ranges to Studio without changing
        # the source scan, manifest or runtime data.
        sections.update({k: (candidates[k], regions[k]) for k in decisions})
    _attach_lenses(doc,rows,rig,damage,owners,decisions,table,moving,manual,slots)
    if not manual:
        import headlamp_lenses
        for key in headlamp_lenses.candidates(doc,candidates,regions,rig,damage,owners,
                                             decisions,table,moving,slots,cfg=cfg):
            decisions[key]["singleLens"] = True
    return {p:d for p,d in owners.items() if d},decisions


def signal_mask(original, data, red_mask_digest=None):
    """Match the verified electrical input in the compiler and Studio."""
    from PIL import Image
    from material_pixels import grayscale_emission
    import hashlib
    if red_mask_digest and "." in red_mask_digest:
        from signal_optics import calibrated
        return calibrated(original, data, red_mask_digest)
    neutral = grayscale_emission(original)
    if red_mask_digest and hashlib.sha256(data).hexdigest()==red_mask_digest:
        # The native switch supplies red. Preserve the source channel
        # instead of attenuating it with a second luminance conversion.
        from PIL import ImageChops
        red,green,blue,alpha = original.convert("RGBA").split()
        single = ImageChops.lighter(green,blue).point([255]+[0]*255)
        level = Image.composite(red,neutral.getchannel("R"),single)
        neutral = Image.merge("RGBA",(level,level,level,alpha))
    return neutral


def signal_texture(material, row, image, *, emission=False):
    """Keep the original lens appearance separate from its luminous response."""
    from io import BytesIO
    from PIL import Image
    from native_materials import solid_png
    mask = material.get("emissiveTexture")
    if row.get("solidSignal") or not mask:
        return solid_png([128,128,128,255])
    data = image(mask,[1,1,1,1])
    output = BytesIO()
    with Image.open(BytesIO(data)) as original:
        proof = (row.get("opticalMask") if emission else None) or row.get("redMaskSha256")
        neutral = signal_mask(original, data, proof)
        neutral.save(output,"PNG")
    return output.getvalue()


def vertex_streams(channels, high, count):
    if (channels.get(1,())[:3]!=(24,4,0x26) or channels.get(12,())[:3]!=(25,4,0x26)
            or not {0,2,3,4,8,17} <= channels.keys()):
        raise ValueError("Unsupported native signal stream layout")
    # Channel 1 carries a per-tier mask and optional occlusion in R. An
    # unoccluded lamp has a full R value. Channel 12 selects the LED surface.
    mask = b"\xff\xff\xff\xff" if high else b"\xff\xff\x00\xff"
    return {1:mask*count,12:b"\xff\0\0\0"*count}
