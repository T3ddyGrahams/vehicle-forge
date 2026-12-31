"""Preview and revalidate redundant workspace copies. Never traverse arbitrary AppData."""
import json
import os
from pathlib import Path
import re
import stat

import project_library
import workspace_paths as paths
from vehicle_runtime import library

# No executable site, launcher data, session saves or game views belong here.
TREES = ("Projects", "Builds", "Compiler", "References", "GameData", "Thumbnails",
         "Jobs", "Logs", "Recovery", "Compression", "VISE", "RunnerSources", "Studio/wheels")
SINGLE = ("reference-v1.json", "error.log", "build.log")
PROTECTED = ("GameEnvironments", "RunnerBuilds", "ResetBackups")
META_INDEX = re.compile(r"reference-[0-9a-f]{64}\.json")
STORE = ".vf-installed-"


class Migration(list):
    """The actual copied file set, including source identity before publication."""
    def __init__(self, mappings, files):
        super().__init__(mappings)
        self.sources = {src: info for src, info in files.values()}


class Plan(list):
    def __init__(self, prior, target, key, mappings, editing):
        super().__init__()
        self.prior, self.target, self.key = prior, target, key
        self.mappings, self.editing = mappings, editing
        self.directories = {}
        self.retained = {}
        self.identities = {}
        self.removed_dirs = 0

    @property
    def size(self):
        return sum(row[2] for row in self)

    def details(self):
        return "\n".join([f"Previous workspace: {self.prior}", f"Current workspace: {self.target}",
                          "", "Verified copies:", *(str(row[0]) for row in self),
                          "", "Empty folders after removal:", *map(str, self.directories),
                          "", "Keep:", *(f"{p} — {why}" for p, why in self.retained.items())])


def previous(home):
    state = paths.state(home)
    current = paths.location(home)
    return [p for p in (home, *map(Path, state["locations"].values())) if p != current]


def _signature(path):
    library.ordinary_path(path)
    info = path.stat()
    if stat.S_ISDIR(info.st_mode):
        return (info.st_dev, info.st_ino)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Shared link or non-regular file")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _protected(home, prior, target):
    from workspace_storage import protected_game_paths
    roots = protected_game_paths(home)
    # Even a previous selection can contain an original GameData folder or reference it.
    for root in {home, prior, target, *previous(home)}:
        if not root.is_dir():
            continue
        profiles = root / "GameData/profiles-v1.json"
        if profiles.exists():
            library.ordinary_path(profiles)
            profiles_data = _json(profiles)["profiles"]
            if not isinstance(profiles_data, dict):
                raise ValueError("Invalid resource profiles. Keep this workspace.")
            for record in profiles_data.values():
                if not isinstance(record, dict):
                    raise ValueError("Invalid resource profile. Keep this workspace.")
                for field in ("directory", "title", "changeset", "catalog", "vise"):
                    value = record.get(field)
                    if value and Path(value).is_absolute():
                        if root == prior and field in ("catalog", "changeset", "vise"):
                            continue  # Moved paths are checked against the new profile below.
                        p = Path(value).resolve()
                        roots.add(p.parent if field == "title" else p)
        if root == prior:
            continue
        # A project in any live library may still point back at the old workspace.
        for folder in (root/"Projects", root/"Recovery"):
            if not folder.exists():
                continue
            library.ordinary_path(folder)
            from vehicle_runtime.package_storage import scan
            for path, _, info in scan(folder, Path(".")):
                if info and (path.suffix.lower() == ".vehicle" or path.name == "vehicle.json"):
                    source = _json(path).get("source")
                    if source and Path(source).is_absolute():
                        roots.add(Path(source).resolve())
    for file in (home/"Runners").glob("*/VehicleForge/runner.json"):
        library.ordinary_path(file)
        row = _json(file)
        for key in ("originalRunner", "executable"):
            if row.get(key):
                roots.add(Path(row[key]).resolve().parent)
    return roots


def _json(path):
    library.ordinary_path(path)
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("Invalid metadata. Keep the original workspace.")
    return obj


