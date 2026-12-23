"""Studio project, source-only exchange and local compiler orchestration."""
import math
import hashlib, json, os, re, sys, tempfile, zipfile, shutil
from pathlib import Path
import mmh3

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/p) for p in ("compiler","research",".")]
from reference_data import environment
from game_resources import has_index
from vehicle_runtime.platform_support import local_app_data
import build_events
from automotive import plan
import vehicle_identity as identity
from glb_geometry import read_geometry_source
HOME=local_app_data()/"VehicleForge"
LOCAL=Path(tempfile.gettempdir())/"vehicle-forge-local"
BUILDS=HOME/"Builds"
LIB=HOME/"Installed"
import workspace_paths
from vehicle_runtime import package_storage
HOME.mkdir(parents=True,exist_ok=True)
def project_directory():
    from project_library import require
    return require(HOME)

def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def save(p,obj):
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(obj,indent=2),encoding="utf8")
    tmp.replace(p)
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def model_hash(name):
    return "%016x"%mmh3.hash64(name.encode(),signed=False)[0]
def assets(src):
    doc,_=read_geometry_source(src)
    yield src
    for item in doc.get("images",[])+doc.get("buffers",[]):
        uri=item.get("uri","")
        if not uri or uri.startswith("data:"):continue
        from glb_geometry import local_asset
        path = local_asset(src.parent, uri)
        if path.suffix.lower() not in (".png",".jpg",".jpeg",".bin"):
            raise ValueError("Unsupported external dependency "+uri)
        yield path

def wheel_corner(name):
    label = re.sub(r"[ _.-]+", "", name.lower())
    m = re.fullmatch(r"(?:\d+d)?(?:wheel|tire|tyre|rim)(front|rear|back|f|r|b)(left|right|l|r)", label)
    if m:
        return m[2][0] + ("f" if m[1].startswith("f") else "r")
    m = re.fullmatch(r"(?:\d+d)?(?:wheel|tire|tyre|rim)(left|right|l|r)(front|rear|back|f|r|b)", label)
    return m[1][0] + ("f" if m[2].startswith("f") else "r") if m else None


OPPOSITE = {"lf":"rr", "rf":"lr", "lr":"rf", "rr":"lf"}


def reversed_axles(wheels):
    return all(wheel_corner(wheels.get(k, {}).get("node", "")) == opposite
               for k, opposite in OPPOSITE.items())


def turn_vehicle(cfg):
    # Pre-multiply by 180 degrees around world Y. Anchor points are node-local.
    x,y,z,w = cfg["orientation"]
    cfg["orientation"] = [z,w,-x,-y]
    cfg["wheels"] = {k:cfg["wheels"][other] for k,other in OPPOSITE.items()}
    cfg.pop("wheel_measurements", None)
    if "seat_preview" in cfg:
        seats = {}
        for side,seat in cfg["seat_preview"].items():
            a,b,c = seat["position"]
            seats[{"left":"right","right":"left"}[side]] = dict(seat,position=[-a,b,-c])
        cfg["seat_preview"] = seats
    for key in ("steering_target","steering_normal"):
        if key in cfg:
            a,b,c=cfg[key]
            cfg[key]=[-a,b,-c]


def correct_axes(doc, blob, cfg):
    if not reversed_axles(cfg.get("wheels", {})):
        return False
    from fit_scene import inspect_scene
    measured = inspect_scene(doc, blob, cfg)["wheels"]
    if not reversed_axles(measured):
        return False
    turn_vehicle(cfg)
    result = inspect_scene(doc, blob, cfg)
    cfg["wheel_measurements"] = result["wheels"]
    cfg["wheel_meshes"] = result["wheel_meshes"]
    return True


