"""Optional deployment for a private, isolated 1.0.2.1 development copy."""
import hashlib,os,shutil,subprocess,sys,tempfile,zlib
from contextlib import ExitStack
from contextvars import ContextVar
import workspace_paths
from pathlib import Path
from reference_data import stock_ids, environment
from project import HOME,load,save
from .library import locked,refresh
from .startup import compile_set,ENTRY,STORED
from .platform_support import no_window_flags, require_windows_runner

play_helper = ContextVar("verified_play_helper", default=None)

def idle(profile):
    require_windows_runner()
    import csv
    import time
    name = profile["process"].casefold()
    helper = play_helper.get() if name == "larp.exe" else None
    # Compare exact CSV fields locally. A short launcher probe can overlap
    # Play. Recheck it, but never exempt another process with the same name.
    for attempt in range(3 if helper else 1):
        if attempt:
            time.sleep(0.35)
        tasks = subprocess.check_output(
            ["tasklist.exe", "/fo", "csv", "/nh"], stderr=sys.stderr,
            creationflags=no_window_flags())
        rows = csv.reader(tasks.decode("latin1").splitlines())
        matches = [row for row in rows if row and row[0].casefold() == name
                   and not (helper and len(row) > 1 and row[1] == str(helper))]
        if not matches:
            return
    raise ValueError(f"Close the test host first: {profile['process']} is already running. "
                     "Exit the game and press Play again.")

from . import runners
from .package_storage import storage_id

def same_volume(source, destination):
    return source.stat().st_dev == destination.stat().st_dev


def stage(key=runners.REFERENCE):
    require_windows_runner()
    base=runners.require(key)
    path=base/"multi-host.json"
    cfg=load(path)
    previous_profile=path.read_bytes()
    root=Path(cfg["root"]).resolve(strict=True)
    target=(root/cfg["provider"]).resolve()
    archive=runners.isolated_archive(cfg["privateArchive"],environment(HOME)["archive"])
    if not target.is_relative_to(root/"data") or target.name!="vise_addons":
        raise ValueError("Unsafe startup resource provider path")
    with locked(), ExitStack() as staging:
        if runners.archive_in_use(archive,key):
            raise ValueError("A separate private game copy is required")
        idle(cfg)
        work=Path(staging.enter_context(tempfile.TemporaryDirectory(dir=target.parent,prefix=".vehicles-")))
        checksum=compile_set(work,base)
        refresh(base)
        idle(cfg)
        backup=Path(tempfile.mkdtemp(dir=workspace_paths.root(HOME),prefix="restore-"))
        # Rename live VFS directories only on the runner volume. Keep the
        # durable restore copy on the workspace volume, verified before swap.
        rollback=backup/"provider"
        if target.exists() and not same_volume(target,backup):
            from .package_storage import scan, copy_verified
            for src,rel,info in scan(target,Path("provider")):
                if info is None:
                    (backup/rel).mkdir()
                else:
                    copy_verified(src,backup/rel)
            rollback=target.parent/(".previous-"+backup.name)
        with archive.open("r+b") as f, ExitStack() as transaction:
            f.seek(ENTRY)
            previous=f.read(STORED)
            if len(previous)!=STORED or hashlib.sha256(zlib.decompress(previous)).hexdigest()!=cfg["lastBody"]:
                raise ValueError("Unknown private host state")
            (backup/"previous.deflate").write_bytes(previous)
            (backup/"profile.json").write_bytes(previous_profile)
            new=(work/"startup.deflate").read_bytes()
            if len(new)!=STORED:raise ValueError("Invalid startup resource size")

            def write_payload(payload):
                f.seek(ENTRY)
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())

            def restore_provider():
                if rollback.exists():
                    rollback.rename(target)

            def undo_new_provider():
                if not work.exists() and target.exists():
                    target.rename(work)

            def restore_profile():
                if path.read_bytes() != previous_profile:
                    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                        restored=Path(stream.name)
                        stream.write(previous_profile)
                        stream.flush()
                    try:
                        restored.replace(path)
                    finally:
                        restored.unlink(missing_ok=True)

            # Register conditional recovery before each mutation. A signal can
            # arrive after the filesystem operation but before Python returns.
            if target.exists():
                transaction.callback(restore_provider)
                target.rename(rollback)
            transaction.callback(undo_new_provider)
            work.rename(target)
            if new!=previous:
                transaction.callback(write_payload,previous)
                write_payload(new)
            f.seek(ENTRY)
            if f.read(STORED)!=new:raise IOError("Private readback failed")
            transaction.callback(restore_profile)
            save(path,dict(cfg,lastBody=checksum))
            transaction.pop_all()
            if rollback.parent != backup and rollback.exists():
                shutil.rmtree(rollback,ignore_errors=True)
    return backup

