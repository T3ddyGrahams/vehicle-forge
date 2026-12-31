"""Resolve the source surfaces once for the native writer and Studio LOD comparison."""
from dataclasses import dataclass


def source_keys(doc, bindings):
    """Surface analysis uses the filtered mesh. Export uses original glTF indices."""
    result = {}
    for (node, index), values in bindings.items():
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        indices = mesh.get("_source_primitives")
        result[node, indices[index] if indices is not None else index] = values
    return result


@dataclass
class DrawablePlan:
    damage: object
    cockpit: dict
    steering: set
    assembly: object
    detected: dict
    source_materials: list
    rig: object
    switches: dict
    trim: list
    surfaces: dict
    slots: dict
    detail: object
    plate: object = None
    pane_fit: object = None
    lamp_fit: object = None


def prepare(source,source_doc,doc,binary,config,donor,vehicle,paths,manifest,out,*,announce=print):
    """Use a private working document. Material and lamp processing updates its slots."""
    from reference_fragment import ReferenceFragment
    from reference_data import reference
    original,ref=reference(donor+".zft")
    from deformation_lattice import DamageMap
    damage=DamageMap.from_stock(donor)
    manifest["deformationRevision"]=1
    import occupant_pipeline
    cockpit=occupant_pipeline.prepare(doc,binary,config,ref,vehicle)
    manifest["occupantFit"]=cockpit
    import grip_regions
    steering=grip_regions.selected(doc,binary,config,cockpit)
    announce("Occupant fit:",len(cockpit["offsets"]),"seat groups,",len(steering),"steering primitives",flush=True)
    for warning in cockpit["diagnostics"]["warnings"]:
        announce("Warning:",warning,flush=True)
    assembly=None
    if config.get("wheels") and config.get("wheel_source","imported")=="imported":
        from wheel_fit import resolve as resolve_wheels
        assembly=resolve_wheels(doc,binary,config,donor,ref,paths)
        manifest["wheelRenderJoints"]=assembly.render_joints
        manifest["importedWheelAssembly"]=list(assembly.components)
        announce("Imported wheel components:",", ".join(assembly.components),flush=True)
    from automotive import plan
    rows=plan(doc,config.get("material_overrides"))
    from vehicle_lighting import summary, bindings, legacy_gta5_lighting
    if legacy_gta5_lighting(doc):
        announce("Warning: Older GTA V conversion lacks source light IDs. Reimport the original mod to recover intended rear and indicator colors.",flush=True)
    from light_assignments import analyze_emitters, apply_edits
    detected=analyze_emitters(source,doc,binary,config,rows,source_doc=source_doc)
    rear,edits=detected["rear"],detected["edits"]
    candidates,regions=detected["lamps"],detected["regions"]
    all_emitters=detected["all_emitters"]
    white_leds,led_regions=detected["white"],detected["leds"]
    announce("Rear lamp islands:",len(rear),flush=True)
    announce(summary(all_emitters),flush=True)
    source_materials=list(doc["materials"])
    if config.get("import_mode","auto")!="manual":
        from complex_drawable import compatible_samplers
        from light_assignments import masked_sources
        keep_emission=masked_sources(edits)
        for index,row in enumerate(rows):
            # An edited lamp island can use a map on a non-emitting
            # parent. Preserve the sampler without changing that parent.
            sampler_row=dict(row,shader="5a693bbe") if index in keep_emission else row
            material,notes=compatible_samplers(doc["materials"][index],sampler_row)
            doc["materials"][index]=material
            manifest["sourceAppearance"]["materials"][index]=material
            for note in notes:
                row["notes"].append(note)
                announce("Warning:",row["name"],note,flush=True)
    manifest["sourceAppearance"]["automotive"]=rows
    from instrument_emission import display_slots
    for slot in display_slots(source,doc,binary,config,rows,detected):
        rows[slot]["instrumentImage"] = True
    from native_materials import front_variants
    led_slots=front_variants(manifest["sourceAppearance"],led_regions,config.get("material_overrides") or {},white_leds)
    apply_edits(manifest["sourceAppearance"],edits,led_slots,white_leds,{})
    from native_finishes import classify_finishes
    classify_finishes(manifest["sourceAppearance"],out)
    from body_colour import classify as classify_body
    classify_body(manifest["sourceAppearance"],config)
    import articulation
    body=ReferenceFragment(original)
    rig=articulation.plan(doc,binary,config,ref,body,rows,damage)
    import pane_support
    pane_fit=pane_support.plan(damage,rig,body,ref["drawable"]["skeleton"],
                               lambda: DamageMap.verified_tiers(donor))
    del body
    if rig is not None:
        import quarter_glass
        rig=quarter_glass.plan(doc,binary,config,ref,rows,rig,damage,
                               lambda: DamageMap.verified_tiers(donor))
        from glass_attributes import STREAM_REVISION
        manifest["nativeArticulation"]=dict(version=1,panels=rig.joints,glassStreams=STREAM_REVISION)
        manifest["physics"]="native fitted parts"
        for warning in rig.warnings:
            announce("Warning:",warning,flush=True)
    # Resolve a plate once from the complete source, before reducing detail.
    # A lamp on a different moving panel is not interchangeable.
    import plate_lamps
    from complex_drawable import scene_instances
    placement=scene_instances(doc,config,ref,placement_only=True)
    plate=plate_lamps.plan(doc,binary,config,ref["drawable"]["skeleton"],placement,rig,donor)
    if plate.sources:
        manifest["plateLamps"]=plate.sources
    for warning in plate.warnings:
        announce("Warning:",warning,flush=True)
    from signal_lamps import resolve as resolve_signals
    anchors=bindings(candidates,rows,ref["drawable"]["skeleton"],regions)
    surfaces,switches=resolve_signals(doc,config,donor,manifest["sourceAppearance"],detected,anchors,
                                      led_slots,ref["drawable"]["skeleton"],rig,damage)
    from surface_opacity import split_trim
    trim=split_trim(doc,binary,manifest["sourceAppearance"],out,rig,led_slots,config,steering=steering)
    from panel_lod import PanelDetail
    detail=PanelDetail.from_appearance(manifest["sourceAppearance"],damage)
    if rig is not None and damage.roof_contacts:
        from glass_roof import skin
        damage.roof_skin=skin(doc,binary,config,ref,rows,rig,detail.shell)
    unmatched=[key for key,v in switches.items() if not v["joint"]]
    if unmatched:
        announce("Warning: no compatible signal socket on the moving part. Unlit lens at",
              ", ".join(unmatched[:8]),". Review Lighting or change donor.",flush=True)
    import lamp_support
    surfaces=source_keys(doc,surfaces)
    lamp_fit=lamp_support.plan(doc,binary,config,ref,rig,damage,surfaces,switches,steering)
    return DrawablePlan(damage,cockpit,steering,assembly,detected,source_materials,rig,
                        switches,trim,surfaces,source_keys(doc,led_slots),detail,plate,pane_fit,lamp_fit)


