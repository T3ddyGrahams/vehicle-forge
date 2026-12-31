"""Optional deployment for a private, isolated 1.0.2.1 development copy."""
import hashlib,os,shutil,subprocess,sys,tempfile,zlib
from contextlib import ExitStack
from contextvars import ContextVar
from .core import HOME,load,save
import workspace_paths
from pathlib import Path
from reference_data import stock_ids, environment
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
    raise ValueError(f"Close the running game first. {profile['process']} is already running. "
                     "Exit the game and press Play again.")

from . import runners
from .package_storage import storage_id

def same_volume(source, destination):
    return source.stat().st_dev == destination.stat().st_dev


def game_inputs(cfg):
    from .stock_player import LAYERED_SCOPE
    return environment(HOME, layered=True) if cfg.get("transport") == LAYERED_SCOPE else environment(HOME)


def stage(key=runners.REFERENCE):
    require_windows_runner()
    base=runners.require(key)
    path=base/"multi-host.json"
    cfg=load(path)
    if cfg.get("nativeMod") is True:
        from . import mod_service
        return mod_service.stage(base)
    previous_profile=path.read_bytes()
    root=Path(cfg["root"]).resolve(strict=True)
    target=(root/cfg["provider"]).resolve()
    archive=runners.isolated_archive(cfg["privateArchive"],game_inputs(cfg)["archive"])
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
        from . import restore_storage
        with archive.open("r+b") as f, ExitStack() as transaction:
            f.seek(ENTRY)
            previous=f.read(STORED)
            if len(previous)!=STORED or hashlib.sha256(zlib.decompress(previous)).hexdigest()!=cfg["lastBody"]:
                raise ValueError("Unknown private host state")
            workspace = workspace_paths.root(HOME)
            cross = target.exists() and not same_volume(target, workspace)
            backup, reused = restore_storage.reserve(workspace, target, previous, previous_profile, cross)
            rollback = backup/"provider"
            if not reused:
                if cross:
                    from .package_storage import scan, copy_verified
                    for src,rel,info in scan(target,Path("provider")):
                        if info is None:
                            (backup/rel).mkdir()
                        else:
                            copy_verified(src,backup/rel)
                (backup/"previous.deflate").write_bytes(previous)
                (backup/"profile.json").write_bytes(previous_profile)
            if cross or reused:
                # The existing snapshot remains immutable, even during rollback.
                import uuid
                rollback = target.parent/(".previous-" + uuid.uuid4().hex)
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
                if not reused or restore_storage.equivalent(rollback, backup/"provider"):
                    shutil.rmtree(rollback,ignore_errors=True)
    return backup

if __name__=="__main__":print(stage())


def verified_snapshot(provider, index, cfg):
    from .core import digest
    from .library import ordinary_path
    from startup_family import PLATE_POLICY
    from body_attachments import ATTACHMENT_POLICY
    if index.get("platePolicy") != PLATE_POLICY or index.get("attachmentPolicy") != ATTACHMENT_POLICY:
        return False
    files = index.get("stagedFiles")
    from .stock_player import LAYERED_SCOPE
    from .stock_vfs import CHANGESET
    from .layered_startup import PATCH
    layered = cfg.get("transport") == LAYERED_SCOPE
    if index.get("layeredVfs", False) is not layered:
        return False
    required = {"startup.deflate","resources.tsv","vehicles.lang", PATCH if layered else CHANGESET}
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
    archive = runners.isolated_archive(cfg["privateArchive"],game_inputs(cfg)["archive"])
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


def snapshot_current(key):
    """Validate the exact installed revisions and private provider before reuse."""
    from .library import discover
    from .package_status import revision
    base = runners.require(key)
    cfg = load(base/"multi-host.json")
    if cfg.get("nativeMod") is True:
        from . import mod_service
        return mod_service.current(base)
    idle(cfg)
    root = Path(cfg["root"]).resolve(strict=True)
    provider = (root/cfg["provider"]).resolve()
    if not provider.is_relative_to(root/"data") or provider.name!="vise_addons":
        raise ValueError("Unsafe startup resource provider path")
    rows = list(discover(base))
    check_installed_catalog(base, rows)
    from handling_info import session_current
    from vehicle_fit import session_mounts
    try:
        index = load(provider/"index.json")
        from .session_audio import verify as verify_audio
        verify_audio(base, rows, provider, index, cfg)
        current = (index.get("packageStore")==storage_id(base) and
                   index["body"] == cfg["lastBody"] and
                   index.get("importedMounts",[]) == sorted(session_mounts(rows)) and
                   index["models"] == sorted(row["modelId"] for row in rows) and
                   index.get("revisions") == {row["modelId"]:revision(row) for row in rows} and
                   session_current(provider,[r["modelId"] for r in rows if r.get("privateHandlingInfo")]) and
                   verified_snapshot(provider,index,cfg))
    except (OSError,ValueError,TypeError,KeyError,zlib.error):
        current = False
    return current