if __name__=="__main__":print(stage())


def verified_snapshot(provider, index, cfg):
    from project import digest
    from .library import ordinary_path
    from startup_family import PLATE_POLICY
    if index.get("platePolicy") != PLATE_POLICY:
        return False
    files = index.get("stagedFiles")
    required = {"startup.deflate","resources.tsv","vehicles.lang",
                "changesets/ccs_core_vehicle_nonrpf.meta"}
    if not isinstance(files,dict) or not required.issubset(files):
        return False
    actual = {p.relative_to(provider).as_posix() for p in provider.rglob("*")
              if p.is_file() and p.name!="index.json"}
    if actual != set(files):
        return False
    for relative in actual:
        file = provider/relative
        ordinary_path(file)
        if digest(file)!=files[relative]:
            return False
    archive = runners.isolated_archive(cfg["privateArchive"],environment(HOME)["archive"])
    with archive.open("rb") as stream:
        stream.seek(ENTRY)
        return hashlib.sha256(zlib.decompress(stream.read(STORED))).hexdigest()==cfg["lastBody"]


def check_installed_catalog(base, rows):
    """Missing packages are not confirmed uninstalls. Keep the last good snapshot."""
    from .package_storage import runtime_data
    from .library import ordinary_path
    catalog = runtime_data(base) / "catalog.json"
    ordinary_path(catalog, missing=True)
    if not catalog.exists():
        return
    entries = load(catalog)
    if not isinstance(entries, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("model"), str)
        for item in entries
    ):
        raise ValueError("Invalid installation catalog. Review the Package Manager before launch.")
    missing = {item["model"] for item in entries} - {row["modelId"] for row in rows}
    if missing:
        raise ValueError("Missing installed packages: " + ", ".join(sorted(missing)) +
                         ". Reconnect the workspace or reinstall the missing packages before launch.")


def launch_prepared(key=runners.REFERENCE, *, wait=False, options=None):
    """Reuse a current startup snapshot and stage pending package changes safely."""
    require_windows_runner()
    from .library import discover
    from .package_status import revision
    base = runners.require(key)
    cfg = load(base/"multi-host.json")
    idle(cfg)
    root = Path(cfg["root"]).resolve(strict=True)
    provider = (root/cfg["provider"]).resolve()
    if not provider.is_relative_to(root/"data") or provider.name!="vise_addons":
        raise ValueError("Unsafe startup resource provider path")
    rows = list(discover(base))
    check_installed_catalog(base, rows)
    try:
        index = load(provider/"index.json")
        current = (index.get("packageStore")==storage_id(base) and
                   index["body"] == cfg["lastBody"] and
                   index["models"] == sorted(row["modelId"] for row in rows) and
                   index.get("revisions") == {row["modelId"]:revision(row) for row in rows} and
                   verified_snapshot(provider,index,cfg))
    except (OSError,ValueError,TypeError,KeyError,zlib.error):
        current = False
    if not current:
        print("Startup changes pending. Preparing verified snapshot.",flush=True)
        stage(key)
    if options is not None:
        return launch(key, wait=wait, options=options)
    return launch(key, wait=True) if wait else launch(key)