@dataclass
class Pose:
    fragment: object
    placement: object
    positions: dict
    owners: dict
    aims: dict
    lamps: dict


def pose(plan,doc,config,reference,rows,name,path,lamp_map,*,announce=print):
    """Pose a private fragment in memory. All source IDs are still intact."""
    from reference_fragment import ReferenceFragment
    from vehicle_lighting import bindings
    import occupant_pipeline
    detected,switches=plan.detected,plan.switches
    manual,edits=detected["manual"],detected["edits"]
    candidates,regions=detected["lamps"],detected["regions"]
    rig,cockpit=plan.rig,plan.cockpit
    selected=bindings(candidates,rows,reference["drawable"]["skeleton"],regions)
    for pair,_,ids,item in edits.values():
        if item["role"]=="ignore":
            for vertex in ids:
                selected.get(pair,{}).pop(vertex,None)
    if lamp_map is None and manual:
        from light_assignments import unbound_assignments
        missing=[k for k in unbound_assignments(manual,selected) if not switches.get(k,{}).get("joint")]
        if missing:
            announce("Warning: surface emission only, no unique native lamp joint for",
                  ", ".join(missing[:8]), f"({len(missing)} regions). Review Lighting.",flush=True)
    if lamp_map is not None and selected!=lamp_map:
        raise ValueError("Inconsistent donor lamp joints across vehicle LODs")
    lamp_map=selected
    announce(f"{name}: {len(selected)} lamp primitives (state response unverified)",flush=True)
    fragment=ReferenceFragment(path)
    import numpy as np
    import emitter_layout
    from complex_drawable import scene_instances
    placement=np.asarray(scene_instances(doc,config,reference,placement_only=True))
    bones=reference["drawable"]["skeleton"]
    positions,owners,aims=emitter_layout.pose(fragment,bones,doc,config,detected,selected,
                                              placement,rig,switches,plan.plate)
    announce("Positioned lamp assemblies:", ", ".join(sorted(positions)),flush=True)
    occupant_pipeline.apply(fragment,bones,cockpit)
    return Pose(fragment,placement,positions,owners,aims,lamp_map)


def fit_grid(plan,fragment,bones,stock_grid):
    """Assign deformation cells against the posed cage, always from stock."""
    from physics_pose import sync
    damage,rig=plan.damage,plan.rig
    damage.grid,physics=sync(fragment,bones,stock_grid,targets=rig.targets if rig else None,
                             panes=rig.contact_panes if rig else None, pane_fit=plan.pane_fit,
                             lamp_fit=plan.lamp_fit,
                             inserts=getattr(damage,"inserts",()),
                             roof=(damage.roof_contacts,damage.roof_skin) if damage.roof_skin is not None else None)
    if getattr(damage,"inserts",()):
        physics["independentGlass"]=damage.insert_coverage
    return physics
