"""Resolve the current donor's switched surfaces without modifying the project."""
from pathlib import Path


def donor_key(project):
    """Use the active selection first, then the saved project template."""
    return project.get("config", {}).get("donor") or project.get("template") or None


def switched_rear_side(decision):
    """Only proven rear contacts count, including separated numbered sockets."""
    if decision.get("mode") != "switch" or not decision.get("joint"):
        return ""
    requested = decision.get("requested") or decision["joint"]
    if decision.get("role") == "indicator":
        return {"indicator_lr": "left", "indicator_rr": "right"}.get(requested.rstrip("12"), "")
    if decision.get("role") == "brake" and decision.get("combinedTurn"):
        return {"brakelight_l": "left", "brakelight_r": "right"}.get(requested, "")
    return ""


def combined_turn(lamp, decision=None):
    """Only a lateral stop circuit can double as its own red rear indicator.

    A source candidate is an estimate. Once the compiler gives a decision,
    absence of confirmation there must not be masked by a source hint.
    """
    if (lamp.get("role") != "brake" or lamp.get("side") == "center"
            or lamp.get("explicit") or lamp.get("unresolved")):
        return ""
    if decision is not None:
        return switched_rear_side(decision) if decision.get("role") == "brake" else ""
    side = lamp.get("side")
    return side if lamp.get("combinedTurn") and side in ("left", "right") else ""


def rear_tone(lamp, decision=None):
    """Rear colour evidence never tints a front or side repeater."""
    if lamp.get("explicit") or lamp.get("role") != "indicator":
        return ""
    if decision is not None:
        socket = (decision.get("requested") or decision.get("joint") or "").rstrip("12")
        if socket not in ("indicator_lr", "indicator_rr"):
            return ""
    elif lamp.get("yaw") != 180:
        return ""
    tone = (decision or {}).get("rearTone", lamp.get("rearTone"))
    return tone if tone in ("red", "amber") else ""


def emitter_materials(rows):
    # Role, authorship and crossing zero can affect detection. Ordinary
    # intensity and colour drags keep existing index buffers.
    return tuple((row.get("role"),bool(row.get("authoredEmission")),
                  any(row.get("emission",()))) for row in rows)


def source_key(host):
    """Only membership changes that can veto a rear signal affect detection."""
    cfg = host.p["config"]
    changes = (cfg.get("lighting") or {}).get("changes", {})
    surfaces = frozenset((k, v.get("role") in ("rear", "brake")) for k, v in changes.items())
    reserved = frozenset(k for field in ("inactive_lamp_edits", "light_positions", "headlamp_aim")
                         for k in cfg.get(field, {}) if k.count(":") == 2 or
                         k.startswith(("joint:indicator_", "joint:brake")))
    return (id(host.p), id(host.doc), id(host.data), id(host.view.rows), str(host.p.get("source")),
            repr(cfg.get("orientation")), repr(cfg.get("material_overrides")), repr(cfg.get("ground_planes")),
            cfg.get("import_mode"), repr(cfg.get("articulation")), surfaces, reserved, emitter_materials(host.view.rows))


def assembly_key(cfg):
    """Mirror contacts reserve edited keys, but moving a key needs no new rig."""
    edits = tuple(frozenset(cfg.get(k, {})) for k in (
        "light_positions", "headlamp_aim", "inactive_lamp_edits"))
    return edits + tuple(repr(cfg.get(k)) for k in (
        "articulation", "retain_donor_windows", "material_edits", "material_copies", "import_mode",
        "wheels", "wheel_meshes", "wheel_source", "anchor_only", "ground_planes",
        "uniform_fit", "wheel_measurements"))


def detect(host, rows, automatic, *, include=()):
    """Use the Lighting panel's automatic scan only for its own scene and rows."""
    from light_assignments import analyze_emitters, resolve_auto
    cfg = host.p["config"]
    if automatic is None:
        panel = getattr(host, "lighting", None)
        token = source_key(host)
        if getattr(panel, "token", None) == token:
            automatic = panel.automatic
    source = Path(host.p["source"])
    if automatic is None:
        rear, middle, bounds = {}, [], []
        scan = resolve_auto(source, host.doc, host.data, cfg, rows, rear, middle, bounds)
        automatic = (*scan, rear, middle, bounds)
    if include:
        # Only the extra geometry from the explicit selection can extend
        # the panel scan. Never replace inferred strips with raw name hints.
        from vehicle_lighting import detect as extra_geometry
        extra_regions = {}
        extra = extra_geometry(host.doc, host.data, cfg, include, regions=extra_regions)
        lamps, regions, *metadata = automatic
        added = {key: value for key, value in extra.items()
                 if key not in lamps and key.rsplit(":", 1)[0] in include}
        if added:
            automatic = ({**lamps, **added},
                         {**regions, **{k: extra_regions[k] for k in added}}, *metadata)
    data = analyze_emitters(source, host.doc, host.data, cfg, rows,
                            source_doc=getattr(getattr(host, "material_editor", None), "original", None),
                            automatic=automatic)
    middle = automatic[5]
    return data, middle[0] if middle else 0., automatic


