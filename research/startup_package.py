"""Build private 1.0.2.1 startup inputs from a local game copy and named ZFTs."""
from pathlib import Path
import argparse,hashlib,json,struct,zlib,sys
import mmh3
from startup_family import extend
from late_vehicle_package import directory,system,u,ENTRY,STORED,hash32
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"compiler"))
from fragment_names import name_fields,drawable_name_field

def identity(name):
    return mmh3.hash64(name.encode("ascii"),signed=False)[0]

def info_resource(body,model,donor="phoenix"):
    from component_catalog import info_contract, owner_keys
    _,_,fields = info_contract(body,donor)
    ids = owner_keys(model,len(fields))
    if len(set(ids))!=len(ids) or any(not key or struct.pack("<Q",key) in body for key in ids):
        raise ValueError("Vehicle info identity collision")
    payload=bytearray(body)
    for offset,key in zip(fields,ids):
        struct.pack_into("<Q",payload,offset,key)
    return struct.pack("<4s4BII",b"RSC8",3,31,0,0,len(payload),3)+payload

def native_paint(donor, rows, requested, catalog):
    # Slot 36, the shader bindings and part table are specific to Phoenix.
    # Other profiles retain imported surface colours and texture assignments.
    if donor!="phoenix":
        if requested:
            raise ValueError("The native graphite paint profile requires Phoenix")
        return None
    if rows and catalog:
        from automotive import graphite_profile
        return graphite_profile(rows) or requested
    return requested