def detect_wheels(doc):
    """Recognize unambiguous Y-up, axle-aligned wheel roots with hub pivots."""
    from vehicle_scene import IDENTITY, affine, compose, point
    nodes=doc["nodes"]
    roots={}
    centres={}
    seen=set()
    def visit(i,parent):
        if i in seen:
            raise ValueError("Shared or cyclic wheel hierarchy")
        seen.add(i)
        node=nodes[i]
        m=compose(parent,affine(node))
        name=node.get("name","")
        corner=wheel_corner(name)
        if corner:
            if corner in roots:
                raise ValueError("Ambiguous wheel roots")
            roots[corner]=dict(node=name,point=[0,0,0])
            centres[corner]=point(m,(0,0,0))
        for child in node.get("children",[]):visit(child,m)
    try:
        for i in doc["scenes"][doc.get("scene",0)]["nodes"]:visit(i,IDENTITY)
    except ValueError:
        return {}
    if set(roots)!={"lf","rf","lr","rr"}:return {}
    lf,rf,lr,rr=(centres[k] for k in ("lf","rf","lr","rr"))
    width=rf[0]-lf[0]
    length=lr[2]-lf[2]
    if width*length<=0 or (rr[0]-lr[0])*width<=0 or (rr[2]-rf[2])*length<=0:return {}
    if max(abs(lf[2]-rf[2]),abs(lr[2]-rr[2]))>abs(length)*0.05:return {}
    if max(abs(lf[0]-lr[0]),abs(rf[0]-rr[0]))>abs(width)*0.1:return {}
    return dict(wheels=roots,orientation=[0,0,0,1] if width>0 else [0,1,0,0])


def display_name(identity):
    make=" ".join(identity["manufacturer"].split())
    name=" ".join(identity["name"].split())
    if not make or (name+" ").casefold().startswith((make+" ").casefold()):
        return name
    return make+" "+name


def new(src):
    name=re.sub("[^a-z0-9_]+","_",src.stem.lower())
    p=dict(schema=1,source=str(src),name=src.stem,manufacturer="",model=name,
                category="Sports",author="",license="",version="1.0.0",description="",
                template="phoenix",config=dict(orientation=[0,0,0,1],wheels={},wheel_source="native",
                material_overrides={}),fit={})

    doc,_=read_geometry_source(src)
    values,p["identityOrigins"]=identity.detect(doc,src)
    p.update(values)
    identity.migrate(p)
    return p

class WheelConfigurationError(ValueError):
    pass


def preflight(p, *, retry=False, source_only=False):
    """One bounded repair pass on a copy. Manual projects never change implicitly."""
    import copy
    from fit_scene import auto_fit
    candidate=copy.deepcopy(p)
    cfg=candidate["config"]
    mode=cfg.get("import_mode","auto")
    if mode not in ("auto","compatibility","manual"):
        raise ValueError("Choose Automatic, Compatibility or Manual mode.")
    notes=[]
    if mode=="compatibility":
        cfg["wheel_source"]="native"
        cfg["uniform_fit"]=True
        from import_rules import apply_verified
        notes.extend(apply_verified(candidate,*read_geometry_source(Path(p["source"]))))
    if not retry:
        try:
            rows=validate(candidate, source_only=source_only)
        except WheelConfigurationError as exc:
            notes.append(str(exc))
        else:
            return candidate,rows,notes
    if mode=="manual" or cfg.get("wheel_source")!="native":
        raise WheelConfigurationError("Review wheel anchors in Wheels, or choose native wheels and automatic fitting.")
    doc,blob=read_geometry_source(Path(p["source"]))
    fit=auto_fit(doc,blob,cfg)
    if not fit:
        raise WheelConfigurationError("Could not verify two axles from wheel groups, tire clusters, arches or body proportions. Review the up axis and wheel anchors.")
    existing=cfg.get("wheels",{})
    copied = len(existing)==4 and all(w==next(iter(existing.values())) for w in existing.values())
    if not retry and not copied:
        for k,w in existing.items():
            if w.get("node") and w!=fit["wheels"].get(k):
                if w["node"]!=fit["wheels"].get(k,{}).get("node"):
                    raise WheelConfigurationError("The detected hubs conflict with an existing assignment. Use Retry detection to review a replacement.")
                fit["wheels"][k]=w
    cfg.update(fit)
    if cfg==p["config"] and notes and not retry:
        raise WheelConfigurationError(notes[0]+" No different safe fit was found.")
    notes.append("Recovered wheel positions using "+fit["recovery_method"])
    return candidate,validate(candidate, source_only=source_only),notes


