"""Activate a complete managed workspace with a single settings-file replacement."""
import json
from pathlib import Path
import re
import shutil
import tempfile
import uuid

import project_library
from vehicle_runtime.package_storage import scan, copy_verified
import workspace_paths as paths
from project import load
from vehicle_runtime import library, package_storage as packages


def atomic_json(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
    try:
        tmp.write_text(json.dumps(obj, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def redirect(value, mappings, protected=()):
    if isinstance(value, str) and Path(value).is_absolute():
        path = Path(value)
        if any(path.resolve().is_relative_to(root) for root in protected):
            return value
        for old, new in mappings:
            if path.is_relative_to(old) and ".." not in path.parts:
                return str(new/path.relative_to(old))
    return value


def inventory(home):
    """Enumerate managed roots only. Never traverse the whole AppData or runner tree."""
    current = paths.root(home)
    projects = project_library.location(home)
    builds = packages.builds(home)
    if projects.exists():
        library.ordinary_path(projects)
        if not projects.is_dir() or projects == Path(projects.anchor):
            raise ValueError("Reconnect the project library before copying.")
        yield projects, Path("Projects")
    elif projects!=home/"Projects":
        raise ValueError("Reconnect the project library before copying.")
    for item in builds.iterdir() if builds.is_dir() else ():
        if item.name.startswith((".vf-installed-", ".vf-copy-")):
            continue
        if builds == current/"Builds" or (item/"native/package.json").is_file() or (item/"job.json").is_file():
            yield item, Path("Builds")/item.name
    for item in current.iterdir():
        if item.name in ("References","GameData","Compression","Jobs","Thumbnails","Recovery",
                         "Logs","reference-v1.json","error.log","build.log") or (
                item.name.startswith("restore-") and (item/"previous.deflate").is_file()):
            yield item, Path(item.name)
    bases = [home]
    if (home/"Runners").is_dir():
        bases.extend(p/"VehicleForge" for p in (home/"Runners").iterdir()
                     if re.fullmatch("[0-9a-f]{24}", p.name) and (p/"VehicleForge").is_dir())
    for base in bases:
        store = packages.installed(base)
        if not store.exists() and store==base/"Installed":
            continue
        packages.check_folder(store)
        for entry in store.iterdir():
            if entry.name.startswith(".") or not (entry/"package.json").is_file():
                raise ValueError("Resolve pending backups or incomplete installed packages before migration.")
        yield store, Path("Builds")/STORE/packages.profile(base)[1]


STORE = ".vf-installed-"


def snapshot(home, target, key):
    files = {}
    mappings = []
    protected=protected_game_paths(home)
    for source, rel in inventory(home):
        if rel.parts[:2] == ("Builds", STORE):
            rel = Path("Builds")/(STORE+key)/rel.name
        if source.is_relative_to(target) or target.is_relative_to(source):
            raise ValueError("Workspace and source folders must not overlap.")
        if any(source.resolve().is_relative_to(root) for root in protected):
            raise ValueError("Original game files overlap a managed workspace folder. Use a new workspace without copying and retain the original game folder.")
        mappings.append((source, target/rel))
        for path, dest, info in scan(source, rel):
            if any(path.resolve().is_relative_to(root) for root in protected):
                continue
            if dest in files:
                raise ValueError("Conflicting workspace entry: " + str(dest))
            files[dest] = (path, info)
    return files, mappings


def cleanup_idle(home):
    from vehicle_runtime import platform_support
    bindings = (home/"Runners").glob("*/VehicleForge/multi-host.json")
    if not platform_support.IS_WINDOWS:
        if (home/"multi-host.json").exists() or any(bindings):
            raise ValueError("Checking configured game processes before cleanup requires Windows.")
        return
    from vehicle_runtime.reference_host import idle
    processes={"vodka.exe","larp.exe","game_scarlett_master.exe"}
    for path in bindings:
        processes.add(load(path)["process"])
    for process in processes:
        idle({"process":process})


def protected_game_paths(home):
    from game_resources import read
    protected=set()
    for row in read(home)["profiles"].values():
        if row.get("directory"):
            protected.add(Path(row["directory"]).resolve())
        if row.get("title"):
            parent=Path(row["title"]).resolve().parent
            if (parent/"packs.rpf").is_file():
                protected.add(parent)
    for path in (home/"Runners").glob("*/VehicleForge/multi-host.json"):
        cfg=load(path)
        if cfg.get("sharedGameSource"):
            protected.add(Path(cfg["sharedGameSource"]).resolve())
        arguments=cfg.get("arguments",[])
        if len(arguments)>1 and Path(arguments[1]).is_absolute():
            protected.add(Path(arguments[1]).resolve().parent)
    return protected


def cleanup_candidates(home, prior, target, mappings, *, editing=False):
    """Offer only byte-identical copies from the completed migration, not whole folders."""
    if paths.root(home)!=target or prior==target:
        return []
    cleanup_idle(home)
    protected=protected_game_paths(home)
    candidates=[]
    for source,destination in mappings:
        if not source.is_relative_to(prior) or not destination.is_relative_to(target):
            continue
        if editing and source.relative_to(prior).parts[0] in ("Projects","Recovery","Thumbnails"):
            continue
        for src,rel,info in scan(source,Path(".")):
            dst=destination/rel
            if (info is None or not dst.is_file() or src.stat().st_nlink!=1 or
                    any(src.resolve().is_relative_to(root) for root in protected)):
                continue
            library.ordinary_path(dst)
            if dst.stat().st_size!=info[0] or dst.stat().st_nlink!=1 or dst.samefile(src):
                continue
            checksum=project_library.fingerprint(src)
            if project_library.fingerprint(dst)==checksum:
                candidates.append((src,dst,info[0],checksum))
    return candidates


def remove_verified_copies(home, prior, target, candidates):
    """Reconfirm the active workspace and every copy immediately before unlinking."""
    removed=0
    reclaimed=0
    skipped=[]
    with library.locked():
        if paths.root(home)!=target or prior==target:
            raise ValueError("The active workspace changed. No files were removed.")
        cleanup_idle(home)
        protected=protected_game_paths(home)
        for src,dst,size,checksum in candidates:
            try:
                if (not src.is_relative_to(prior) or not dst.is_relative_to(target) or
                        any(src.resolve().is_relative_to(root) for root in protected)):
                    raise ValueError("File is outside the verified migration")
                library.ordinary_path(src)
                library.ordinary_path(dst)
                if (src.stat().st_nlink!=1 or dst.stat().st_nlink!=1 or dst.samefile(src) or
                        src.stat().st_size!=size or dst.stat().st_size!=size or
                        project_library.fingerprint(src)!=checksum or
                        project_library.fingerprint(dst)!=checksum):
                    raise ValueError("A copy has changed")
                src.unlink()
                removed+=1
                reclaimed+=size
            except (OSError,ValueError):
                skipped.append(src)
    return removed,reclaimed,skipped


def remap(stage, target, files, mappings, *, write=None, protected=()):
    """Rebase managed paths only. Never change external game or source files."""
    write = write or atomic_json
    def thumb(path):
        return stage/"Thumbnails"/project_library.thumbnail_name(path)

    for rel, (original, info) in files.items():
        if not info:
            continue
        file = stage/rel
        is_project = rel.parts[0] in ("Projects", "Recovery") and (
            file.suffix.lower() == ".vehicle" or file.name == "vehicle.json")
        is_index = rel == Path("reference-v1.json") or (
            rel.parent == Path("GameData") and re.fullmatch("reference-[0-9a-f]{64}.json", file.name))
        if is_project or is_index:
            data = load(file)
            if isinstance(data, dict) and "source" in data:
                value = redirect(data["source"], mappings, protected)
                if value != data["source"]:
                    data["source"] = value
                    write(file, data)
            if is_project and thumb(original).is_file() and not thumb(target/rel).exists():
                copy_verified(thumb(original), thumb(target/rel))
        if file.name == "package.json" and rel.parts[0] == "Builds" and (
                file.parent.name == "native" or rel.parts[1].startswith(STORE)):
            row = library.check_build(file.parent)
            if rel.parts[1].startswith(STORE) and row["modelId"] != file.parent.name:
                raise ValueError("Package identity mismatch")
    profiles = stage/"GameData/profiles-v1.json"
    if profiles.is_file():
        from game_resources import cache_key
        data = load(profiles)
        for row in data["profiles"].values():
            before = profiles.parent/cache_key(row)
            for field in ("catalog", "changeset"):
                row[field] = redirect(row.get(field, ""), mappings, protected)
            after = profiles.parent/cache_key(row)
            if before != after and before.exists():
                if after.exists():
                    if project_library.fingerprint(before) != project_library.fingerprint(after):
                        raise ValueError("Conflicting reference indexes")
                else:
                    copy_verified(before, after)
        write(profiles, data)


def destination(home, target, state):
    """Classify without creating folders or probing unavailable source volumes."""
    from game_resources import check_output
    if not target.is_absolute() or str(target).startswith("\\\\") or ".." in target.parts or target == Path(target.anchor):
        raise ValueError("Choose a dedicated local folder, including its drive letter.")
    known = {Path(p): k for k,p in state["locations"].items()}
    known[home] = ""
    if target in known:
        if known[target]:
            paths.verify(target, known[target])
        return "open", known[target]
    if any(target.is_relative_to(p) or p.is_relative_to(target) for p in known):
        raise ValueError("Choose a folder outside existing workspaces.")
    parent = next((p for p in (target, *target.parents) if p.exists()), None)
    if not parent or not parent.is_dir():
        raise ValueError("Drive or folder unavailable. Reconnect it or choose another location.")
    library.ordinary_path(parent)
    check_output(target)
    if parent != target or not any(target.iterdir()):
        return "empty", None
    if any(target.glob(".vf-copy-*")):
        raise ValueError("Incomplete migration. Keep this folder for recovery and retry in an empty folder.")
    projects, builds = target/"Projects", target/"Builds"
    if projects.is_dir() and builds.is_dir():
        library.ordinary_path(projects)
        library.ordinary_path(builds)
        markers = list(builds.glob(STORE+"*"))
        if len(markers)==1 and re.fullmatch("[0-9a-f]{32}", markers[0].name[len(STORE):]):
            return "open", markers[0].name[len(STORE):]
        if not markers and ((target/"Installed").is_dir() or (target/"GameData/profiles-v1.json").is_file()
                            or (target/"reference-v1.json").is_file() or any(projects.glob("*.vehicle"))
                            or any(projects.glob("*/*.vehicle")) or any(projects.glob("*/vehicle.json"))
                            or any(builds.glob("*/native/package.json"))):
            return "open", None
    raise ValueError("Select the workspace root containing Projects and Builds, or choose an empty folder.")


def metadata_paths(old, target, known, *, recovering=False):
    mappings = [] if recovering else [(old/name, target/name) for name in
                ("Projects","Builds","Recovery","References","GameData","Thumbnails","Jobs","Compression")]
    files = {}
    for name in ("Projects","Recovery","GameData","Thumbnails","References","reference-v1.json"):
        if not (target/name).exists():
            continue
        for path, rel, info in scan(target/name, Path(name)):
            project_file = name in ("Projects","Recovery") and (
                path.suffix.lower()==".vehicle" or path.name=="vehicle.json")
            index = name=="reference-v1.json" or (
                rel.parent==Path("GameData") and re.fullmatch("reference-[0-9a-f]{64}.json", path.name))
            if not info or not (project_file or index):
                continue
            files[rel] = (old/rel, info)
            if known:
                continue
            try:
                data = load(path)
            except (ValueError, TypeError):
                if not recovering:
                    raise
                files.pop(rel)
                continue
            if not isinstance(data, dict):
                raise ValueError(f"Invalid workspace metadata. Check {rel}.")
            src = Path(data.get("source",""))
            if not src.is_absolute() or ".." in src.parts:
                continue
            # A new installation might not know the previous absolute location.
            for parent in src.parents:
                if recovering and (parent.parent==target or (old!=target and parent.parent!=old) or (old==target and src.exists())):
                    continue
                if parent.name != ("Projects" if project_file else "References"):
                    continue
                local = target/src.relative_to(parent.parent)
                if (project_file and local.is_file()) or (index and local.is_dir()):
                    pair = (parent,target/parent.name)
                    if pair not in mappings:
                        mappings.insert(0,pair)
                    files[rel] = (parent.parent/rel, info)
                    break
    return files, mappings


def restore_home(home, state, *, reset=False):
    """Repair only returned managed content. Keep AppData as the default root."""
    markers = [p for p in (home/"Builds").glob(STORE+"*")
               if re.fullmatch("[0-9a-f]{32}", p.name[len(STORE):])]
    key = state.get("active")
    for folder in (home/"Projects",home/"Builds",home/"Installed"):
        library.ordinary_path(folder,missing=True)
        folder.mkdir(exist_ok=True)
    match = next((p for p in markers if p.name==STORE+key), None)
    if not match and len(markers)==1:
        match = markers[0]
    if match:
        library.ordinary_path(match)
        state["returned"] = match.name[len(STORE):]
    old = Path(state["locations"].get(match.name[len(STORE):] if match else key, home))
    result = {"schema":1,"active":"","locations":{}} if reset else state
    result["active"] = ""
    if match:
        result["returned"] = state["returned"]
        result["returnedStores"] = [folder.name for folder in match.iterdir()
                                    if re.fullmatch("reference|[0-9a-f]{24}",folder.name) and folder.is_dir()]
        for field in ("locations","legacy","stores"):
            result.get(field,{}).pop(state["returned"],None)
    if not match:
        result.pop("returned",None)
        result.pop("returnedStores",None)
    if not match and (old==home or (old/"Projects").is_dir()):
        atomic_json(home/paths.SETTINGS,result)
        return []
    files, mappings = metadata_paths(old, home, False, recovering=True)
    if old!=home:
        mappings.extend((old/name,home/name) for name in ("GameData","Recovery","Projects")
                        if (home/name).is_dir() and match)
    return commit_metadata(home, files, mappings, lambda: atomic_json(home/paths.SETTINGS,result))


def open_workspace(home, target, state, marker, confirm):
    """Adopt a relocated workspace. Only changed path metadata needs a backup."""
    key = marker or uuid.uuid4().hex
    old = Path(state["locations"].get(key, home))
    store = target/"Builds"/(STORE+key)
    if marker:
        paths.verify(target, key)
        for profile in state.get("stores", {}).get(key, []):
            if profile in state.get("legacy", {}).get(key, []):
                base = target if profile=="reference" else target/"Runners"/profile/"VehicleForge"
                packages.check_folder(base/"Installed")
            else:
                packages.check_folder(store/profile)
    if old == target:
        state["active"] = key
        atomic_json(home/paths.SETTINGS, state)
        return []
    if marker and key in state["locations"] and (old/"Builds"/(STORE+key)).exists():
        raise ValueError("This workspace identity is still in use at " + str(old) +
                         ". Open the original or use Move current workspace with an empty folder.")
    if confirm and not confirm(0, shutil.disk_usage(target).free):
        return None

    # A default workspace has no generation marker. Preserve its Installed tree in place.
    legacy = {}
    if key not in state["locations"] or key in state.get("legacy", {}):
        if (target/"Installed").is_dir():
            legacy["reference"] = target/"Installed"
        for path in (target/"Runners").glob("*/VehicleForge/Installed"):
            if re.fullmatch("[0-9a-f]{24}", path.parents[1].name):
                legacy[path.parents[1].name] = path
    stores = dict(legacy)
    if marker:
        for folder in store.iterdir():
            if folder.name in stores or not re.fullmatch("reference|[0-9a-f]{24}", folder.name):
                raise ValueError("Unexpected installation folder. Check " + str(folder))
            stores[folder.name] = folder
    for folder in stores.values():
        packages.check_folder(folder)
        for package in folder.iterdir():
            library.ordinary_path(package)
            if library.check_build(package)["modelId"] != package.name:
                raise ValueError("Check installed package " + package.name)

    files, mappings = metadata_paths(old, target, key in state["locations"])
    def publish():
        if not marker:
            store.mkdir()
        try:
            paths.verify(target,key)
            state.setdefault("stores", {})[key] = list(stores)
            if legacy:
                state.setdefault("legacy", {})[key] = list(legacy)
            state["locations"][key] = str(target)
            state["active"] = key
            atomic_json(home/paths.SETTINGS,state)
        except BaseException:
            if not marker:
                store.rmdir()
            raise
    return commit_metadata(target, files, mappings, publish)


def commit_metadata(target, files, mappings, publish):
    backups = []
    def write(path, data):
        if load(path)==data:
            return
        backup = path.with_name(path.name+".before-move-"+uuid.uuid4().hex)
        copy_verified(path, backup)
        backups.append((path,backup))
        atomic_json(path,data)

    try:
        remap(target,target,files,mappings,write=write)
        publish()
    except BaseException:
        for path,backup in reversed(backups):
            backup.replace(path)
        raise
    return mappings


def message(exc):
    if isinstance(exc, OSError):
        path = exc.filename or "the selected folder"
        if isinstance(exc, FileNotFoundError):
            return f"Missing file or drive at {path}. Reconnect the drive or restore the missing files, then retry."
        if isinstance(exc, PermissionError):
            return f"Cannot access {path}. Close applications using it and check write permissions."
        return f"Could not access {path}. Check the drive, free space and permissions, then retry."
    if isinstance(exc, (KeyError, TypeError, json.JSONDecodeError)):
        return "Incomplete workspace metadata. Check the original workspace or restore the missing files."
    return str(exc)


def activate(home, target, *, migrate=False, confirm=None, action=None):
    """The previous selection remains authoritative until the final atomic write."""
    with library.locked():
        state = paths.state(home)
        kind, marker = destination(home,target,state)
        action = action or ("move" if migrate else "open" if kind=="open" else "create")
        if action not in ("open","move","create") or (action=="open") != (kind=="open"):
            raise ValueError("The destination changed. Use Open for existing data or select an empty folder.")
        if kind=="open":
            packages.check_folder(target,write=True)
            if target == home:
                return restore_home(home,state)
            return open_workspace(home,target,state,marker,confirm)
        migrate = action=="move"
        path = packages.location(home)
        if target.is_relative_to(path) or path.is_relative_to(target):
            raise ValueError("Choose a folder outside the current package directory.")
        if not state["active"]:
            path = project_library.location(home)
            if target.is_relative_to(path) or path.is_relative_to(target):
                raise ValueError("Choose a folder outside the project library.")
        target.mkdir(parents=True,exist_ok=True)
        packages.check_folder(target,write=True)
        if any(target.iterdir()):
            raise ValueError("Destination is no longer empty. Choose another folder.")
        key = uuid.uuid4().hex
        files, mappings = snapshot(home,target,key) if migrate else ({},[])
        required = sum(info[0] for _,info in files.values() if info)
        free = shutil.disk_usage(target).free
        if free <= required:
            raise ValueError(f"Insufficient storage. Required {required:,} bytes, available {free:,} bytes.")
        if confirm and not confirm(required, free):
            return None
        with tempfile.TemporaryDirectory(dir=target, prefix=".vf-copy-") as work:
            stage = Path(work)
            for name in ("Projects","Builds","Jobs","Recovery","Thumbnails","Logs"):
                (stage/name).mkdir()
            (stage/"Builds"/(STORE+key)).mkdir()
            for rel, (source, info) in files.items():
                dest = stage/rel
                if info is None:
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    copy_verified(source, dest)
            if migrate:
                remap(stage, target, files, mappings, protected=protected_game_paths(home))
                if snapshot(home,target,key)[0] != files:
                    raise ValueError("Workspace changed during migration. Close other jobs and retry.")
            published = []
            try:
                for child in list(stage.iterdir()):
                    dest = target/child.name
                    if dest.exists():
                        raise ValueError("Conflicting destination: " + str(dest))
                    child.rename(dest)
                    published.append(dest)
                paths.verify(target, key)
                state.setdefault("stores", {})[key] = [
                    p.name for p in (target/"Builds"/(STORE+key)).iterdir()
                ]
                state["locations"][key] = str(target)
                state["active"] = key
                atomic_json(home/paths.SETTINGS, state)
            except BaseException:
                for item in reversed(published):
                    item.rename(stage/item.name)
                raise
        return mappings