def prepare_startup(key, *, verify=False):
    # Only existing managed players can need an offline repair before
    # snapshot_current performs its normal authoritative profile checks.
    if key != runners.REFERENCE and key in runners.profiles():
        base = runners.directory(key)
        record = base / "runner.json"
        if record.is_file() and (base / "multi-host.json").is_file():
            from . import stock_player, player
            player.regular(record)
            binding = load(record)
            if binding.get("originalVfs") and binding.get("managedSourceSha256"):
                with locked():
                    stock_player.repair_managed(base, load(record), print)
    if not snapshot_current(key):
        print("Startup changes pending. Preparing verified snapshot.",flush=True)
        stage(key)
        if verify and not snapshot_current(key):
            raise ValueError("Startup verification failed. Close the game and retry startup preparation.")


def launch_prepared(key=runners.REFERENCE, *, wait=False, options=None):
    """Reuse a current startup snapshot and stage pending package changes safely."""
    require_windows_runner()
    prepare_startup(key)
    if options is not None:
        return launch(key, wait=wait, options=options)
    return launch(key, wait=True) if wait else launch(key)


def session_log_path(base, root):
    workspace = workspace_paths.root(HOME)
    parent = root/"logs" if workspace == HOME else workspace/"Logs"/base.parent.name
    return parent/"studio-session.log"


def check_legacy_meshlets(base, rows):
    """A valid file digest may still describe a pre-fix GPU stream in an old snapshot."""
    from .package_storage import installed
    from native_preflight import check_package
    for row in rows:
        if row.get("meshletJointRevision") is None:
            model = row["modelId"]
            check_package(installed(base) / model, model)


