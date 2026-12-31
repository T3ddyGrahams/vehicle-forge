"""Preview lights share source classifications and transformed emitter pivots with export."""
from dataclasses import dataclass, replace
from math import cos, radians
from typing import NamedTuple
import numpy as np
from emitter_layout import OPTIONAL, effective, punctual_spots
from lamp_pose import beam_rotation
from vehicle_lighting import joint_name
from vehicle_scene import affine


class Beam(NamedTuple):
    position: tuple
    direction: tuple
    color: tuple
    intensity: float
    range: float
    inner: float
    outer: float
    falloff: float
    kind: str
    key: str


@dataclass
class Optic:
    key: str
    kind: str
    side: str
    position: tuple
    aim: tuple
    anchor: str
    source: str
    surface: object = None
    material: int = -1
    color: tuple = ()
    strength: float = None
    photometry: dict = None
    order: float = 0.
    manual: bool = False
    advanced: bool = False
    switched: bool = False
    partner: "Optic" = None
    static: bool = False
    spot_node: int = None
    projected_color: tuple = ()
    contact: str = ""
    turn_side: str = ""  # Extra function of a single lateral brake optic.
    repeater: str = ""  # Secondary switch for an existing side or mirror signal.


class Preset(NamedTuple):
    name: str
    power: float
    reach: float
    inner: float
    outer: float
    pitch: float
    strength: float
    color: tuple


# Adjustable studio photometry, in metres and degrees. Never serialized as native parameters.
WHITE = (1., 1., 1.)
RED = (1., .004, .001)
AMBER = (1., .23, .008)
GROUPS = {
    "low": Preset("Low beam", 35, 38, 13, 30, -4, 7, WHITE),
    "high": Preset("High beam", 85, 75, 8, 20, -1, 11, WHITE),
    "parking": Preset("Parking", .9, 3, 35, 75, -9, 1.6, WHITE),
    "daytime": Preset("Daytime running", 2, 4, 20, 65, -5, 3, WHITE),
    "fog": Preset("Front fog", 13, 16, 24, 53, -8, 5, WHITE),
    "rearFog": Preset("Rear fog", 5, 7, 24, 46, -7, 8, RED),
    "tail": Preset("Tail", .6, 3, 32, 75, -8, 2, RED),
    "brake": Preset("Brake", 3.5, 5, 28, 73, -8, 8, RED),
    "reverse": Preset("Reverse", 6, 9, 24, 48, -12, 4, WHITE),
    "left": Preset("Left indicator", 2, 4, 27, 73, -7, 5, AMBER),
    "right": Preset("Right indicator", 2, 4, 27, 73, -7, 5, AMBER),
    "plate": Preset("Licence plate", .12, .7, 30, 65, -75, 1.5, WHITE),
    "interior": Preset("Interior", .35, 2, 35, 78, -70, 2, (1., .76, .52)),
    "extra": Preset("Additional lights", 1, 4, 15, 42, 0, 2, WHITE),
}
INDICATORS = {"left", "right"}
HEADLAMPS = {"low", "high"}


def temperature(kelvin):
    """Approximate daylight/blackbody chromaticities in linear sRGB, D65 white."""
    t = float(np.clip(kelvin, 2000, 12000))
    if t <= 4000:
        x = -.2661239e9/t**3 - .2343580e6/t**2 + .8776956e3/t + .179910
    else:
        x = -3.0258469e9/t**3 + 2.1070379e6/t**2 + .2226347e3/t + .240390
    coeff = ((-1.1063814,-1.3481102,2.18555832,-.20219683) if t<=2222 else
             (-.9549476,-1.37418593,2.09137015,-.16748867) if t<=4000 else
             (3.081758,-5.87338670,3.75112997,-.37001483))
    y = np.polyval(coeff,x)
    rgb = np.array([[3.2406,-1.5372,-.4986],[-.9689,1.8758,.0415],[.0557,-.2040,1.0570]]) @ [x,y,1.-x-y]
    return tuple(np.clip(rgb/max(rgb),0.,1.))