def validate(p, *, source_only=False):
    identity.valid_year(p.get("modelYear",""))
    if any(any(c in str(p.get(k,"")) for c in "\t\r\n\0") for k in ("name","manufacturer","modelName","variant")):
        raise ValueError("Vehicle names must be single-line text.")
    model=p["model"]
    if not re.fullmatch("[a-z][a-z0-9_]{1,47}",model) or model in {"con","prn","aux","nul","phoenix","deviant"} or re.fullmatch("(com|lpt)[0-9]",model):
        raise ValueError("Choose a unique lower-case ID, starting with a letter, 2–48 characters.")
    if not p["name"].strip() or not re.fullmatch(r"\d+\.\d+\.\d+",p["version"]):
        raise ValueError("Provide a display name and version x.y.z")
    if p["schema"]!=1 or p["template"] not in ("phoenix","deviant"):raise ValueError("Unsupported template or project version")
    donor=p["template"]
    if p["config"].get("donor","phoenix")!=donor:
        raise ValueError("Project and geometry donors disagree")
    retain=p["config"].get("retain_donor_windows",False)
    if type(retain) is not bool:
        raise ValueError("Invalid window mode")
    if retain:
        from panels import JOINTS
        panels=p["config"].get("panels")
        if not isinstance(panels,dict) or panels.keys()!=JOINTS.keys():
            raise ValueError("Retaining donor windows requires both front doors, hood and trunk")
    if donor=="deviant" and (not retain or p["config"].get("wheel_source")!="native"
            or p["fit"].get("private_handling_info") is not True or p["fit"].get("handling_overrides")
            or p["fit"].get("occupant_layout")
            or p["fit"].get("omit_visuals") or p["fit"].get("paint")
            or "exclude_box" in p["fit"] or "seat_group_offsets" in p["fit"]):
        raise ValueError("Unsupported Deviant fit. Use native wheels, retained windows and default private handling")
    if p["config"].get("apply_seat_anchors") and not (p["config"].get("seat_preview") or "steering_target" in p["config"]):
        raise ValueError("Set a seat or steering anchor before enabling native occupant translation")
    if "steering_normal" in p["config"]:
        import numpy as np
        normal=np.asarray(p["config"]["steering_normal"],dtype=float)
        if normal.shape!=(3,) or not np.isfinite(normal).all() or np.linalg.norm(normal)<1e-8:
            raise ValueError("Steering plane normal must be a nonzero finite XYZ vector")
    if type(p["fit"].get("private_handling_info",False)) is not bool:
        raise ValueError("Invalid handling profile mode")
    import handling_catalog
    handling_catalog.validate(p["fit"].get("handling_overrides",{}),p["fit"].get("private_handling_info",False))
    h=model_hash(model)
    if not source_only or has_index(HOME):
        from reference_data import stock_ids
        stock={item.zfill(16) for item in stock_ids(HOME)}
        if len(stock)!=327:
            raise ValueError("Prepare verified local vehicle references first")
        if h in stock:raise ValueError("Collision with stock model "+h)
    for m in package_storage.installed(HOME, checked=not source_only).glob("*/package.json"):
        q=load(m)
        if q["modelHash"]==h and q["modelId"]!=model:raise ValueError("Installed model hash collision")
    src=Path(p["source"]).resolve()
    for path in assets(src):
        if not path.is_file():raise ValueError("Missing "+str(path))
    doc,blob=read_geometry_source(src)
    if doc.get("_skipped_guides") and build_events.on_stage:
        print("Warning: skipped point/line primitives without vehicle surfaces:",doc["_skipped_guides"])
    cfg=p["config"]
    if cfg.get("lighting"):
        from light_assignments import resolve
        resolve(doc,blob,cfg)
    rows=plan(doc,cfg["material_overrides"])
    if not rows:raise ValueError("Assign materials to the source before building")
    nodes=[n.get("name") for n in doc["nodes"]]
    if set(cfg.get("wheels",{}))!={"lf","rf","lr","rr"} or not all(
            w.get("node") for w in cfg["wheels"].values()):
        raise WheelConfigurationError("Wheel assignments are incomplete. Checking geometry and native fallback.")
    if any(len(w.get("point",[]))!=3 or not all(math.isfinite(x) for x in w["point"]) for w in cfg["wheels"].values()):
        raise WheelConfigurationError("Each hub needs three finite coordinates.")
    if cfg.get("anchor_only") and cfg.get("wheel_source")!="native":
        raise WheelConfigurationError("Estimated hubs require native wheels.")
    if cfg.get("ground_planes") or cfg.get("anchor_only"):
        from fit_scene import inspect_scene
        report=inspect_scene(doc,blob,cfg)
        if set(cfg.get("ground_planes",[]))-set(report["ground_planes"]):
            raise WheelConfigurationError("The ground surface changed. Retry detection on the current source.")
        if set(cfg.get("anchor_only",[]))!={k for k,w in report["wheels"].items() if w.get("anchor_only")}:
            raise WheelConfigurationError("Wheel structure changed. Retry detection to refresh the measured hubs.")
    if len({w["node"] for w in cfg["wheels"].values()})!=4:
        from fit_scene import inspect_scene
        measured=inspect_scene(doc,blob,cfg)["wheels"]
        if (cfg.get("wheel_source")!="native" or len(measured)!=4 or
            any(w["node"]!=measured[k]["node"] or
                math.dist(measured[k]["center"],measured[k]["anchor"])>.3*measured[k]["radius"]
                for k,w in cfg["wheels"].items())):
            raise WheelConfigurationError("These shared wheel anchors do not match the measured hubs. Retry detection in Import Diagnostics or review Wheels.")
    for w in cfg["wheels"].values():
        if nodes.count(w["node"])!=1:raise ValueError("Wheel node missing or ambiguous: "+w["node"])
    if "panels" in cfg:
        from complex_drawable import scene_nodes
        from panels import assignments
        assignments(doc,cfg,scene_nodes(doc,cfg)[0])
    return rows

