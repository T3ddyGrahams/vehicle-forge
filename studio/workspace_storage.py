"""Activate a complete managed workspace with a single settings-file replacement."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import uuid
from typing import NamedTuple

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
                         "Logs","Compiler","VISE","RunnerSources","RunnerBuilds","reference-v1.json","error.log","build.log") or (
                item.name.startswith("restore-") and (item/"previous.deflate").is_file()):
            yield item, Path(item.name)
    # Migrate completed downloads only. Never copy or load a Python installation
    # or executable site directory from a removable workspace.
    downloads = current / "Studio" / "wheels"
    if downloads.is_dir():
        packages.check_folder(downloads)
        for archive in downloads.glob("*.whl"):
            if archive.is_file():
                yield archive, archive.relative_to(current)
    photos = current / "Studio" / "Environments"
    if photos.is_dir():
        from environment_library import PHOTOS
        packages.check_folder(photos)
        for probe in PHOTOS.values():
            path = photos / probe.filename
            packages.ordinary_path(path, missing=True)
            if path.is_file() and path.stat().st_nlink == 1 and probe.matches(path):
                yield path, path.relative_to(current)
    bases = [home]
    if (home/"Runners").is_dir():
        bases.extend(p/"VehicleForge" for p in (home/"Runners").iterdir()
                     if re.fullmatch("[0-9a-f]{24}", p.name) and (p/"VehicleForge").is_dir())
    for base in bases:
        if base != home and (base / "runner.json").is_file():
            key = base.parent.name
            session = base.parent if current == home else current / "RunnerSessions" / key
            target = Path("RunnerSessions") / key
            # Copy only private data. The old session index, host configuration,
            # path-bound approvals and hardlinked game views must never travel.
            binding = load(base / "runner.json")
            if binding.get("managedSourceSha256"):
                player = session / "VehicleForge" / "Player"
                if player.is_dir():
                    yield player, target / "VehicleForge" / "Player"
            for rel in ("cache", "logs", "data/7952987A/saves", "data/7952987A/settings.ini",
                        "data/7952987A/settings.ini.source.json", "lmb.toml", "lmb.toml.source.json"):
                item = session / "session" / rel
                if item.exists():
                    yield item, target / "session" / rel
            overlay = current / "GameEnvironments" / (key + "-overlay")
            archive = overlay / "packs.rpf"
            if archive.is_file():
                if archive.stat().st_nlink != 1 or any(p != archive for p in overlay.iterdir()):
                    raise ValueError("Check the private startup folder before moving the workspace.")
                yield archive, Path("GameEnvironments") / overlay.name / archive.name
        store = packages.installed(base)
        if not store.exists() and store==base/"Installed":
            continue
        packages.check_folder(store)
        for entry in store.iterdir():
            if entry.name == ".history":
                library.ordinary_path(entry)
                for saved in entry.iterdir():
                    _check_history(saved)
                continue
            if entry.name.startswith(".") or not (entry/"package.json").is_file():
                raise ValueError("Resolve pending backups or incomplete installed packages before migration.")
        key = packages.profile(base)[1]
        yield store, Path("Builds")/STORE/key
        # These two indexes are derived from the verified store. They are never
        # launch configuration, session permissions or private runner settings.
        for name in ("catalog.json", "addons.tsv"):
            index = packages.runtime_data(base)/name
            if index.is_file():
                yield index, Path("RunnerSessions")/key/"VehicleForge"/name


def _check_history(folder):
    from vehicle_runtime.package_status import revision
    library.ordinary_path(folder)
    if not re.fullmatch("[0-9a-f]{64}", folder.name):
        raise ValueError("Check incomplete update backups before migration.")
    row = library.check_build(folder)
    library.package_inventory(folder, row)
    if revision(row) != folder.name:
        raise ValueError("Previous package revision mismatch. Check backups before migration.")


STORE = ".vf-installed-"


def rebase_overlay(home, key, src, dest):
    """Reset only the staged copy of a known installed set to verified stock metadata."""
    from vehicle_runtime.startup import original, ENTRY, STORED
    from vehicle_runtime.runners import isolated_archive
    import zlib
    config = home / "Runners" / key / "VehicleForge" / "multi-host.json"
    if not config.is_file():
        return  # Unbound interrupted preparation is rechecked by game_environment.
    cfg = load(config)
    if cfg.get("archiveOverlay") != "startup-v1" or Path(cfg["privateArchive"]) != src:
        return
    stock = Path(cfg["sharedGameSource"]) / "packs.rpf"
    isolated_archive(src, stock)
    isolated_archive(dest, stock)
    _, packed = original({"archive": str(stock)})
    with dest.open("r+b") as output:
        output.seek(ENTRY)
        previous = output.read(STORED)
        if previous == packed:
            return
        try:
            checksum = hashlib.sha256(zlib.decompress(previous)).hexdigest()
        except zlib.error as exc:
            raise ValueError("Check the installed startup archive before migration.") from exc
        if checksum != cfg["lastBody"]:
            raise ValueError("The installed startup archive changed. Check Runner setup before moving.")
        output.seek(ENTRY)
        output.write(packed)
    if project_library.fingerprint(dest) != project_library.fingerprint(stock):
        raise ValueError("Startup archive differs outside the managed entry. Original files retained.")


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
    from workspace_cleanup import Migration
    return files, Migration(mappings, files)


def cleanup_idle(home):
    from vehicle_runtime import platform_support
    bindings = (home/"Runners").glob("*/VehicleForge/multi-host.json")
    if not platform_support.IS_WINDOWS:
        if (home/"multi-host.json").exists() or any(bindings):
            raise ValueError("Checking configured game processes before cleanup requires Windows.")
        return
    from vehicle_runtime.reference_host import idle
    processes={"vodka.exe","larp.exe","darner.exe","game_scarlett_master.exe"}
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


class ReviewLocation(NamedTuple):
    """A configured path for display, never proof of ownership or permission to delete."""
    kind: str
    profile: str
    path: Path | None


def review_locations(home, root):
    """Read declarations only. Do not inspect a selected runner, mods or game folder."""
    from game_resources import read

    def available(path):
        try:
            packages.ordinary_path(path)
        except FileNotFoundError:
            return False
        return True

    def metadata(path):
        if not available(path):
            return {}
        if not path.is_file() or path.stat().st_size > 1024**2:
            raise ValueError(f"Check the local runner configuration at {path}.")
        data = load(path)
        if not isinstance(data, dict):
            raise ValueError(f"Check the local runner configuration at {path}.")
        return data

    places = []

    def add(kind, label, value, *, parent=False):
        if not value:
            return
        if not isinstance(value, str) or not Path(value).is_absolute() or ".." in Path(value).parts:
            raise ValueError(f"Check the configured {kind} path for {label}.")
        path = Path(value)
        # A standalone executable beside the workspace does not identify its
        # whole parent volume as an installation. Explicit folders still win.
        if parent and path.parent not in root.parents:
            path = path.parent
        item = ReviewLocation(kind, label, path)
        if item not in places:
            places.append(item)

    if available(root / "GameData" / "profiles-v1.json"):
        for name, row in read(home)["profiles"].items():
            add("game", name, row.get("directory"))
            add("game", name, row.get("title"), parent=True)
            for key in ("catalog", "changeset", "vise"):
                add("resource", name, row.get(key))

    # The per-user binding stays under home even when the workspace has moved.
    # A moved session index is derived output, never a second binding.
    profiles = [home]
    directory = home / "Runners"
    if available(directory):
        profiles.extend(p / "VehicleForge" for p in sorted(directory.iterdir())
                        if re.fullmatch("[0-9a-f]{24}", p.name) and available(p) and p.is_dir())
    for base in profiles:
        cfg = metadata(base / "multi-host.json")
        record = metadata(base / "runner.json")
        if not cfg and not record:
            continue
        label = " ".join(str(record.get("label") or cfg.get("process") or
                             ("Default" if base == home else base.parent.name[:8])).split())
        add("runner", label, record.get("originalRunner") or record.get("executable"), parent=True)
        add("game", label, cfg.get("sharedGameSource"))
        archive = cfg.get("privateArchive")
        arguments = cfg.get("arguments")
        if (not cfg.get("sharedGameSource") and not archive and isinstance(arguments, list)
                and len(arguments) > 1 and isinstance(arguments[1], str) and Path(arguments[1]).is_absolute()):
            add("game", label, arguments[1], parent=True)
        add("session", label, cfg.get("root"))
        mods = cfg.get("mods") or record.get("mods")
        if cfg.get("nativeMod") is True and not archive:
            if mods:
                add("native", label, mods)
            else:
                places.append(ReviewLocation("native", label, None))
        else:
            add("mods", label, mods)
            add("private", label, archive)

    if root == home and available(home / "project-library.json"):
        add("projects", "", str(project_library.location(home)))
    if root != home or available(home / packages.SETTINGS):
        config = packages.config(home)
        if config:
            add("builds", "", config["directory"])
            for key, path in config["stores"].items():
                if not Path(path).is_relative_to(root):
                    add("store", key[:8], path)
    return places


def cleanup_candidates(home, prior, target, mappings=None, *, editing=False):
    from workspace_cleanup import review
    return review(home, prior, target, mappings, editing=editing)


def remove_verified_copies(home, prior, target, candidates):
    from workspace_cleanup import remove
    return remove(home, prior, target, candidates)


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
            if rel.parts[1].startswith(STORE) and file.parent.parent.name == ".history":
                _check_history(file.parent)
                continue
            row = library.check_build(file.parent)
            if rel.parts[1].startswith(STORE) and row["modelId"] != file.parent.name:
                raise ValueError("Package identity mismatch")
    profiles = stage/"GameData/profiles-v1.json"
    if profiles.is_file():
        from game_resources import cache_key
        data = load(profiles)
        for row in data["profiles"].values():
            before = profiles.parent/cache_key(row)
            for field in ("catalog", "changeset", "vise"):
                if field not in row:
                    continue
                row[field] = redirect(row.get(field, ""), mappings, protected)
            after = profiles.parent/cache_key(row)
            if before != after and before.exists():
                if after.exists():
                    if project_library.fingerprint(before) != project_library.fingerprint(after):
                        raise ValueError("Conflicting reference indexes")
                else:
                    if stage == target:
                        copy_verified(before, after)
                    else:
                        # Only rename our own verified staging copy. Keep the original index.
                        before.rename(after)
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
            if package.name == ".history":
                for saved in package.iterdir():
                    _check_history(saved)
                continue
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
        if action not in ("open","move","copy","create") or (action=="open") != (kind=="open"):
            raise ValueError("The destination changed. Use Open for existing data or select an empty folder.")
        if kind=="open":
            packages.check_folder(target,write=True)
            if target == home:
                return restore_home(home,state)
            return open_workspace(home,target,state,marker,confirm)
        migrate = action in ("move","copy")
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
        if migrate and any((home / "Runners").glob("*/VehicleForge/multi-host.json")):
            cleanup_idle(home)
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
                    if rel.parts[0] == "GameEnvironments":
                        rebase_overlay(home, rel.parts[1].removesuffix("-overlay"), source, dest)
            if migrate:
                remap(stage, target, files, mappings, protected=protected_game_paths(home))
                for store in (stage/"Builds"/(STORE+key)).iterdir():
                    folder = stage/"RunnerSessions"/store.name/"VehicleForge"
                    if (folder/"catalog.json").exists() or (folder/"addons.tsv").exists():
                        rows = list(library.installed_rows(store))
                        catalog, records = library.index_contents(rows)
                        atomic_json(folder/"catalog.json", catalog)
                        (folder/"addons.tsv").write_text(records, encoding="utf-8")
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