class Space:
    """Map oriented source positions and native directions to scene() coordinates."""
    def __init__(self, host, placement):
        lo,hi = np.asarray(host.view.source_bounds)
        scale = 3.1 / max(float(max(hi-lo)), 1.e-8)
        self.origin = scale * (lo+hi) * .5
        self.unlit = set()
        self.verified = False
        cfg = host.p["config"]
        inverse = np.asarray(affine({"rotation":cfg["orientation"]}))[:3,:3].T
        if host.lod.currentIndex():
            if placement is None:
                raise ValueError("Fitted lamps need the same placement as the fitted vehicle.")
            self.matrix = scale * placement[:3,:3]
            self.origin -= scale * placement[:3,3]
            self.native = scale * np.eye(3)
        else:
            self.matrix = scale * inverse
            # GLB units are metres unless the host has a fitted donor scale.
            self.native = self.matrix if placement is None else self.matrix @ np.linalg.inv(placement[:3,:3])
        self.source_direction = np.eye(3) if host.lod.currentIndex() else inverse
        self.inverse = np.linalg.inv(self.matrix)

    def point(self, point):
        return tuple(self.matrix @ point - self.origin)

    def source(self, point):
        return self.inverse @ (point + self.origin)

    def aim(self, yaw, pitch, *, authored=False):
        row = beam_rotation(yaw, pitch)[0][1]
        delta = self.native @ [row[0], row[2], -row[1]]
        scale = float(np.linalg.norm(delta))
        if authored:
            # Fitting changes distances. The source node defines a rotation,
            # independent of the donor's horizontal and vertical fit scales.
            direction = self.source_direction @ [row[0], row[2], -row[1]]
            return tuple(direction / np.linalg.norm(direction)), scale
        return tuple(delta / scale), scale


def active_parameters(optic, records, cfg):
    """Native position and aim take priority over old preview-only adjustments."""
    point, aim = optic.position, optic.aim
    if optic.anchor:
        position, override = effective(records,cfg,optic.anchor)
        # Keep measured geometry in preference to a guess until that joint
        # is deliberately moved. Apply and undo changes without a new scan.
        if ((not optic.advanced and records[optic.anchor][3] not in
                ("Offline estimate","Fitted donor","Optional donor joint"))
                or (optic.anchor in cfg.get("light_positions",{}) and
                    not cfg.get("inactive_lamp_edits",{}).get(optic.anchor))):
            point = position
        if override is not None:
            aim = override
    return point, aim


def project(optic, space, records, cfg, settings, rows, kelvin, materials=(), *, function=None):
    kind = function or optic.kind
    preset = GROUPS[kind]
    point, aim = active_parameters(optic,records,cfg)
    authored = optic.spot_node is not None
    if authored and optic.anchor:
        for key in (optic.anchor,records[optic.anchor][2]):
            if (key in cfg.get("headlamp_aim",{}) and not cfg.get("inactive_lamp_edits",{}).get(key)):
                authored = False
    direction, scale = space.aim(aim[0]+settings.get("yaw",0.),
                                 np.clip(aim[1]+settings.get("pitch",0.),-90,90),authored=authored)
    power, reach, inner, outer = preset[1:5]
    params = dict(power=power, reach=reach, inner=inner, outer=outer, falloff=2.)
    params.update(optic.photometry or {})
    params.update(settings)
    color, strength = optic.color, optic.strength
    if 0 <= optic.material < len(rows) and not optic.manual and not optic.switched and not optic.static:
        value = rows[optic.material].get("emission", ())
        edited = optic.material<len(materials) and materials[optic.material].get("_authoredEmission")
        if edited or (not color and any(value)):
            strength = max(value,default=0.)
            color = tuple(c/strength for c in value) if strength else (0.,0.,0.)
    if not color:
        color = preset.color
    if strength is None:
        strength = preset.strength
    if kelvin and kind in HEADLAMPS:
        color = temperature(kelvin)
    color = params.get("color",color)
    factor = strength/preset.strength * params.get("gain",1.)
    falloff = params["falloff"]
    # KHR_lights_punctual intensity is independent of the emitter material.
    # Preserve the surface's own strength even when its lens owns the beam.
    intensity = params.get("gain",1.) if optic.spot_node is not None else factor
    radiance = 0. if optic.static else params["power"] * intensity * scale**falloff
    # A group override can be shared by spotlights with different cone angles.
    outer = max(params["outer"],params["inner"]+.01)
    projected = optic.projected_color if optic.projected_color and not kelvin and "color" not in params else color
    beam = Beam(space.point(point),direction,projected,radiance,params["reach"]*scale,
                cos(radians(params["inner"])),cos(radians(outer)),falloff,kind,optic.key)
    return beam, tuple(factor*preset.strength*c for c in color)


