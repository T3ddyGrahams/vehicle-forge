"""Compile independent native detail tiers from a local model."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

def source_keys(doc,bindings):
    from drawable_plan import source_keys as original_indices
    return original_indices(doc,bindings)


def material_compiler(fragment, drawable, output, tools):
    from native_materials import MaterialCompiler
    from vehicle_runtime.platform_support import find_tool
    return MaterialCompiler(fragment, drawable, output / "textures",
                            find_tool(tools.resolve(), "vehicle-texture-dictionary"))


def glass_warnings(tier, writer):
    """Separate an absent native Base entry from an unresolved source match."""
    from vehicle_glass import WINDOW_BONES
    links = getattr(writer, "window_links", WINDOW_BONES)
    missing = {}
    if tier != "Base" and hasattr(writer, "window_links"):
        missing = getattr(writer.damage, "fixed_without_base", {})
    fixed = [missing[i] for i in writer.unmatched_windows if i in missing]
    if fixed:
        yield (f"Warning: {tier} LOD fixed glass on the donor doors ({', '.join(fixed)}) "
               "has no separate shatter map in Base LOD. Separate breakage disabled across all LODs.")
    other = [links.get(i, str(i)) for i in writer.unmatched_windows if i not in missing]
    if other:
        yield (f"Warning: {tier} LOD has no unique glass match for {', '.join(other)}. "
               "Breakable glass disabled for these windows.")


def main(*,vehicle=None,paths=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path,help="new private output directory")
    parser.add_argument("--config", type=Path, help="vehicle import JSON")
    parser.add_argument("--base-color-tools", type=Path,
                        help="embed the source body base-color texture using the experimental reference shader binding")
    parser.add_argument("--model-id", help="emit privately named fragments for independent registration")
    args = parser.parse_args()
    if not args.model_id or not args.base_color_tools:
        parser.error("Provide the independent model identity and the texture tool directory")
    config=json.loads(args.config.read_bytes()) if args.config else {}
    from donor_profiles import require
    donor=require(config.get("donor","phoenix"))
    source=args.source.resolve(strict=True)
    dest=args.destination.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    with source.open("rb") as stream:
        source_digest=hashlib.file_digest(stream,"sha256").hexdigest()
    manifest={"source":source.name,"sourceSHA256":source_digest,
              "reference":donor.title(),"physics":"retained reference","tiers":{}}
    # Effective material inputs are recorded in sourceAppearance. Do not copy
    # embedded project images or preview adjustments into diagnostic metadata.
    manifest["configuration"]={k:v for k,v in config.items() if k != "material_edits"}
    with TemporaryDirectory(dir=dest.parent) as temp:
        out=Path(temp)/"vehicle"
        out.mkdir()
        from material_sources import store_materials
        from glb_geometry import read_geometry_source
        source_doc,binary=read_geometry_source(source)
        from material_edits import apply
        material_warnings=[]
        doc=apply(source_doc,config,warnings=material_warnings)
        for note in material_warnings:
            print("Warning:",note,flush=True)
        manifest["sourceAppearance"]=store_materials(source,out,geometry=(doc,binary))
        materials=manifest["sourceAppearance"].get("materials",[])
        complex_materials=args.base_color_tools and (args.model_id or len(materials)>1 or any(
            "baseColorTexture" not in m.get("pbrMetallicRoughness",{}) for m in materials))
        if args.model_id:
            import re
            from donor_sources import identities
            if (not complex_materials or not re.fullmatch(r"[a-z0-9_]+", args.model_id)
                    or args.model_id in identities()):
                raise ValueError("independent export requires a distinct model ID and the complex drawable writer")
            manifest["modelId"] = args.model_id
        binding=None
        if complex_materials:
            manifest["meshletJointRevision"]=1
            from complex_drawable import DRAWABLE_TIERS, DrawableWriter
            from reference_data import reference as load_reference
            from drawable_plan import prepare, pose, fit_grid
            prepared=prepare(source,source_doc,doc,binary,config,donor,vehicle,paths,manifest,out)
            damage,steering=prepared.damage,prepared.steering
            stock_grid=damage.grid
            rig,assembly=prepared.rig,prepared.assembly
            switches=prepared.switches
            white_leds=prepared.detected["white"]
            rows=manifest["sourceAppearance"]["automotive"]
            from conversion_report import ConversionReport
            report=ConversionReport(doc,manifest["sourceAppearance"],assembly=assembly,source_materials=prepared.source_materials)
            report.data["lampSurfaces"]=switches
            if prepared.plate and prepared.plate.sources:
                report.data["plateLamps"]=prepared.plate.sources
            if prepared.trim:
                report.data["opaquePanelIslands"]=prepared.trim
            if rig is not None:
                report.data["nativeArticulation"]=rig.report()
            import occupant_pipeline
            lamp_map=None
            high_glass={}
            import plate_carrier
            plate_frames=[]
            for suffix,grid in DRAWABLE_TIERS:
                name=donor+suffix+".zft"
                path,reference=load_reference(name)
                placed=pose(prepared,doc,config,reference,rows,name,path,lamp_map)
                fragment,placement,lamp_map=placed.fragment,placed.placement,placed.lamps
                bones=reference["drawable"]["skeleton"]
                if not suffix:
                    from lamp_catalog import fitted
                    manifest["nativeLampLayout"] = fitted(fragment,bones)
                    report.data["nativeLampLayout"] = manifest["nativeLampLayout"]
                    if rig is not None:
                        from light_circuits import profile
                        from vehicle_lighting import free_side_markers
                        circuit = profile(donor,bones,switches,placed.positions,placed.owners,config,
                                          archive=paths.get("archive") if paths else None,
                                          free_markers=free_side_markers(fragment,bones,placement,prepared.detected))
                        if circuit:
                            report.data["nativeLightCircuit"] = manifest["nativeLightCircuit"] = circuit
                physics=fit_grid(prepared,fragment,bones,stock_grid)
                compiler=material_compiler(fragment, reference["drawable"], out, args.base_color_tools)
                import build_events
                tier = {"_hi":"High", "_mid":"Medium", "":"Base"}[suffix]
                build_events.stage(tier + " LOD · Materials and textures")
                base=compiler.compile(manifest["sourceAppearance"],out,white_leds,tier=suffix)
                build_events.stage(tier + " LOD · Geometry")
                writer=DrawableWriter(fragment,base)
                writer.damage=damage
                writer.detail=prepared.detail
                writer.rig=rig
                writer.surface_slots=compiler.surface_slots
                writer.vehicle_channels=compiler.vehicle_channels
                writer.high_detail=suffix=="_hi"
                writer.high_glass=high_glass
                count=writer.replace(doc,binary,config,reference,grid,prepared.surfaces,prepared.slots,assembly=assembly,steering=steering)
                if writer.high_detail and rig is not None and damage.windows:
                    from glass_attributes import high_directions
                    high_glass=high_directions(writer.pane_samples)
                from lamp_areas import complete
                apertures = complete(fragment, switches) if suffix else {}
                report.record(tier,writer,reference,compiler)
                if apertures:
                    report.data["tiers"][tier]["newSwitchAreasM2"] = apertures
                report.data["tiers"][tier]["physics"]=physics
                occupant_pipeline.verify_owners(report.data["tiers"][tier]["levels"],steering)
                if config.get("wheels"):
                    from wheel_assembly import verify_native_wheels
                    report.data["tiers"][tier]["wheelMeasurements"]=verify_native_wheels(
                        writer,assembly,reference,placement[1,1],grid)
                for role,(gap,edge) in writer.hinges.items():
                    # Advisory fit margins, independent of the native motion limits.
                    prefix="Warning: review" if gap>.02 or edge>.10 else "Checked"
                    print(f"{prefix} {tier} {role} hinge, bounds gap {gap:.4f}, "
                          f"edge offset {edge:.4f} vehicle units",flush=True)
                for warning in glass_warnings(tier, writer):
                    print(warning, flush=True)
                if args.model_id:
                    original = Path(name).stem
                    target = args.model_id + suffix
                    fragment.rename_vehicle(original, target)
                    name = target + ".zft"
                # Keep the donor's original wheel frames. The native wheel
                # catalog already determines which side each attachment faces.
                if assembly:
                    from wheel_assembly import retained_brake_scales
                    from vehicle_fit import fit_leaf_scales
                    scales=retained_brake_scales(assembly,placement[1,1],writer.wheel_samples,bones)
                    if scales:
                        report.data["tiers"][tier]["retainedBrakeScales"]=scales
                        changes={k:v for k,v in scales.items() if v!=1.}
                        if changes:
                            fragment.v=bytearray(fit_leaf_scales(fragment.v,changes))
                if config.get("wheels"):
                    from wheel_kinematics import verify_kinematics
                    report.data["tiers"][tier]["wheelKinematics"]=verify_kinematics(fragment,reference,assembly)
                from lamp_pose import verify_lamp_pose
                report.data["tiers"][tier]["lampJoints"]=verify_lamp_pose(fragment,bones,placed.positions,placed.owners,placed.aims)
                plate_frames.append(plate_carrier.rear_frame(fragment,bones,switches))
                payload=fragment.finish()
                (out/name).write_bytes(payload)
                manifest["tiers"][name]={"bytes":len(payload),"geometries":count,
                    "materialSlotBase":base,"sha256":hashlib.sha256(payload).hexdigest()}
                if writer.panel_sections:
                    manifest["tiers"][name]["panelSections"]=writer.panel_sections
            plate=plate_carrier.evidence(doc,binary,config,prepared,placement,plate_frames,report.data["tiers"])
            if plate and args.model_id and paths and plate_carrier.selection(paths.get("archive"),donor):
                manifest["sourcePlateRevision"]=plate_carrier.REVISION
                report.data["sourcePlate"]=plate
            report.data["deformation"]=damage.report()
            if damage.stats["outside1mm"]:
                print("Warning: some vertices extend outside their native damage region."
                      " See deformation limits in conversion-report.json.",flush=True)
            report.save(out/"conversion-report.json")
            (out/"automotive.json").write_text(json.dumps(rows,indent=2))
        (out/"import.json").write_text(json.dumps(manifest,indent=2))
        out.rename(dest)