def build(source,archive,model,info=None,catalog=None,*,fit=None,donor="phoenix"):
    from donor_profiles import FIXED_PROFILES, occupant_profile, require, PINS, fingerprint
    import handling_catalog
    require(donor)
    independent=(fit or {}).get("private_handling_info",False)
    from drive_profiles import choice as select_drive
    from engine_audio import choice as select_audio
    audio=select_audio(fit or {}, archive=archive, verify=True)
    drive=select_drive(fit or {},donor)
    overrides=handling_catalog.validate((fit or {}).get("handling_overrides",{}),independent,donor=drive)
    layout=(fit or {}).get("occupant_layout")
    occupant_profile(donor,layout)
    if (donor in FIXED_PROFILES or donor not in PINS) and (info is None or catalog is None
            or (fit or {}).get("private_handling_info") is not True):
        raise ValueError("Additional donors require local vehicle info, catalog and private handling")
    if not model.isascii() or not model.isidentifier() or model.lower()!=model:
        raise ValueError("invalid model id")
    paint=(fit or {}).get("paint")
    rows=(fit or {}).get("material_plan")
    sidecar=source/"automotive.json"
    if rows is None and sidecar.is_file():
        rows=json.loads(sidecar.read_text())
    from body_colour import primary
    rgb=primary(rows)
    if rgb is not None:
        if paint or not catalog:
            raise ValueError("Native body colour requires its own compatible component catalogue")
    else:
        paint=native_paint(donor,rows,paint,catalog)
    if paint:
        from native_materials import srgb
        if not catalog or len(paint["linear_rgb"])!=3 or not all(0<=v<=1 for v in paint["linear_rgb"]):
            raise ValueError("paint requires an independent profile and linear RGB")
        from vehicle_paint import bind_vehicle_paint,paint_attributes,paint_info
        rgb=[srgb(v) for v in paint["linear_rgb"]]
        if paint["profile"]!="graphite_1_0_2_1" or max(abs(c-38) for c in rgb)>3:
            raise ValueError("no validated paint palette match")
        count=paint["material_count"]
        slots=paint["material_indices"]
        if not slots or len(set(slots))!=len(slots) or not 1<=count<=65535:
            raise ValueError("invalid paint selection")
    accents=[]
    if rows and paint:
        from automotive import relative_parts
        if len(rows)!=count:raise ValueError("material count mismatch")
        if any(rows[i]["role"] not in ("paint","metallic_paint","clearcoat") for i in slots):
            raise ValueError("paint classification mismatch")
        accents=[i for i,r in enumerate(rows) if r["role"]=="accent" and any(r["emission"])]
        slots={**dict.fromkeys(slots,36),**relative_parts(rows)}
    imported=json.loads((source/"import.json").read_bytes()) if (source/"import.json").is_file() else {}
    cfg=imported.get("configuration",{})
    if donor in FIXED_PROFILES and ("importedWheelAssembly" in imported or cfg.get("apply_seat_anchors")
            or cfg.get("panels") or cfg.get("retain_donor_windows") or (fit or {}).get("omit_visuals")
            or (fit or {}).get("seat_group_offsets")):
        raise ValueError("Fixed-body profiles require native wheels without panel or seat edits")
    assembly=imported.get("importedWheelAssembly")
    if "importedWheelAssembly" in imported:
        from wheel_assembly import validate_components
        validate_components(assembly)
        if not catalog or imported.get("configuration",{}).get("wheel_source","imported")!="imported":
            raise ValueError("Unsupported imported wheel assembly")
    from vehicle_fit import catalog_fit,uses_donor_rolling_parts
    native=catalog is not None and uses_donor_rolling_parts(assembly)
    imported_mounts=catalog is not None and not native
    if native and not assembly and fit:
        fit=catalog_fit(fit)
    files={}
    for suffix in ("","_hi","_mid"):
        stem=model+suffix
        data=(source/(stem+".zft")).read_bytes()
        if data[:5]!=b"RSC8b":raise ValueError("unsupported fragment")
        vs,gs=struct.unpack_from("<II",data,8)
        end=16+(vs&~15)
        if end+(gs&~15)!=len(data):raise ValueError("wrong fragment extents")
        section=data[16:end]
        if (name_fields(section)[0],drawable_name_field(section)[0])!=(stem,stem):
            raise ValueError("mismatched fragment identity")
        if fit or paint:
            fit=fit or {}
            from vehicle_fit import fit_brakes,exclude_sections
            if "brake_scale" in fit and not assembly:
                section=fit_brakes(section,fit["brake_scale"])
            if "exclude_box" in fit:
                section=exclude_sections(section,fit["exclude_box"],fit["expected_sections"])
            if not native and not assembly and fit.get("orient_right_wheels",False):
                from vehicle_fit import orient_right_wheels
                section=orient_right_wheels(section)
            if fit.get("seat_group_offsets") or fit.get("steering_target") is not None:
                from seat_group import translate
                from reference_data import reference
                section=translate(section,reference(donor+suffix+".zft")[1]["drawable"]["skeleton"],
                                  fit.get("seat_group_offsets",{}),not suffix,steering=fit.get("steering_target"),steering_rotation=fit.get("steering_rotation"))
            graphics=data[end:]
            if paint:
                section=bind_vehicle_paint(section,count,slots,accents)
                graphics=paint_attributes(section,graphics,count,slots)
            data=data[:8]+struct.pack("<I",len(section)|(vs&15))+data[12:16]+section+graphics
        files[stem+".zft"]=data
    with archive.open("rb") as f:
        f.seek(ENTRY)
        stock=zlib.decompress(f.read(STORED))
    key=None
    if info is not None:
        key=model+"_vehicleinfostr"
        files[key+".zmt"]=info_resource(info.read_bytes(),model,donor)
    early_info=None
    if catalog is not None:
        if key is None:raise ValueError("component catalog requires vehicle info")
        from component_catalog import link_donor_info, donor_catalog
        early_info=link_donor_info(files[key+".zmt"],donor_catalog(donor,archive,catalog),model,donor)
    if paint:
        files[key+".zmt"]=paint_info(files[key+".zmt"])
    choice=(fit or {}).get("vehicle_class")
    exclude=(fit or {}).get("omit_visuals",[])
    if independent:
        from handling_info import clone
        files[model+"_handlinginfo.zmt"]=clone(archive,model,drive)
    years={model:fit["model_year"]} if fit and "model_year" in fit else {}
    localized={model:fit["native_labels"]} if fit and "native_labels" in fit else {}
    circuits={model:imported["nativeLightCircuit"]} if catalog and "nativeLightCircuit" in imported else {}
    lamps={model:imported["nativeLampLayout"]} if catalog and "nativeLampLayout" in imported else {}
    palette={model:rgb} if rgb is not None and not paint else {}
    colour_report={}
    from body_attachments import replaced_body
    import plate_carrier
    source_plate=plate_carrier.requested(imported)
    table=extend(stock,model,donor=donor,archive=archive,lighting=lamps,circuits=circuits,palette_colours=palette,space=colour_report,imported_wheels={model:assembly} if assembly else {},localized=localized,years=years,handling={model} if independent else set(),layouts={model:layout},filters={model:exclude},classes={model:choice},vehicle_info=key,own_body=catalog is not None,early_info=early_info,paint_rgb=rgb,
                 replacement_bodies={model} if replaced_body(imported) else set(),
                 source_plates={model} if source_plate else set(),
                 donor_wheels={model} if native else set(),
                 imported_mounts={model} if imported_mounts else set())
    manifest=dict(version=1,build="1.0.2.1",modelId=model,modelHash=f"{identity(model):016x}",
                  donor=donor,infoKey=f"{hash32(key or donor+'/vehicleinfostr'):08x}",
                  files={k:hashlib.sha256(v).hexdigest() for k,v in files.items()},
                  startupBody=hashlib.sha256(table).hexdigest())
    if donor not in PINS:
        manifest["donorFingerprint"]=fingerprint(donor)
    if source_plate:
        manifest["sourcePlateRevision"]=plate_carrier.REVISION
    if circuits:
        manifest["nativeLightCircuit"]=circuits[model]
    if lamps:
        manifest["nativeLampLayout"]=lamps[model]
    if native:
        manifest["donorWheelCatalog"]=1
    elif imported_mounts:
        manifest["importedWheelMounts"]=1
    if assembly:
        manifest["importedWheelAssembly"]=assembly
        if "wheelRenderJoints" in imported:
            manifest["wheelRenderJoints"]=imported["wheelRenderJoints"]
    if imported:
        if imported.get("occupantFit",{}).get("primitives"):
            manifest["steeringBound"]=True
        if "deformationRevision" in imported:
            manifest["deformationRevision"]=imported["deformationRevision"]
        if "meshletJointRevision" in imported:
            manifest["meshletJointRevision"]=imported["meshletJointRevision"]
        if imported.get("reference","Phoenix").lower()!=donor:
            raise ValueError("Import and startup donor disagree")
        if imported.get("configuration",{}).get("retain_donor_windows"):
            manifest["retainDonorWindows"]=True
        roles=imported.get("configuration",{}).get("panels",{})
        if "nativeArticulation" in imported:
            manifest["nativeArticulation"]=imported["nativeArticulation"]
            roles=manifest["nativeArticulation"]["panels"]
        if roles:
            panels={}
            for suffix in ("","_hi","_mid"):
                name=model+suffix+".zft"
                sections=imported["tiers"][name].get("panelSections",{})
                if sections.keys()!=roles.keys():
                    raise ValueError(f"Missing or inconsistent panel assignments in {name}")
                panels[name]=sections
            manifest["panelSections"]=panels
    if localized:manifest["labelVersion"]=1
    if years:manifest["modelYear"]=years[model]
    if independent:
        from handling_info import owner_id
        manifest.update(privateHandlingInfo=True,handlingRevision=2,handlingOwner=f"{owner_id(model):016x}")
    if drive!=donor:manifest["handlingProfile"]=drive
    if audio:manifest["nativeAudio"]=audio
    if overrides:manifest["handlingOverrides"]=overrides
    if exclude:manifest["omitVisuals"]=exclude
    if layout:manifest["occupantLayout"]=layout
    if choice is not None:manifest["vehicleClass"]=choice
    if rgb is not None:
        if paint:manifest["paintRGB"]=rgb
        else:
            manifest["bodyColour"]=rgb
            manifest["factorySwatch"]=colour_report["paint"][model]
    if rows:
        manifest["materials"]=[dict(row,nativePart=slots.get(i) if paint else None)
                               for i,row in enumerate(rows)]
    if early_info:
        manifest["componentCatalog"]={"binding":"startup","profile":donor,"variants":1}
    return files,table,manifest

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("fragments",type=Path)
    p.add_argument("archive",type=Path,help="local stock packs.rpf, opened read-only")
    p.add_argument("model")
    p.add_argument("output",type=Path)
    p.add_argument("--info-body",type=Path,help="optional local decompressed Phoenix vehicle info")
    p.add_argument("--component-catalog",type=Path,help="local 1.0.2.1 donor PSO or verified 458752-byte prefix")
    p.add_argument("--fit",type=Path,help="optional brake scale and local section exclusion box JSON")
    a=p.parse_args()
    files,table,manifest=build(a.fragments,a.archive,a.model,a.info_body,a.component_catalog,fit=json.loads(a.fit.read_text()) if a.fit else None)
    a.output.mkdir(parents=True,exist_ok=False)
    for filename,content in files.items():
        (a.output/filename).write_bytes(content)
    (a.output/"startup.body").write_bytes(table)
    (a.output/"package.json").write_text(json.dumps(manifest,indent=2)+"\n")