def posed_beam(beam, surface, pose):
    """Use the same rigid turn as the visible panel, once from its closed pose."""
    if pose is None or surface is None:
        return beam
    for role, (ids, turn) in getattr(pose.parts, "pose_turns", {}).get(surface.index, {}).items():
        # A draw can contain separate moving and fixed islands. Only a
        # complete match owns the projection. Never move a fixed neighbour.
        if not isinstance(ids, slice) and not np.isin(surface.indices, ids).all():
            continue
        pivot = pose.hinges[role]
        offset = getattr(pose, "offsets", {}).get(role, 0.)
        return beam._replace(position=tuple(turn @ (beam.position - pivot) + pivot + offset),
                             direction=tuple(turn @ beam.direction))
    return beam


def punctual_lights(doc, cfg):
    """Honor glTF node hierarchy, local -Z, linear colour and photometric spot angles."""
    for i,point,angles,color,params in punctual_spots(doc,cfg,default_reach=float(GROUPS["extra"].reach)):
        yield Optic("gltf:"+str(i),"extra","center",point,angles,"",
                    "glTF spotlight",color=color,photometry=params,spot_node=i)


def connect_spots(records, optics, spots):
    """Apply a claimed optic to its own circuit, retaining independent instances."""
    instances = {s.spot_node:s for s in spots}
    attached = getattr(records, "spots", {})
    used = set()
    for optic in optics:
        if not optic.anchor or optic.kind not in ("low","high") or optic.static:
            continue
        name,_,link,_ = records[optic.anchor]
        origin = link if link and optic.source=="Shared low-beam optic" else optic.anchor
        spot = instances.get(attached.get(origin))
        if not spot or not name.startswith("headlight_"):
            continue
        optic.spot_node = spot.spot_node
        optic.projected_color = spot.color
        optic.photometry = dict(spot.photometry)
        optic.aim = spot.aim
        used.add(spot.spot_node)
    return [s for node,s in instances.items() if node not in used]+optics


def indicator_segments(draw, vertices, middle, space, fallback):
    """Split only truly separate islands, preserving the projected lamp origin."""
    from light_assignments import islands
    groups = islands(draw)
    if len(groups)<2:
        yield "", draw, fallback
        return
    owners = np.empty(len(vertices),dtype=np.int32)
    for i,ids in enumerate(groups.values()):
        owners[ids] = i
    faces = draw.reshape(-1,3)
    owner = owners[faces[:,0]]
    parts = faces[np.argsort(owner,kind="stable")]
    bounds = np.cumsum(np.bincount(owner))
    for k,end,start in zip(groups,bounds,[0,*bounds[:-1]]):
        indices = parts[start:end].ravel()
        points = vertices[groups[k]]
        x = space.source((points.min(0)+points.max(0))*.5)[0]
        yield "@"+str(k),indices,abs(x-middle)