def editable_lamps(host, include=()):
    """Use compiler candidates and user edits for the overview and advanced preview."""
    data, _, _ = detect(host, host.view.rows, None, include=include)
    lamps = {key: dict(item) for key, item in data["lamps"].items()}
    # A native projector still needs an independent contact. A whole
    # neutral ribbon can be identified in the editor even without one.
    if any(v["role"] == "review" for v in lamps.values()):
        # A strip can be split into several disjoint UV islands on one
        # primitive. Match by covered vertices, never by the first island.
        covered, other = {}, {}
        for key, role, ids, _ in surface_roles(host.doc, host.view.rows, host.p["config"],
                                               lamps, data["regions"], data["rear"],
                                               data["white"], data["leds"]):
            table = covered if role == "daytime" else other
            table.setdefault(key.rsplit(":", 1)[0], set()).update(ids)
        for key, lamp in lamps.items():
            if lamp["role"] != "review" or lamp.get("manual") or lamp.get("unresolved"):
                continue
            pair = key.rsplit(":", 1)[0]
            ids = data["regions"][key]
            if (len(ids) and pair in covered and covered[pair].issuperset(ids)
                    and (pair not in other or other[pair].isdisjoint(ids))):
                lamp.update(role="daytime", confidence="medium")
    return lamps


def front_plan(doc, cfg, rows, led, white):
    """Use the compiler's per-island colour, strength and mask choices."""
    from native_materials import front_variants
    appearance = dict(automotive=list(rows), materials=list(doc["materials"]))
    slots = front_variants(appearance, led, cfg.get("material_overrides") or {}, white)
    return appearance, slots


def surface_plan(doc, cfg, rows, data):
    """Plan variants on private lists so diagnostics and preview share the same slots."""
    from light_assignments import apply_edits
    white = data["white"].copy()
    appearance, slots = front_plan(doc, cfg, rows, data["leds"], white)
    apply_edits(appearance, data["edits"], slots, white, {})
    return appearance, slots


def surface_roles(doc, rows, cfg, lamps, regions, rear, white, led, *, include_review=False, front=None):
    """Offer source vertex ranges in priority order, independent of tree expansion.

    A cluster can include several UV islands. Only a genuinely unclassified
    area can inherit a daytime role from neutral LED coverage.
    """
    preview, variants = front or front_plan(doc, cfg, rows, led, white.copy())
    # Automatic stop masks may split a source contact at UV seams. Only
    # whole, unambiguous islands of that contact can inherit the signal.
    owners = {}
    if rear:
        for key, lamp in lamps.items():
            if combined_turn(lamp) or rear_tone(lamp):
                vertices = owners.setdefault(key.rsplit(":",1)[0], {})
                for i in regions[key]:
                    if vertices.setdefault(i, key) != key:
                        vertices[i] = None
    for key, (_, _, ids, item) in rear.items():
        vertices = owners.get(key.rsplit(":",1)[0])
        if vertices and not item.get("static"):
            parent = vertices.get(ids[0]) if len(ids) else None
            if (parent and lamps[parent]["role"] == item["role"]
                    and all(vertices.get(i) == parent for i in ids)):
                item = dict(item, signalKey=parent)
            elif key in lamps and (combined_turn(lamps[key]) or rear_tone(lamps[key])):
                item = dict(item, signalKey="")
        yield key, item["role"], ids, item
    review = []
    for key, lamp in lamps.items():
        role = lamp["role"]
        if role == "review" and lamp["material"] in white and not lamp.get("unresolved"):
            role = "daytime"
        if role == "review" and include_review:
            review.append((key, role, regions[key], {}))
        if role not in ("ignore", "review"):
            yield key, role, regions[key], {}
    for key, (_, _, ids, *_) in led.items():
        pair = tuple(map(int, key.split(":")[:2]))
        slot = variants.get(pair, {}).get(ids[0]) if len(ids) else None
        if slot is not None:
            yield key, preview["automotive"][slot].get("neutralRole") or "daytime", ids, {}
    yield from review


def switch_plan(doc, cfg, donor, ref, data, selected, appearance, slots, rig, damage, *, sections=None):
    from signal_lamps import resolve
    if rig is None:
        return None
    _, switches = resolve(doc, cfg, donor, appearance, data, selected, slots,
                          ref["drawable"]["skeleton"], rig, damage, sections=sections)
    return switches


def switched(host, rows, selected, data, automatic, path, ref):
    """Mirror the compiler's private rig and surface pass once per configuration."""
    from articulation import plan
    from deformation_lattice import DamageMap
    from reference_fragment import ReferenceFragment
    cfg = host.p["config"]
    donor = donor_key(host.p)
    if not donor:
        return None
    key = (source_key(host), donor, ref["source_sha256"], repr(cfg.get("lighting")), assembly_key(cfg))
    cached = getattr(host, "_lamp_switches", None)
    if cached and cached[0] == key and cached[1] is automatic:
        data['switch_sections'] = cached[3]
        return cached[2]

    damage = DamageMap.from_stock(donor)
    appearance, slots = surface_plan(host.doc, cfg, rows, data)
    rig = plan(host.doc, host.data, cfg, ref, ReferenceFragment(path), appearance["automotive"], damage)
    sections = {}
    switches = switch_plan(host.doc, cfg, donor, ref, data, selected, appearance, slots, rig, damage,
                           sections=sections)
    data['switch_sections'] = sections
    host._lamp_switches = key, automatic, switches, sections
    return switches