def launch(key=runners.REFERENCE, *, wait=False, options=None):
    """Launch a locally configured reference host with the current snapshot."""
    require_windows_runner()
    base=runners.require(key)
    cfg=load(base/"multi-host.json")
    if cfg.get("nativeMod") is True:
        from . import mod_service
        return mod_service.launch(base, wait=wait, options=options)
    from .stock_player import SCOPE, LAYERED_SCOPE, LEGACY_LAYERED_SCOPE, LAYERED_NOTICE
    transport = cfg.get("transport")
    if transport == LEGACY_LAYERED_SCOPE:
        raise ValueError(LAYERED_NOTICE)
    root=Path(cfg["root"]).resolve(strict=True)
    provider=root/cfg["provider"]
    with locked():
        idle(cfg)
        index=load(provider/"index.json")
        from startup_family import PLATE_POLICY
        from body_attachments import ATTACHMENT_POLICY
        if index.get("attachmentPolicy") != ATTACHMENT_POLICY:
            raise ValueError("Body attachments changed. Rebuild startup before launch.")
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
        from vehicle_fit import session_mounts
        if index.get("importedMounts",[])!=sorted(session_mounts(rows)):
            raise ValueError("Wheel dimensions changed. Rebuild startup before launch.")
        check_legacy_meshlets(base, rows)
        from .session_audio import verify as verify_audio
        engine_digest = verify_audio(base, rows, provider, index, cfg)
        expected={r["modelId"]:r.get("handlingOverrides",{}) for r in rows if r.get("privateHandlingInfo")}
        drives={r["modelId"]:r.get("handlingProfile",r.get("donor")) for r in rows if r.get("privateHandlingInfo")}
        if ("handlingProfiles" in index or any("handlingProfile" in r for r in rows)) and index.get("handlingProfiles")!=drives:
            raise ValueError("Selected handling profiles changed. Rebuild startup before launch.")
        from handling_info import session_current
        if not session_current(provider,expected):
            raise ValueError("Private handling owner changed. Rebuild startup before launch.")
        if (expected and index.get("handlingRevision")!=2) or index.get("handling",{})!=expected or (expected and
                index.get("handlingDigest")!=hashlib.sha256((provider/"sdk_addons/vehiclehandling.zmt").read_bytes()).hexdigest()):
            raise ValueError("Handling catalog changed or missing. Rebuild startup before launch.")
        direct = transport in (SCOPE, LAYERED_SCOPE)
        env=os.environ.copy()
        if direct:
            # Serialized with other Studio launches and profile-specific Play shortcuts.
            from . import runner_adapters as adapters
            for other in adapters.ADAPTERS.values():
                if other.executable != cfg["process"].casefold():
                    idle({"process": other.executable})
            from .stock_vfs import prepare_launch
            info = runners.inspect(key)
            if (not info.get("original_vfs")
                    or bool(info.get("layered_vfs")) != (transport == LAYERED_SCOPE)
                    or not verified_snapshot(provider, index, cfg)):
                raise ValueError("Original runner snapshot changed. Prepare it again before Play.")
            from .stock_player import launch_environment
            env = launch_environment(env)
            runtime = adapters.component_root(runners.executable(key).parent, info.get("profile_id"))
            prepare_launch(runtime, provider, index)
        env.update(cfg["environment"])
        if key!=runners.REFERENCE:
            from .runner_storage import identity, reuse, startup_options
            startup_options(identity(runners.executable(key)), env)
            live = []
            provider = reuse(runners.executable(key), Path(game_inputs(cfg)["archive"]).resolve().parent,
                             env, idle, provider, external=options is not None, play_options=live)
            if live:
                options = tuple(live)
            if direct and adapters.is_darner(info.get("profile_id")):
                from . import darner
                if options is not None:
                    raise ValueError("Use the saved Darner settings to launch this player.")
                original = Path(info["original_path"])
                darner.environment(original, Path(cfg["arguments"][1]), env)
                darner.seed_profile(original, env)
        env.pop("VEHICLE_FORGE_STARTUP_ARCHIVE",None)
        if cfg.get("archiveOverlay")=="startup-v1":
            env["VEHICLE_FORGE_STARTUP_ARCHIVE"]=cfg["privateArchive"]
        from .package_storage import runtime_data
        runtime_home=runtime_data(base)
        if key!=runners.REFERENCE or runtime_home!=base:
            env["LOCALAPPDATA"]=str(runtime_home.parent)
        if key!=runners.REFERENCE:
            env.pop("LARP_MODS_DIR",None)
        # ABI 0 has no startup callback. Only provide the verified manifest
        # to session-aware menu features, never to the legacy loader.
        env.pop("VISE_FORGE_SESSION_RESOURCES", None)
        env.pop("VISE_FORGE_ENGINE_SHA256", None)
        if rows and direct and transport == LAYERED_SCOPE:
            env["VISE_FORGE_SESSION_RESOURCES"] = str(provider/"resources.tsv")
            if engine_digest is not None:
                env["VISE_FORGE_ENGINE_SHA256"] = engine_digest
        if rows and not direct:
            env["VISE_PRIVATE_STARTUP_ADDONS"]="1"
            env["VISE_VEHICLE_LABELS"]=str(provider/"vehicles.lang")
            env["VISE_STARTUP_RESOURCES"]=str(provider/"resources.tsv")
        else:
            for field in ("VISE_STARTUP_RESOURCES","VISE_PRIVATE_STARTUP_ADDONS","VISE_PRIVATE_EARLY_FRAGMENTS"):
                env.pop(field,None)
        logs=root/"logs"
        check=logs/"studio-session.check"
        check.write_text("\n".join(stock_ids(HOME)+[r["modelHash"] for r in rows])+"\n",encoding="ascii")
        if direct:
            from .stock_player import runtime_paths
            runtime_paths(runners.executable(key), env)
        else:
            env["VEHICLE_SDK_WORLD_CONTROL"]=str(check)
            env["VEHICLE_SDK_LOAD_GATE"]=str(logs/"studio-session.disabled")
            env["VISE_PRIVATE_EARLY_INFO"]="1"
        log = session_log_path(base, root)
        log.parent.mkdir(parents=True,exist_ok=True)
        with log.open("wb") as stream:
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