def advanced_roles(host, regions):
    """Reuse the Advanced preview modal's explicitly saved edits."""
    from vehicle_lighting import detect, ROLES
    cfg = host.p["config"]
    preview = cfg.get("light_preview",{})
    changes = preview.get("changes",{})
    if preview.get("include") and any(k not in regions for k in changes):
        extra = {}
        detect(host.doc,host.data,cfg,preview["include"],regions=extra)
        regions = {**extra,**regions}
    for key,item in changes.items():
        if key not in regions or item.get("role") not in ROLES:
            continue
        values = np.asarray([*item["position"],item["yaw"],item.get("pitch",0.)],float)
        if values.shape==(5,) and np.all(np.isfinite(values)):
            yield key,item["role"],regions[key],dict(item,advanced=True)


def indicator_pose(joint):
    """Numeric suffixes select a contact. The primary stem sets side and direction."""
    if not joint or not joint.startswith("indicator_"):
        return None
    suffix = joint.removeprefix("indicator_").rstrip("12")
    if len(suffix) != 2 or suffix[0] not in "lr" or suffix[1] not in "fmr":
        return None
    side = "left" if suffix[0] == "l" else "right"
    yaw = {"f": 0., "r": 180., "m": -90. if side == "left" else 90.}
    return side, yaw[suffix[1]]


def surface_mask(item, material, *, switched=False, proof=None):
    """Select the same texture and UV domain for both emission previews."""
    kind = item.get("mask", "Source emission")
    if kind == "Source emission" and "emissiveTexture" in material:
        if switched or item.get("neutralEmission"):
            return "signal:" + (proof or "")
        return True
    if kind == "Custom PNG" and item.get("png"):
        return "data:image/png;base64," + item["png"]
    if kind == "Neutral highlights":
        return "neutral"
    if kind == "Base color texture":
        return "diffuse"
    return False