def launch(key=runners.REFERENCE, *, wait=False, options=None):
    """Launch a locally configured reference host with the current snapshot."""
    require_windows_runner()
    base=runners.require(key)
    cfg=load(base/"multi-host.json")
    root=Path(cfg["root"]).resolve(strict=True)
    provider=root/cfg["provider"]
    with locked():
        idle(cfg)
        index=load(provider/"index.json")
        from startup_family import PLATE_POLICY
        if index.get("platePolicy") != PLATE_POLICY:
            raise ValueError("Startup plate policy changed. Rebuild startup before launch.")
        rows=refresh(base)
        if index.get("packageStore")!=storage_id(base):
            raise ValueError("Package storage changed. Rebuild startup before launch.")
        if index["models"]!=sorted(row["modelId"] for row in rows) or index["body"]!=cfg["lastBody"]:
            raise ValueError("Installed set changed. Rebuild startup before launch.")
        from .package_status import revision, record_launch
        if "revisions" in index and index["revisions"]!={r["modelId"]:revision(r) for r in rows}:
            raise ValueError("Package content changed. Rebuild startup before launch.")
        expected={r["modelId"]:r.get("handlingOverrides",{}) for r in rows if r.get("privateHandlingInfo")}
        if (expected and index.get("handlingRevision")!=2) or index.get("handling",{})!=expected or (expected and
                index.get("handlingDigest")!=hashlib.sha256((provider/"sdk_addons/vehiclehandling.zmt").read_bytes()).hexdigest()):
            raise ValueError("Handling catalog changed or missing. Rebuild startup before launch.")
        env=os.environ.copy()
        env.update(cfg["environment"])
        if key!=runners.REFERENCE:
            from .runner_storage import identity, reuse, startup_options
            startup_options(identity(runners.executable(key)), env)
            provider = reuse(runners.executable(key), Path(environment(HOME)["archive"]).resolve().parent, env, idle, provider, external=options is not None)
        env.pop("VEHICLE_FORGE_STARTUP_ARCHIVE",None)
        if cfg.get("archiveOverlay")=="startup-v1":
            env["VEHICLE_FORGE_STARTUP_ARCHIVE"]=cfg["privateArchive"]
        from .package_storage import runtime_data
        runtime_home=runtime_data(base)
        if key!=runners.REFERENCE or runtime_home!=base:
            env["LOCALAPPDATA"]=str(runtime_home.parent)
        if key!=runners.REFERENCE:
            env.pop("LARP_MODS_DIR",None)
        if rows:
            env["VISE_PRIVATE_STARTUP_ADDONS"]="1"
            env["VISE_VEHICLE_LABELS"]=str(provider/"vehicles.lang")
            env["VISE_STARTUP_RESOURCES"]=str(provider/"resources.tsv")
        else:
            for field in ("VISE_STARTUP_RESOURCES","VISE_PRIVATE_STARTUP_ADDONS","VISE_PRIVATE_EARLY_FRAGMENTS"):
                env.pop(field,None)
        logs=root/"logs"
        check=logs/"studio-session.check"
        check.write_text("\n".join(stock_ids(HOME)+[r["modelHash"] for r in rows])+"\n",encoding="ascii")
        env["VEHICLE_SDK_WORLD_CONTROL"]=str(check)
        env["VEHICLE_SDK_LOAD_GATE"]=str(logs/"studio-session.disabled")
        env["VISE_PRIVATE_EARLY_INFO"]="1"
        output=workspace_paths.root(HOME)
        if output!=HOME:
            output=output/"Logs"/base.parent.name
            output.mkdir(parents=True,exist_ok=True)
        else:
            output=logs
        with (output/"studio-session.log").open("wb") as stream:
            arguments = cfg["arguments"]
            if options is not None:
                if arguments[0] != "run" or arguments[2] != "--execute":
                    raise ValueError("Unexpected runner launch contract.")
                arguments = [*arguments[:3], *options]
            command=[str(runners.executable(key)),*arguments]
            options=dict(cwd=root,env=env,creationflags=no_window_flags(),
                         stdout=stream,stderr=subprocess.STDOUT)
            if cfg.get("sharedGameSource"):
                from .shared_game import launch_shared
                child=launch_shared(cfg,Path(cfg["sharedGameSource"]),command,**options)
            else:
                child=subprocess.Popen(command,**options)
        try:
            record_launch(base, child.pid, index)
        except OSError as exc:
            print("Warning: cannot save session status:",exc)
    if wait:
        return getattr(child, "supervisor", child).wait()
    return child.pid