def _metadata(src, rel, mappings):
    """Reproduce only Studio's documented path rewrites; never ignore other JSON edits."""
    from workspace_storage import redirect
    if rel == Path("GameData/profiles-v1.json"):
        data = _json(src)
        for row in data["profiles"].values():
            for field in ("catalog", "changeset", "vise"):
                if field in row:
                    row[field] = redirect(row[field], mappings)
        return data
    if ((rel.parts[0] in ("Projects", "Recovery") and
         (src.suffix.lower() == ".vehicle" or src.name == "vehicle.json")) or
            rel == Path("reference-v1.json") or
            (rel.parent == Path("GameData") and META_INDEX.fullmatch(rel.name))):
        data = _json(src)
        if "source" in data:
            data["source"] = redirect(data["source"], mappings)
            return data


def _known(relative, current):
    name, cat = relative.name, relative.parts[0]
    suffix = relative.suffix.lower()
    if any(p.casefold() in {"saves", "savegames", "pipeline-cache", "shader-cache", "shader-replace",
                             ".history", "backups", ".git"} or p.startswith((".vf-copy-", ".prepare-"))
           for p in relative.parts) or ".before-move-" in name:
        return False
    if cat == "Compiler":
        from tools import encoder_release as pin
        if relative.parent == Path("Compiler")/pin.SOURCE_ID and name in (pin.NAME+".exe", pin.NAME+".json"):
            return True  # Also require the shipped digest and exact receipt in visit().
    if name in ("packs.rpf", "game_scarlett_master.exe") or suffix in (".exe", ".dll", ".asi", ".rpf", ".sav"):
        return False
    if str(relative) in SINGLE:
        return True
    if cat == "RunnerSessions":
        return (len(relative.parts) == 4 and relative.parts[2] == "VehicleForge"
                and re.fullmatch("reference|[a-f0-9]{24}", relative.parts[1])
                and name in ("catalog.json", "addons.tsv"))
    if cat == "Studio":
        return relative.parent == Path("Studio/wheels") and suffix == ".whl"
    if cat == "Projects":
        if (len(relative.parts) == 3 and re.fullmatch("gta5-[a-f0-9]{32}", relative.parts[1])
                and name == "vehicle.glb"):
            return True  # Checked against the import project in visit().
        return suffix == ".vehicle" or name == "vehicle.json" or (current and suffix in (
            ".gltf", ".glb", ".dds", ".bin", ".png", ".jpg", ".jpeg", ".yft", ".ytd", ".ydr"))
    if cat == "Recovery":
        return suffix == ".vehicle" or name == "vehicle.json"
    if cat == "Thumbnails":
        return bool(re.fullmatch(r"[a-f0-9]{64}\.png", name))
    if cat == "Compression":
        return bool(re.fullmatch(r"[a-f0-9]{64}\.deflate", name))
    if cat == "GameData":
        return (name in ("profiles-v1.json", "offline.json") or META_INDEX.fullmatch(name)
                or (relative.parent == Path("GameData/VerifiedInputs") and
                    re.fullmatch(r"[a-f0-9]{64}\.(?:handling|psin|meta|bin)(?:\.source\.json)?", name))
                or ("OccupantPoses" in relative.parts and suffix == ".json"))
    if cat == "References":
        return name in ("changeset.meta", "catalog.pso", "vehicle-info.bin") or name.endswith("-info.bin") or suffix == ".zft"
    if cat in ("VISE", "Compiler", "RunnerSources"):
        return suffix in (".zip", ".whl", ".crate", ".deflate", ".tar", ".gz", ".nupkg") or (
            cat == "Compiler" and current and suffix in (".bin", ".obj", ".rlib", ".rmeta", ".pdb"))
    if cat in ("Logs", "Jobs"):
        return suffix == ".log" or name in ("job.json", "result.json", "events.jsonl")
    if cat == "Builds":
        return name in ("package.json", "startup.body", "job.json", "build.log") or suffix in (
            ".zft", ".zmt", ".vadd")
    return False