def export(p,dest):
    validate(p, source_only=True)
    if not p["license"].strip():raise ValueError("Specify redistribution rights before export")
    src=Path(p["source"]).resolve()
    files={f.relative_to(src.parent).as_posix():f for f in assets(src)}
    if dest.resolve() in files.values():raise ValueError("Choose a different destination")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        pending=Path(tmp)/"pending.zip"
        with zipfile.ZipFile(pending,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("vehicle.json",json.dumps(dict(p,source="assets/"+src.name)))
            for key,f in files.items():
                z.write(f,"assets/"+key)
        from package_security import check_members
        with zipfile.ZipFile(pending) as z:
            check_members(z)
        pending.replace(dest)

def unpack(src):
    with zipfile.ZipFile(src) as z:
        from package_security import check_members
        check_members(z)
        root=Path(tempfile.mkdtemp(dir=project_directory()))
        try:
            root=root.resolve(strict=True)
            for key in z.namelist():
                dst=(root/key).resolve()
                if key!="vehicle.json" and (not dst.is_relative_to(root/"assets") or dst.suffix.lower() not in {".glb",".gltf",".bin",".png",".jpg",".jpeg"}):
                    raise ValueError("Unexpected archive member")
                if ":" in key or (os.path.isreserved(dst) if hasattr(os.path,"isreserved") else dst.is_reserved()):raise ValueError("Unsafe member")
                dst.parent.mkdir(exist_ok=True,parents=True)
                with z.open(key) as r,dst.open("xb") as w:shutil.copyfileobj(r,w)
            path=root/"vehicle.json"
            p=load(path)
            from glb_geometry import safe_asset
            source=safe_asset(root,p["source"])
            if not source.is_relative_to(root/"assets") or source.suffix.lower() not in (".glb",".gltf"):raise ValueError("Invalid vehicle source")
            p["source"]=str(source)
            save(path,p)
            return path
        except BaseException:
            shutil.rmtree(root)
            raise

def validate_with_output(p, *, source_only=False):
    candidate,rows,notes=preflight(p, source_only=source_only)
    for note in notes:print(note,flush=True)
    if build_events.on_stage:
        for row in rows:
            if row["notes"]:
                print("Warning:", row.get("name", ""), row["notes"], flush=True)
    return candidate,rows

def native_build_inputs(donor="phoenix", *, retained=False):
    from reference_data import reference, stock_index, ensure_donor
    from struct import error as struct_error
    from zlib import error as zlib_error
    build_events.stage("Native build prerequisites")
    try:
        paths=environment(HOME, compile_only=True)
        from donor_profiles import require, check_inputs, TIERS
        if require(donor)=="deviant":
            ensure_donor(donor)
            paths=environment(HOME, compile_only=True)
        if donor=="deviant" or retained:
            check_inputs(donor,paths["archive"])
        else:
            for suffix in TIERS:
                path,_=reference(donor+suffix+".zft")
            if not (path.parent/"vehicle-info.bin").is_file():
                raise ValueError("Missing local vehicle-info.bin")
        stock_index(Path(paths["archive"]))
    except (OSError,ValueError,KeyError,struct_error,zlib_error) as exc:
        hint=("run tools/Start-Studio.ps1 -BuildEncoder (docs/BUILD.md)" if os.name=="nt"
              else "follow the native build steps in docs/LINUX.md")
        raise ValueError(f"Native build prerequisites: {exc}. "
                         "Run Original game files & resources > Scan and prepare for the matching title. "
                         f"If the encoder is missing, {hint}.") from exc
    print("Native build prerequisites passed: encoder, reference tiers and stock metadata.",flush=True)
    return paths


def compile_project(p):
    paths=native_build_inputs(p.get("template","phoenix"),
                              retained=p.get("config",{}).get("retain_donor_windows",False))
    build_events.stage("Project validation")
    if not build_events.on_stage: print("10  Checking source and profile",flush=True)
    p,_=validate_with_output(p)
    if reversed_axles(p["config"]["wheels"]):
        import copy
        p=copy.deepcopy(p)
        if correct_axes(*read_geometry_source(Path(p["source"])),p["config"]):
            print("Corrected reversed vehicle direction from four measured wheel positions and labels.",flush=True)
        else:
            raise ValueError("Wheel labels contradict assigned corners. Check vehicle orientation and wheel roots.")
    import import_reference_vehicle, startup_package
    src=Path(p["source"]).resolve()
    model=p["model"]
    tmp=Path(tempfile.mkdtemp(prefix=model+"-",dir=package_storage.builds(HOME,write=True)))
    save(tmp/"config.json",p["config"])
    raw=tmp/"resources"
    build_events.stage("Source geometry and material analysis")
    if not build_events.on_stage: print("25  Building geometry, materials and three native LODs",flush=True)
    saved=sys.argv
    try:
        sys.argv=["import",str(src),str(raw),"--config",str(tmp/"config.json"),"--model-id",model,
                  "--base-color-tools",paths["tools"]]
        import_reference_vehicle.main()
    finally:sys.argv=saved
    build_events.stage("Metadata generation")
    if not build_events.on_stage: print("80  Linking local reference metadata",flush=True)
    finish(p,raw,tmp/"native")
    build_events.stage("Native Compatibility Preflight")
    from native_preflight import check_package
    check_package(tmp/"native",model)
    from occupant_pose import record_build
    record_build(p,tmp)
    print("Structural checks passed — primary skeleton, bind transforms, rigid geometry and three LODs.")
    print("Runtime status — Experimental. Gameplay and assembled components require a separate native test.")
    if not build_events.on_stage: print("100  "+str(tmp/"native"),flush=True)
    return tmp/"native"

NATIVE_BRAKE_SCALE = 0.4


def effective_fit(p):
    """Apply verified wheel profile defaults even for projects saved before Auto Import."""
    fit = p["fit"].copy()
    if p["template"] in ("phoenix","deviant") and p["config"].get("wheel_source", "native") == "native":
        fit.setdefault("brake_scale", NATIVE_BRAKE_SCALE)
    if p["template"] in ("phoenix","deviant") and p["config"].get("wheel_source", "imported") == "native":
        # Also correct resources built before the compiler applied this at import.
        fit["orient_right_wheels"] = True
    else:
        # A previous native-wheel Auto Import must not rotate imported geometry.
        fit.pop("orient_right_wheels", None)
    return fit


def finish(p,raw,out):
    import startup_package
    paths=environment(HOME, compile_only=True)
    fit=effective_fit(p)
    fit["native_labels"]=bool(p["manufacturer"].strip())
    if "modelYear" in p:
        fit["model_year"]=int(p["modelYear"] or -1)
    if any(key in fit for key in ("seat_group_offsets","seat_group_yaws","steering_target","steering_rotation")):raise ValueError("Use source occupant anchors")
    if p["config"].get("apply_seat_anchors"):
        from seat_group import anchor_offsets, steering_position, steering_orientation
        from reference_data import reference as load_reference
        doc,blob=read_geometry_source(Path(p["source"]))
        ref=load_reference(p["template"]+".zft")[1]
        if p["config"].get("seat_preview"):
            fit["seat_group_offsets"]=anchor_offsets(doc,p["config"],ref)
        steering=steering_position(doc,blob,p["config"],ref)
        if steering is not None:
            fit["steering_target"]=steering
            rotation=steering_orientation(doc,blob,p["config"],ref)
            if rotation is not None:fit["steering_rotation"]=rotation
            elif "steering_normal" in p["config"]:raise ValueError("Cannot map this steering plane normal to the native steering joint")
        elif "steering_normal" in p["config"]:
            raise ValueError("Set a steering target before compiling the steering plane normal")
        if "seat_group_offsets" not in fit and steering is None:
            raise ValueError("Set a seat or steering anchor before enabling native occupant translation")
    import reference_data
    from donor_profiles import info_path
    donor=p["template"]
    info=info_path(reference_data.reference(donor+".zft")[0].parent,donor)
    files,body,manifest=startup_package.build(raw,Path(paths["archive"]),p["model"],
        info,Path(paths["catalog"]),fit=fit,donor=donor)
    build_events.stage("Package creation")
    out.mkdir()
    for key,v in files.items():(out/key).write_bytes(v)
    (out/"startup.body").write_bytes(body)
    manifest["identity"]={k:p[k] for k in ("name","manufacturer","category","author","license","version","description")}
    manifest["identity"].update({k:p.get(k,"") for k in ("modelName","modelYear","variant")})
    from identity_text import labels,candidate
    words=labels(p["model"],manifest["identity"])
    manifest["localization"]={f"{k:08x}":v for k,v in words.items()}
    # A missing optional text schema must not break ordinary geometry builds.
    try:
        private_text=candidate(Path(paths["archive"]),words)
    except (OSError,ValueError) as exc:
        print("Local text preview unavailable:",exc)
    else:
        (out.parent/"identity-text.preview.bin").write_bytes(private_text)
    save(out/"package.json",manifest)
