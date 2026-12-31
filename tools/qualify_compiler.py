"""Resume real, isolated three-tier package trials, one record per donor/mode.

Uses only the configured local game and the repository's synthetic panel
fixture. The results are compile evidence, never automatic gameplay passes.
Run from an initialized source tree, e.g.
python tools/qualify_compiler.py --work <private-output-folder> --jobs 3
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/p) for p in ("compiler","research","studio",".")]
FIXTURE = ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle"
MODES = ("native","imported","mixed")


def code_fingerprint():
    """Only production build inputs affect this evidence, not UI strings."""
    fingerprint = hashlib.sha256()
    files = [Path(__file__),FIXTURE,FIXTURE.with_suffix(".glb"),ROOT/"studio/project.py"]
    for folder in ("compiler","research","vehicle_runtime"):
        files.extend(sorted((ROOT/folder).glob("*.py")))
    for path in files:
        data = path.read_bytes()
        if path.name=="donor_support.py":
            # Ignore only the output checksum of this very pass. The
            # qualification policy and the input index remain in the stamp.
            import re
            data,n=re.subn(rb'(?m)^DIGEST = "[0-9a-f]{64}"',b'DIGEST = "<derived>"',data)
            if n!=1:
                raise ValueError("Cannot identify the derived qualification digest")
        if path.suffix!=".glb":
            data = data.replace(b"\r\n",b"\n")
        fingerprint.update(hashlib.sha256(data).digest())
    return fingerprint.hexdigest()


def modes(name):
    from donor_profiles import FIXED_PROFILES
    from donor_support import evidence
    return (MODES[:1] if name in FIXED_PROFILES or name=="deviant" or evidence(name)["mounts"]!=4
            else MODES)


def geometry_fixture(folder, ref, project, cfg):
    """Match the fixture's axle labels on long chassis, leaving the original intact.

    The short test body is deliberately kept; this is a writer and ownership
    regression, not evidence that a saloon is a good visual fit for a truck.
    """
    src = FIXTURE.with_suffix(".glb")
    points = {row["bone"][6:]:row["centre"] for row in ref["wheel_mounts"]}
    pitch = sum(points[c][1] for c in ("lf","rf"))*.5 - sum(points[c][1] for c in ("lr","rr"))*.5
    if pitch<=4.2 and not cfg.get("retain_donor_windows"):
        return src
    doc,data=project.read_geometry_source(src)
    nodes = {node["name"]:node for node in doc["nodes"]}
    if pitch>4.2:
        for key, wheel in cfg["wheels"].items():
            x,y,z=points[key]
            nodes[wheel["node"]]["translation"] = [x,0.33,-y]
    if cfg.get("retain_donor_windows"):
        # Position the fixture's four hinged boxes at the required, unedited
        # stock pivots. Keep the driver's side, wheel scale and mesh extents.
        from complex_drawable import scene_instances
        from panels import JOINTS
        matrix=scene_instances(doc,cfg,ref,placement_only=True)
        pivots = {b["name"]:b["pivot"] for b in ref["drawable"]["skeleton"]}
        for role, parts in cfg["panels"].items():
            node=nodes[parts[0]["node"]]
            mesh=doc["meshes"][node["mesh"]]
            bounds=doc["accessors"][mesh["primitives"][0]["attributes"]["POSITION"]]
            edge=bounds["max" if role=="hood" else "min"][2]
            x,y,z=pivots[JOINTS[role]]
            node["translation"]=[(x-matrix[0][3])/matrix[0][0],(z-matrix[1][3])/matrix[1][1],
                                 (-y-matrix[2][3])/matrix[2][2]-edge]
    text=json.dumps(doc,separators=(",",":")).encode()
    text+=b" "*(-len(text)%4)
    data=bytes(data)
    data+=bytes(-len(data)%4)
    path=folder/"axle-fixture.glb"
    path.write_bytes(struct.pack("<4sIIII",b"glTF",2,28+len(text)+len(data),len(text),0x4e4f534a)+
                     text+struct.pack("<II",len(data),0x004e4942)+data)
    return path


def trial(name, mode, temp):
    import project
    import reference_data
    from title_data import definitions
    from vehicle_runtime import library
    from late_vehicle_package import hash32
    from donor_profiles import fingerprint

    model="vfcert_"+format(hash32(name),"08x")
    paths=project.native_build_inputs(name,retained=name=="deviant")
    ref=reference_data.reference(name+".zft")[1]
    row=project.load(FIXTURE)
    row.update(template=name,model=model,fit=dict(private_handling_info=True))
    cfg=row["config"]
    cfg.update(donor=name,apply_seat_anchors=False,cabin={"mode":"auto"},
               wheel_source="native" if mode=="native" else "imported")
    if mode=="mixed":
        cfg["retain_native_tyres"]=True
    if name=="deviant":
        # The existing four-panel retained-glass profile requires explicit guides.
        cfg["retain_donor_windows"]=True
        cfg["panels"]={role:[{"node":node}] for role,node in
                       (("door_left","DoorLeft"),("door_right","DoorRight"),("hood","Hood"),("trunk","Deck"))}
    fixture=geometry_fixture(temp,ref,project,cfg)
    row["source"]=str(fixture)
    project.validate(row)
    project._compile_native(row,paths,temp,temp/"raw")
    output=temp/"native"
    item=library.check_build(output)
    if (item["modelId"]!=model or item["donor"]!=name or len(item["files"])!=5
            or not item.get("handlingOwner")):
        raise ValueError("Invalid compiled resource set")
    wheels=item.get("importedWheelAssembly",[])
    if mode=="native" and wheels or mode!="native" and "rims" not in wheels:
        raise ValueError("Unexpected wheel ownership")
    if ("tyres" in wheels)!=(mode=="imported"):
        raise ValueError("Unexpected tyre assignment")
    defs=definitions((output/"startup.body").read_bytes(), expected=328)
    from title_data import vehicles
    if defs.pop(model,None) is None or defs!=vehicles(Path(paths["archive"])):
        raise ValueError("Original model identities changed in compiled result")
    def digest(member):
        return hashlib.sha256(member.read_bytes()).hexdigest()
    return dict(passed=True,source=fingerprint(name),model=model,fixture=digest(fixture),
                owners=sorted(wheels),files={k:digest(output/k) for k in sorted(item["files"])},
                startup=digest(output/"startup.body"),originals=len(defs))


def process(group):
    import game_resources as gr
    from local_game_resources import LocalGameResources
    import reference_data
    from tools.setup_sources import prepare_included
    from donor_support import eligible
    workspace=Path.cwd()
    if (gr.home()!=workspace/"Local"/"VehicleForge" or group["code"]!=code_fingerprint()
            or any(name not in eligible() or mode not in modes(name) for name,mode in group["tasks"])):
        raise ValueError("Wrong isolation, revision or trial set")
    title=Path(group["title"])
    reader=LocalGameResources(title)
    if group["stamp"]!=reader.snapshot():
        raise ValueError("Title source changed")
    gr.save("compiler-trial",dict(directory=str(title.parent),title=str(title),catalog=group["catalog"]))
    reference_data.prepare(title,group["catalog"],"",profile=gr.read()["profiles"]["compiler-trial"],
                           allow_partial=True,reuse=True)
    prepare_included()
    for name,mode in group["tasks"]:
        key=name+"-"+mode
        target=Path(group["work"])/"compiler"
        start=time.monotonic()
        result=dict(code=group["code"],stamp=group["stamp"],donor=name,mode=mode)
        with (target/(key+".log")).open("w",encoding="utf-8") as log, redirect_stdout(log), redirect_stderr(log):
            try:
                with tempfile.TemporaryDirectory(dir=workspace,prefix="trial-") as tmp:
                    result.update(trial(name,mode,Path(tmp)))
            except Exception as exc:
                traceback.print_exc()
                result.update(passed=False,error=type(exc).__name__,reason=str(exc))
        if reader.snapshot()!=group["stamp"]:
            raise ValueError("Title source changed during compilation")
        result["seconds"]=round(time.monotonic()-start,3)
        gr.write_json(target/(key+".json"),result)
        print(key,"PASS" if result["passed"] else "FAIL "+result["reason"][:150],
              result["seconds"],flush=True)

def isolated(group):
    with tempfile.TemporaryDirectory(dir=group["work"],prefix="qualification-") as root:
        loc=Path(root)
        for folder in ("Local","Roaming","Temp"):
            (loc/folder).mkdir()
        child=dict(os.environ,LOCALAPPDATA=str(loc/"Local"),APPDATA=str(loc/"Roaming"),
                   TMP=str(loc/"Temp"),TEMP=str(loc/"Temp"),OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",
                   PYTHONUTF8="1",QT_QPA_PLATFORM="offscreen")
        subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--process"],
                       cwd=loc,env=child,input=json.dumps(group).encode("ascii"),check=True)


def run(work, names=(), *, jobs=2, fresh=False, override=None):
    import game_resources as gr
    import reference_data
    from local_game_resources import LocalGameResources
    from vehicle_runtime.package_storage import ordinary_path, require_space
    from donor_support import eligible
    if not 1<=jobs<=6:
        raise ValueError("Choose 1 to 6 local workers")
    env=reference_data.environment(gr.home(),compile_only=True)
    reader=LocalGameResources(env["title"])
    reader.verify_title()
    names=sorted(set(names or eligible()))
    if set(names)-eligible():
        raise ValueError("Only structurally verified donors can enter this trial")
    out=work/"compiler"
    gr.check_output(out)
    out.mkdir(parents=True,exist_ok=True)
    ordinary_path(out)
    require_space(out,jobs*400*1024**2,"donor qualification")
    common=dict(work=str(work),title=str(env["title"]),catalog=str(env["catalog"]),
                code=code_fingerprint(),stamp=reader.snapshot())
    tasks=[]
    for name in names:
        for mode in modes(name):
            if override and override!=mode:
                continue
            path=out/(name+"-"+mode+".json")
            if not fresh and path.is_file() and not path.is_symlink():
                item=json.loads(path.read_text(encoding="utf-8"))
                if (item.get("code")==common["code"] and item.get("stamp")==common["stamp"]
                        and item.get("donor")==name and item.get("mode")==mode):
                    continue
            tasks.append((name,mode))
    print(len(names),"structurally eligible,",len(tasks),"new trials,",common["code"],flush=True)
    # Bound temporary reference growth and retain only proof and text logs.
    groups=[dict(common,tasks=tasks[i:i+6]) for i in range(0,len(tasks),6)]
    start=time.monotonic()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(isolated,groups))
    if reader.snapshot()!=common["stamp"] or code_fingerprint()!=common["code"]:
        raise ValueError("Input changes during qualification. Rerun to refresh.")
    print("Elapsed seconds",round(time.monotonic()-start,2),flush=True)


if __name__=="__main__":
    if sys.argv[1:]==["--process"]:
        process(json.load(sys.stdin))
    else:
        p=argparse.ArgumentParser(description=__doc__)
        p.add_argument("--work",required=True,type=Path)
        p.add_argument("--jobs",type=int,default=2)
        p.add_argument("--mode",choices=MODES)
        p.add_argument("--fresh",action="store_true")
        p.add_argument("models",nargs="*")
        args=p.parse_args()
        run(args.work.resolve(),args.models,jobs=args.jobs,fresh=args.fresh,override=args.mode)