def _targets(home, prior, target, state, oldkey):
    """Only Studio layout pairs, never arbitrary source roots supplied by a settings file."""
    for name in (*TREES, *SINGLE):
        if oldkey and name == "Studio/wheels":
            name = "Studio"  # Only the download cache on a custom workspace.
        yield prior/name, target/name
    newstore = target/"Builds"/(STORE+state["active"])
    if oldkey:
        yield prior/"Builds"/(STORE+oldkey), newstore
        yield prior/"RunnerSessions", target/"RunnerSessions"
    if prior == home:
        for key in state.get("stores", {}).get(state["active"], []):
            base = home if key == "reference" else home/"Runners"/key/"VehicleForge"
            yield base/"Installed", newstore/key
            for name in ("catalog.json", "addons.tsv"):
                yield base/name, target/"RunnerSessions"/key/"VehicleForge"/name


def _index_redirects(prior, target, mappings):
    from game_resources import cache_key
    from workspace_storage import redirect
    profiles = prior/"GameData/profiles-v1.json"
    indices = {}
    if profiles.is_file():
        for row in _json(profiles)["profiles"].values():
            updated = dict(row)
            for field in ("catalog", "changeset"):
                updated[field] = redirect(row.get(field, ""), mappings)
            indices[profiles.parent/cache_key(row)] = target/"GameData"/cache_key(updated)
    return indices


def _required_folders(prior, state, key):
    """Retained workspaces need their store directories even when all packages moved."""
    if not key:
        return set()
    marker = prior/"Builds"/(STORE+key)
    legacy = state.get("legacy", {}).get(key, [])
    return {prior/"Projects", prior/"Builds", marker} | {
        marker/profile for profile in state.get("stores", {}).get(key, []) if profile not in legacy
    }