def collect(host, automatic, preview_roles):
    """Build the draw ranges once. Each island has one owner even in shared atlases."""
    from emitter_panel import anchors
    from lighting_panel import Surface
    from light_assignments import islands
    from lamp_preview import combined_turn, front_plan, rear_tone, surface_roles
    source = {}
    records, middle, placement = anchors(host,evidence=source,automatic=automatic)
    cfg, view = host.p["config"], host.view
    space = Space(host,placement)
    switches = source["switches"]
    space.verified = switches is not None
    from vehicle_lighting import single_optics
    single = single_optics(source["lamps"], switches, records)
    names = {row[0]:key for key,row in records.items()}
    center = np.mean(source["bounds"],axis=0)
    candidates = {}
    tail_covers = {}
    def offer(key, role, ids, item=None):
        pair = tuple(map(int,key.split(":")[:2]))
        candidates.setdefault(pair,[]).append((key,role,ids,item or {}))

    for key in sorted(preview_roles,key=lambda k:-k.count(":")):
        offer(key,preview_roles[key],None,{"preview":True})
    for key,(_,_,ids,item) in source["manual"].items():
        # A native edit can combine several chips under one controller.
        if switches is None or item.get("mask") != "Native switch":
            offer(key,item["role"],ids,item)
    # Explicit native edits precede preview defaults, including edits that
    # merged several source islands. Reserve rejected automatic chips too.
    def switched(explicit):
        for key, decision in (switches or {}).items():
            section = source.get("switch_sections", {}).get(key)
            if section is None:
                lamp, ids = source["all_emitters"][key], source["regions"][key]
            else:
                lamp, ids = section
            if bool(lamp.get("explicit")) != explicit:
                continue
            enabled = decision.get("mode") == "switch" and decision.get("joint")
            # A qualified secondary strip becomes a DRL only after the
            # switch pass. Keep the assigned role and the exact panel range.
            role = decision.get("role") or lamp["role"]
            offer(key, role if enabled else "ignore", ids, {"switch": decision, "sourceLamp": lamp})

    switched(True)
    for entry in advanced_roles(host,source["regions"]):
        offer(*entry)
    switched(False)
    variants, slots = front_plan(host.doc, cfg, view.rows, source["led"], source["white"].copy())
    for entry in surface_roles(host.doc, view.rows, cfg, source["lamps"], source["regions"],
                               source["rear"], source["white"], source["led"], front=(variants, slots)):
        offer(*entry)

    optics = []
    for index,(pair,part) in enumerate(zip(view.part_keys,view.parts)):
        if pair not in candidates:
            continue
        _,material,vertices,_,ix = part
        faces = ix.reshape(-1,3)
        groups = None
        # Assign in priority order with O(vertices + triangles) metadata.
        # Avoid scanning every face again for each disconnected LED chip.
        owners = np.full(len(vertices),-1,dtype=np.int32)
        offers = candidates[pair]
        for order in range(len(offers)-1,-1,-1):
            key,role,ids,item = offers[order]
            if ids is None:
                if key.count(":")==1:
                    owners.fill(order)
                    continue
                else:
                    if groups is None:
                        groups = islands(faces)
                    ids = groups.get(int(key.rsplit(":",1)[1]),())
            if len(ids):
                owners[ids] = order
        # The renderer suppresses static emission per draw, not per vertex.
        # Leave unrelated triangles and manual exclusions alone.
        rejected = [i for i, (_, role, _, item) in enumerate(offers)
                    if role == "ignore" and item.get("switch")]
        if rejected and faces.size and np.isin(owners[faces], rejected).all():
            space.unlit.add(index)
        assigned = owners[faces[:,0]]
        order = np.argsort(assigned,kind="stable")
        ordered = faces[order]
        starts = np.searchsorted(assigned[order],np.arange(len(offers)+1))
        for (key,role,_,item),start,end in zip(offers,starts,starts[1:]):
            if start==end or role=="ignore" or material<0:
                continue
            row = view.rows[material]
            draw = ordered[start:end].ravel()
            points = vertices[np.unique(draw)]
            pos = space.source((points.min(0)+points.max(0))*.5)
            side = "left" if pos[0]<middle else "right"
            front = pos[2]<center[2]
            decision = item.get("switch")
            signal_key = item.get("signalKey", key)
            lamp = item["sourceLamp"] if decision else source["lamps"].get(signal_key,{})
            if row["role"]=="glass" and not item.get("preview"):
                if role=="tail":
                    source_points = (points+space.origin) @ space.inverse.T
                    tail_covers[side] = source_points.min(0),source_points.max(0)
                continue
            automatic_signal = not (key in source["manual"] or item.get("preview") or
                                    item.get("advanced") or item.get("static") or lamp.get("explicit"))
            turn = tone = ""
            if automatic_signal:
                if role == "brake" and (decision or switches is None):
                    turn = combined_turn(lamp, decision)
                if role == "indicator":
                    tone = rear_tone(lamp, decision)
                    if "yaw" in lamp:
                        front = lamp["yaw"] != 180
                if role in ("indicator", "brake") and lamp.get("side") in INDICATORS:
                    side = lamp["side"]
                if turn:
                    side = turn
            if role in ("front","rear","side","indicator"):
                kind = side
                if role in ("front","rear"):
                    front = role=="front"
            else:
                kind = "rearFog" if role=="fog" and not front else role
            if kind not in GROUPS:
                continue
            rear = kind in ("tail","brake","reverse","rearFog","plate") or (
                kind in INDICATORS | {"parking"} and not front)
            yaw = 180. if rear else 0.
            joint = joint_name(dict(role="indicator" if kind in INDICATORS else kind,side=side,yaw=yaw))
            anchor = names.get(joint,"")
            if lamp.get("side")=="center" or role=="side":
                if role == "brake":
                    side = "center"
                socket = joint_name(dict(role=role,side=lamp.get("side",side),yaw=yaw))
                anchor = names.get(socket,"")
            if role=="side":
                yaw = -90. if side=="left" else 90.
            if decision:
                anchor = names.get(decision["joint"], "")
                indicator = indicator_pose(decision.get("requested")) or indicator_pose(decision["joint"])
                if indicator and kind in INDICATORS:
                    side, yaw = indicator
                    kind = side
                elif kind == "brake":
                    side = {"brakelight_l":"left", "brakelight_r":"right",
                            "brakelight_m":"center"}.get(decision.get("requested"), side)
                elif kind in HEADLAMPS:
                    # A split lens can straddle the vehicle centre line.
                    # Link high beam and the side selector to the wired socket.
                    side = {"l":"left", "r":"right"}.get(decision["joint"].rpartition("_")[2], side)
            elif item.get("preview") or item.get("static"):
                anchor = ""
            if lamp and (not item or decision or turn or tone) and "position" in lamp:
                pos = lamp["position"]
            if decision and decision.get("contact") and placement is not None:
                # The physical leaf pivot can differ from its light contact.
                x, y, z = decision["contactPosition"]
                pos = np.linalg.solve(placement[:3, :3], [x, z, -y] - placement[:3, 3])
            label = ("Static source texture" if item.get("static") else
                     "Preview assignment" if item.get("preview") else
                     "Advanced preview" if item.get("advanced") else
                     "Surface assignment" if key in source["manual"] else
                     records[anchor][3] if anchor and records[anchor][3] not in
                     ("Offline estimate","Fitted donor") else "Detected geometry")
            if not item and pair in slots:
                # A shared atlas can also carry intentionally coloured chips.
                # Apply the slot only if it covers this entire source region.
                slot = slots[pair].get(draw[0])
                if slot is not None and all(slots[pair].get(v)==slot for v in draw):
                    mat = variants["materials"][slot]
                    power = mat.get("extensions",{}).get("KHR_materials_emissive_strength",{})
                    item = dict(color=mat.get("emissiveFactor",()), strength=power.get("emissiveStrength",1.),
                                neutralEmission=variants["automotive"][slot].get("neutralEmission"))
            signals = [kind]
            if kind=="low":
                upper = names.get("headlight_hi_"+side[0])
                # Shared optics can switch beam patterns even when the file has one bulb.
                if anchor and upper and records[upper][2]==anchor:
                    signals.append("high")
                elif (not upper and anchor and decision and key in single and key not in source["manual"]
                      and not preview_roles and not (item.get("advanced") or item.get("static"))):
                    signals.append("high")
            for signal in signals:
                if signal=="high" and kind=="low":
                    anchor = upper or anchor
                    label = "Shared low-beam optic" if upper else "Single optic (high-beam preview only)"
                aim = (yaw,GROUPS[signal].pitch)
                if item.get("advanced"):
                    pos = item["position"]
                    aim = item["yaw"],item.get("pitch",aim[1])
                controlled = (item.get("mask")=="Native switch" or
                              bool(decision and lamp.get("explicit")))
                color = () if controlled else tuple(item.get("color",()))
                if signal == kind:
                    if decision:
                        label = "Native switch · " + decision.get("contact", decision["joint"])
                    elif controlled:
                        label = "Native switch (game colour)"
                if turn:
                    color = RED
                    label += " · Combined brake and rear indicator (" + turn + ")"
                elif tone and yaw == 180.:
                    color = RED if tone == "red" else AMBER
                    label += " · Rear indicator (" + tone + ")"
                proof = lamp.get("redMaskSha256") if role in ("tail","brake") else None
                if decision and decision.get("measuredOptics"):
                    proof = lamp.get("opticalMask") or proof
                masked = not controlled and surface_mask(item, host.doc["materials"][material],
                                                         switched=bool(decision), proof=proof)
                offset = abs(pos[0]-middle)
                segments = (indicator_segments(draw,vertices,middle,space,offset)
                            if signal in INDICATORS else [("",draw,offset)])
                repeater = ""
                if signal in INDICATORS:
                    if lamp.get("mirrorIndicator") or (decision or {}).get("joint","").startswith("mirror_"):
                        repeater = "mirror"
                    elif role=="side" or abs(yaw)==90.:
                        repeater = "side"
                for segment,indices,order in segments:
                    surface = Surface(index,indices,[0.,0.,0.],False,masked)
                    optics.append(Optic(key+"/"+signal+segment,signal,side,tuple(pos),aim,anchor,label,
                                        surface,material,color,None if controlled else item.get("strength"),order=order,
                                        manual=key in source["manual"] or controlled,
                                        advanced=bool(item.get("advanced")),switched=bool(decision),
                                        static=bool(item.get("static")), turn_side=turn, repeater=repeater,
                                        contact=(decision.get("contact") or decision["joint"]) if decision
                                        else signal_key if turn or tone else ""))
    # Some sources identify the tail lens but only provide one inner stop/tail
    # bulb. Require a real cover over the bulb. Do not light the glass itself.
    for side,(lo,hi) in tail_covers.items():
        tail = names.get("taillight_"+side[0])
        if not tail or any(o.kind=="tail" and o.side==side and not o.static for o in optics):
            continue
        for o in list(optics):
            if (o.kind!="brake" or o.side!=side or o.manual or o.advanced or o.switched or o.turn_side
                    or o.source=="Preview assignment"
                    or not (np.all(lo[:2]<=o.position[:2]) and np.all(o.position[:2]<=hi[:2]))):
                continue
            surface = o.surface._replace(color=[0.,0.,0.])
            optics.append(Optic(o.key+"/tail","tail",side,o.position,(180.,GROUPS["tail"].pitch),
                                tail,"Shared brake optic",surface,color=RED))
    # An authored joint with no emitting triangles can still project light. Never
    # enable guessed offline coordinates or dormant donor positions by themselves.
    # A bilateral strip is drawn once. Its two real native projection
    # origins follow the same visibility, edit and switching decision.
    present = {o.anchor for o in optics}
    for o in optics:
        if o.kind!="tail" or not o.switched or not o.anchor:
            continue
        key = o.key.partition("/")[0]
        signal = (switches or {}).get(key,{})
        if not signal.get("sharedSwitch") or signal.get("requested")!="taillight_m":
            continue
        first = signal["joint"]
        other = "taillight_r" if first=="taillight_l" else "taillight_l"
        paired = names.get(other)
        if paired and paired not in present:
            o.partner = replace(o,key=o.key+"/"+other,anchor=paired,surface=None,
                                side="right" if other.endswith("_r") else "left")
            present.add(paired)
    rejected = {d.get("requested") for d in (switches or {}).values() if d.get("mode") == "unlit"}
    for key,(name,point,link,provenance) in records.items():
        if name in rejected and key not in cfg.get("light_positions",{}):
            continue
        if key in present or (provenance!="Imported joint" and
                (key in cfg.get("inactive_lamp_edits",{}) or not any(
                 key in cfg.get(field,{}) for field in ("light_positions","headlamp_aim")))):
            continue
        if name in OPTIONAL:
            indicator = indicator_pose(name)
            if indicator:
                side, yaw = indicator
                optics.append(Optic(key,side,side,tuple(point),(yaw,GROUPS[side].pitch),key,provenance,
                                    repeater="side" if abs(yaw)==90. else ""))
                continue
            kind, side = OPTIONAL[name]
            same = [optic for optic in optics if optic.kind==kind and optic.side==side
                    and not optic.anchor and optic.source!="Preview assignment"]
            if same and kind=="daytime":
                for optic in same:
                    optic.anchor = key
                    optic.source = provenance
            else:
                yaw = 0. if kind in ("daytime","interior") else 180.
                optics.append(Optic(key,kind,side,tuple(point),(yaw,GROUPS[kind].pitch),key,provenance))
            continue
        stem,suffix = name.rsplit("_",1)
        side = "left" if suffix.startswith("l") else "right"
        kind = {"headlight":"low","headlight_hi":"high","brakelight":"brake",
                "taillight":"tail","reversinglight":"reverse","indicator":side}.get(stem)
        yaw = 0. if kind in HEADLAMPS or suffix.endswith("f") else 180.
        if not kind or any(not o.static and kind in (o.kind, o.turn_side) and o.side==side and
                           (kind not in INDICATORS or o.aim[0]==yaw) for o in optics):
            continue
        optics.append(Optic(key,kind,side,tuple(point),(yaw,GROUPS[kind].pitch),key,provenance))
    return records, space, connect_spots(records,optics,punctual_lights(host.doc,cfg))