def review(home, prior, target, mappings=None, *, editing=False):
    from workspace_storage import cleanup_idle
    state = paths.state(home)
    if (paths.root(home) != target or prior == target or prior not in previous(home)
            or not state["active"] or prior.is_relative_to(target) or target.is_relative_to(prior)):
        raise ValueError("The selected workspaces changed. Refresh storage before cleanup.")
    library.ordinary_path(prior)
    oldkey = next((k for k, v in state["locations"].items() if Path(v) == prior), None)
    if oldkey:
        paths.verify(prior, oldkey)
    cleanup_idle(home)
    protected = _protected(home, prior, target)
    plan = Plan(prior, target, state["active"], mappings, editing)
    targets = list(_targets(home, prior, target, state, oldkey))
    exact = isinstance(mappings, Migration)
    redirects = mappings if exact else targets
    indices = _index_redirects(prior, target, redirects)
    seen = set()
    packages = {}
    indexes = {}
    verified_reports = set()

    def check_build_output(src, dst):
        """Reports are removable only in a verified, content-addressed Studio build."""
        from build_storage import _receipt
        receipt = None
        for folder in (src, dst):
            file = folder/"build-inputs.json"
            if not file.is_file() or _signature(file)[2] > 65536:
                raise ValueError("Unverified build receipt")
            data = _json(file)
            key = data.get("key")
            if (not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key)
                    or not re.fullmatch(r"[a-z][a-z0-9_]{1,47}-" + key[:20] + r"(?:-[0-9]+)?", folder.name)
                    or data != _receipt(folder, key) or receipt is not None and receipt != data):
                raise ValueError("Changed or unverified build")
            check_package(folder/"native")
            receipt = data
        for name in receipt["outputs"]:
            rel = Path(name)
            if (name in ("config.json", "occupant-fit.json", "identity-text.preview.bin")
                    or rel.parent == Path("resources") and rel.suffix == ".json"):
                verified_reports.add(src/rel)
        verified_reports.add(src/"build-inputs.json")

    def check_package(folder):
        if folder not in packages:
            library.ordinary_path(folder)
            packages[folder] = library.package_inventory(folder, library.check_build(folder))
        return packages[folder]

    def visit(src, dst):
        if src in seen:
            return
        seen.add(src)
        rel = src.relative_to(prior)
        try:
            sig = _signature(src)
            if any(src.resolve().is_relative_to(root) for root in protected):
                raise ValueError("Original installation or active reference")
            if editing and rel.parts[0] in ("Projects", "Thumbnails", "Recovery"):
                raise ValueError("An open project may still use this location")
            if src.is_dir():
                if rel.parts[0] == "Studio" and len(rel.parts)>1 and rel != Path("Studio/wheels"):
                    raise ValueError("Outside the download cache")
                if rel.parts[0] == "RunnerSessions" and (len(rel.parts) > 3 or
                        len(rel.parts) > 1 and rel.parts[1] not in state.get("stores", {}).get(state["active"], []) or
                        len(rel.parts) == 3 and rel.parts[2] != "VehicleForge"):
                    raise ValueError("Private session, player, settings or save data")
                if src.name in (".history", "saves", "backups") or src.name.startswith((".vf-copy-", ".prepare-")):
                    raise ValueError("Save, staging or rollback data")
                if dst.is_dir():
                    library.ordinary_path(dst)
                elif exact and src in mappings.sources:
                    raise ValueError("No matching destination directory")
                elif rel.as_posix() not in TREES:
                    raise ValueError("No matching managed folder")
                if rel.parent == Path("Builds") and (src/"build-inputs.json").exists():
                    check_build_output(src, dst)
                items = list(src.iterdir())
                for item in items:
                    if rel == Path("Builds") and item.name.startswith(STORE):
                        continue
                    visit(item, dst/item.name)
                if all(child in plan.directories or child in plan.identities for child in items):
                    plan.directories[src] = sig
                return
            if exact and mappings.sources.get(src) != sig[2:]:
                raise ValueError("Changed or outside the migration")
            dst = indices.get(src, dst)
            dest_rel = dst.relative_to(target)
            if src not in verified_reports and not _known(dest_rel, exact):
                raise ValueError("Unrecognized file or protected resource")
            if dest_rel.parts[0] == "RunnerSessions":
                profile = dest_rel.parts[1]
                if profile not in indexes:
                    store = target/"Builds"/(STORE+state["active"])/profile
                    library.ordinary_path(store)
                    rows = list(library.installed_rows(store))
                    catalog, records = library.index_contents(rows)
                    indexes[profile] = {"catalog.json": json.dumps(catalog, indent=2), "addons.tsv": records}
                library.ordinary_path(dst)
                expected = indexes[profile][dst.name].replace("\n", os.linesep).encode("utf-8")
                if dst.stat().st_size != len(expected) or dst.read_bytes() != expected:
                    raise ValueError("Changed installation index")
            if not exact and dest_rel.parts[0] == "Projects" and dst.name == "vehicle.glb":
                for side in (src, dst):
                    if _json(side.with_name("import.vehicle")).get("source") != side.name:
                        raise ValueError("Unconfirmed imported source")
            if dest_rel.parts[0] == "Builds" and (len(dest_rel.parts) > 1 and
                    (dest_rel.parts[1].startswith(STORE) or dst.parent.name == "native")):
                if dst.name not in check_package(dst.parent) or src.name not in check_package(src.parent):
                    raise ValueError("Incomplete vehicle package")
            dest_sig = _signature(dst)
            if dst.samefile(src) or dst.is_dir():
                raise ValueError("Not an independent file")
            source_hash = project_library.fingerprint(src)
            target_hash = project_library.fingerprint(dst)
            if dest_rel.parts[0] == "Compiler" and dst.suffix in (".exe", ".json"):
                from tools import encoder_release as pin
                if dst.suffix == ".exe" and target_hash != pin.SHA256:
                    raise ValueError("Unverified compiler")
                if dst.suffix == ".json" and _json(dst) != dict(
                        source=pin.SOURCE_ID, sha256=pin.SHA256, target=pin.TARGET, origin="included"):
                    raise ValueError("Unknown compiler receipt")
            if source_hash != target_hash:
                expected = _metadata(src, rel, redirects)
                if expected is None or dst.read_bytes() != json.dumps(expected, indent=2, allow_nan=False).encode("utf-8").replace(
                        b"\n", os.linesep.encode()):
                    raise ValueError("Changed or unverified copy")
            plan.identities[src] = sig, dest_sig, target_hash
            plan.append((src, dst, sig[2], source_hash))
        except (OSError, ValueError, KeyError, TypeError) as error:
            plan.retained[src] = (str(error) if isinstance(error, ValueError) else
                                  "Missing, locked or unverifiable counterpart")

    for src, dst in reversed(targets):
        if src.exists() or src.is_symlink():
            visit(src, dst)
    for name in PROTECTED:
        if (prior/name).exists():
            plan.retained[prior/name] = "Private runner, saves, game environment or rollback data"
    if prior == home:
        for name, why in (("Studio", "Trusted editor runtime and bootstrap integrity files"),
                          ("cache", "Local Qt graphics cache"), ("Runners", "Runner settings and private session data"),
                          ("LocalRunnerApprovals", "Local, path-bound approvals"),
                          (paths.SETTINGS, "Active workspace preference"), ("library.lock", "Cross-process synchronization")):
            if (home/name).exists():
                plan.retained[home/name] = why
    for path in prior.iterdir():
        if path not in seen and path not in plan.retained:
            plan.retained[path] = "Outside managed cleanup or required for recovery"
    if oldkey and plan.retained:
        # A partial previous workspace must remain openable for recovery.
        for folder in _required_folders(prior, state, oldkey):
            plan.directories.pop(folder, None)
    return plan


def remove(home, prior, target, plan):
    from workspace_storage import atomic_json
    if not isinstance(plan, Plan) or (prior, target) != (plan.prior, plan.target):
        raise ValueError("Review this workspace again before removing copies.")
    removed = size = 0
    skipped = []
    with library.locked():
        current = review(home, prior, target, plan.mappings, editing=plan.editing)
        if current.key != plan.key:
            raise ValueError("Workspace changed. Review copies again.")
        matching = set(current)
        plan.retained.update(current.retained)
        for row in plan:
            src, dst, length, digest = row
            try:
                if row not in matching or current.identities[src] != plan.identities[src]:
                    raise ValueError("Changed since preview")
                source_id, target_id, after = current.identities[src]
                if (_signature(src) != source_id or _signature(dst) != target_id or
                        project_library.fingerprint(dst) != after or project_library.fingerprint(src) != digest
                        or _signature(src) != source_id or _signature(dst) != target_id):
                    raise ValueError("Changed during cleanup")
                src.unlink()
                removed += 1
                size += length
            except (OSError, ValueError):
                skipped.append(src)
                plan.retained[src] = "Changed, in use or inaccessible"
        state = paths.state(home)
        key = next((k for k, v in state["locations"].items() if Path(v) == prior), None)
        structural = _required_folders(prior, state, key)
        for folder in sorted(plan.directories, key=lambda p: len(p.parts), reverse=True):
            if folder in structural:
                continue
            try:
                if (_signature(folder) != plan.directories[folder] or
                        current.directories.get(folder) != plan.directories[folder]):
                    raise ValueError("Changed since preview")
                folder.rmdir()  # Never recursive. New or locked files win the race.
                plan.removed_dirs += 1
            except (OSError, ValueError):
                plan.retained[folder] = "Changed, in use or not empty"
        if key and structural <= plan.directories.keys() and not plan.retained and not skipped:
            # Remove the old selector only once all its data was moved. Never delete the root.
            if (all(_signature(p) == plan.directories[p] for p in structural)
                    and all(not (set(p.iterdir()) - structural) for p in structural | {prior})):
                for name in ("locations", "legacy", "stores"):
                    state.get(name, {}).pop(key, None)
                atomic_json(home/paths.SETTINGS, state)
                for folder in sorted(structural, key=lambda p: len(p.parts), reverse=True):
                    try:
                        if _signature(folder) != plan.directories[folder]:
                            raise ValueError("Changed since preview")
                        folder.rmdir()
                        plan.removed_dirs += 1
                    except (OSError, ValueError):
                        plan.retained[folder] = "In use or not empty"
    return removed, size, skipped
