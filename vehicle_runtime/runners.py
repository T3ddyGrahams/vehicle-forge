"""Private, local runner profiles. No executable is launched during discovery."""
import hashlib, os, json
import re
from pathlib import Path
from .core import HOME, load, save, digest
from reference_data import environment
from . import platform_support, runner_adapters as adapters

REFERENCE = "reference"
# Verified title storage for the two ABI-1 adapters on build 1.0.2.1.
PROVIDER = "data/7952987A/storage/settings/vise_addons"

def isolated_archive(archive, source):
    """Check that the startup target is a separate, ordinary archive file."""
    from .library import ordinary_path

    archive=Path(archive).absolute()
    source=Path(source).resolve(strict=True)
    ordinary_path(archive)
    if (archive.name!="packs.rpf" or archive.parent==source.parent
            or not archive.is_file() or archive.samefile(source)
            or archive.stat().st_nlink!=1 or archive.stat().st_size!=source.stat().st_size):
        raise ValueError("The selected game is not a separate writable test copy. Use Prepare modded game environment in Runner setup, or select a verified existing isolated installation.")
    return archive


def archive_in_use(archive, current):
    for key in profiles():
        path = directory(key)/"multi-host.json"
        if key == current or not path.exists():
            continue
        try:
            other = load(path)
            if other.get("nativeMod") is True and "privateArchive" not in other:
                continue
            if archive.samefile(other["privateArchive"]):
                return True
        except FileNotFoundError:
            continue
    return False

from .compatibility import (
    BUILD, TITLE, HOSTS, COMPONENTS, PROFILES, VODKA_NATIVE_HOST, VODKA_NATIVE_PAIR,
)
from .local_pairing import approval, RUNNER_PROFILES
from . import managed_player


def component_pair(fingerprint, files, executable=None):
    """Match one full reviewed set. Never mix components from different sets."""
    approved = (COMPONENTS, VODKA_NATIVE_PAIR) if fingerprint == VODKA_NATIVE_HOST else (COMPONENTS,)
    local = approval(executable, fingerprint) if executable is not None else None
    if local and fingerprint not in HOSTS:
        approved = (local["componentSha256"],)
    actual = {name: digest(path) if path.is_file() else None for name,path in files.items()}

    def differences(expected):
        return [name for name,checksum in expected.items() if actual.get(name)!=checksum]

    pair = min(approved, key=lambda expected: len(differences(expected)))
    missing = differences(pair)
    if local and local.get("scope") == "upstream-097-player":
        from .player import conflicts, exact
        for name, value in pair.items():
            if name not in missing and not exact(files[name], value):
                missing.append(name)
        if conflicts(executable.parent):
            missing.append("Unexpected plugin in player folder")
    return pair, missing

def directory(key):
    if key == REFERENCE:
        return HOME
    if not re.fullmatch("[a-f0-9]{24}",key):
        raise ValueError("Invalid runner profile")
    path = HOME/"Runners"/key/"VehicleForge"
    if path.resolve()!=path or (path/"Installed").resolve()!=path/"Installed":
        raise ValueError("Linked runner profiles are unsupported")
    return path

def profiles():
    return [REFERENCE]+sorted(p.parent.parent.name for p in (HOME/"Runners").glob("*/VehicleForge/runner.json"))

def active():
    p=HOME/"active-runner.json"
    key=load(p)["profile"] if p.exists() else REFERENCE
    if key not in profiles():
        raise ValueError("Selected runner profile was removed")
    return key

def saved_target(key):
    path = HOME/"active-runner.json"
    if path.exists():
        data = load(path)
        if data.get("profile") == key:
            return data.get("target")
    return None


def staged_match(path, fingerprint, target):
    """Find the approved staged counterpart of a raw build. Never trust a report as policy."""
    for root in path.parents[:5]:
        if not (root/"pairing-report.json").is_file():
            continue
        for folder in ("evaluation-pair","verified-pair"):
            candidate = root/folder/path.name
            try:
                if candidate==path or not candidate.is_file():
                    continue
                ordinary = candidate.resolve(strict=True)
                if ordinary != candidate or digest(candidate)!=fingerprint:
                    continue
                policy = approval(candidate,fingerprint)
                if not policy or (target and policy["runner"]!=target):
                    continue
                _, missing = component_pair(fingerprint,{n:candidate.parent/n for n in COMPONENTS},candidate)
                if not missing:
                    return candidate
            except (OSError,ValueError):
                continue
    return None


def supports_startup(info):
    """Report a distinct verified method without ever upgrading the host ABI."""
    return bool(info and (info.get("abi") == 1 or info.get("original_vfs")))


def target_error(target, info):
    """Build intent never supplies identity or authorizes a path."""
    if not target:
        return ""
    verified = info.get("profile_id")
    if not verified:
        return (f"{target} selected. No verified runner identity at this path. "
                "Select the original approved executable in evaluation-pair or verified-pair, "
                "or select a verified, adapted installation.")
    if target != verified:
        return (f"Selected {target}, but this executable is {verified}. "
                "Choose a matching installation or explicitly use the detected version.")
    if info.get("native_repair"):
        return info["error"] or "Review and repair the installed mod first."
    if info.get("stock_target"):
        if info.get("native_offer"):
            return "Choose Check and prepare to set up Vehicle Forge in the runner’s mods folder."
        if info.get("installation_issue"):
            return info["installation_issue"]
        if info.get("source_build"):
            return "Choose Check and prepare to review the player and its VISE pairing."
        if not info.get("support_available"):
            return "This original runner cannot start installed vehicles. Choose another compatible installation or work offline."
        return "Choose Check and prepare to set up a private player for this installation."
    if not supports_startup(info):
        return f"{target} cannot start installed vehicles here. Select a supported original installation."
    if info.get("pairing_status") != "verified":
        return f"{target} identified. Restore its approved component set in Runner setup before continuing."
    return ""


def target_conflict(key, info):
    return target_error(saved_target(key), info)


def executable(key):
    root=directory(key)
    if key==REFERENCE:
        cfg=load(root/"multi-host.json")
        return Path(cfg["root"])/"bin"/cfg["process"]
    data = load(root/"runner.json")
    required_layered(key, data)
    path = Path(data["executable"])
    if "managedSourceSha256" in data and (path.parent != managed_player.folder_for(key) or not path.exists()):
        original = Path(data["originalRunner"])
        managed_player.check_source(original, data["managedSourceSha256"])
        return original
    return path

def label(key):
    if key==REFERENCE:return "LARP City"
    profile=load(directory(key)/"runner.json")
    if profile.get("label"):
        return profile["label"]
    if profile.get("nativeMod") is True:
        return f"Native mod · {managed_player.installation(Path(profile['executable'])).name}"
    if profile.get("managedSourceSha256"):
        return f"Private player · {managed_player.installation(Path(profile['originalRunner'])).name}"
    # A display hint only. Never infer compatibility or approval from a path.
    exe=Path(profile["executable"])
    folder=exe.parent
    location=folder.name or folder.anchor
    if location in ("verified-pair","evaluation-pair"):
        if (folder.parent.parent.parent.name == "RuntimePacks"
                and folder.parent.parent.name in RUNNER_PROFILES
                and re.fullmatch("[a-f0-9]{24}", folder.parent.name)):
            from .runner_selection import description
            return description(folder.parent.parent.name).partition(" ·")[0] + " · Precompiled"
        # Studio's generated build folders end in a nanosecond timestamp.
        source=re.sub(r"-[0-9]{18,20}$","",folder.parent.name)
        location="Studio build" + (f" ({source})" if source else "")
    return f"{exe.name} · {location}" if location else exe.name

def rename(key,name):
    if key==REFERENCE or not name.strip():raise ValueError("Choose a non-empty custom profile name")
    path=directory(key)/"runner.json"
    save(path,dict(load(path),label=name.strip()))

def retire(key):
    if key in (REFERENCE,active()):raise ValueError("Select another active runner first")
    root=directory(key)
    (root/"runner.json").replace(root/"inactive.json")

def add(path):
    path=Path(path).resolve(strict=True)
    if path.is_dir():
        from .runner_selection import folder_candidates
        found, hints, issues = folder_candidates(path, diagnostics=True)
        candidates = found + hints
        if not candidates:
            raise ValueError(issues[0] if issues else "No runner executable found.")
        if len(candidates)!=1:raise ValueError("Select a folder containing one compatible runner.")
        path=candidates[0]
    if path.suffix.lower()!=".exe" or not path.is_file():
        raise ValueError("Select the runner executable")
    if HOME.resolve().is_relative_to(managed_player.installation(path).resolve()):
        if managed_player.identify(path, digest(path)):
            managed_player.check_location(path)
    recovery = False
    unbound = None
    disconnected = []
    # A verification-only entry may have been saved while the new digest was
    # unknown. Prefer the installed library as soon as the update is trusted.
    from .runner_update import candidate
    for key in profiles():
        if key != REFERENCE:
            original = load(directory(key)/"runner.json")
            if original.get("originalRunner") and Path(original["originalRunner"]) == path and candidate(key, original):
                return key
    for key in profiles():
        if key == REFERENCE:
            if (directory(key)/"multi-host.json").exists() and executable(key).resolve()==path:
                return key
            continue
        saved = load(directory(key)/"runner.json")
        if "alternateOf" in saved:
            # Selecting the original folder still opens its primary profile.
            if "managedSourceSha256" in saved and Path(saved["executable"]).resolve() == path:
                required_layered(key, saved)
                return key
            continue
        if saved.get("nativeMod") and not Path(saved["executable"]).exists():
            disconnected.append((key, saved))
        if Path(saved["executable"]).resolve() == path:
            if saved.get("managedSourceSha256") or saved.get("nativeMod"):
                return key
            # A saved inspection can sort ahead of the installed player after migration.
            unbound = unbound or key
            continue
        if saved.get("managedSourceSha256") and Path(saved["originalRunner"]) == path:
            if digest(path) != saved["managedSourceSha256"]:
                # A different installation must never inherit an approval, private player or binding.
                recovery = True
                continue
            managed_player.check_source(path, saved["managedSourceSha256"])
            if saved.get("originalVfs") is True:
                # A version change or damaged player must never replace a previously
                # authorized folder. Prefer any already repaired primary for this source.
                try:
                    _verified_original(key, saved)
                except (ValueError, KeyError, OSError):
                    recovery = True
                    continue
            return key
    for key, saved in disconnected:
        from .mod_service import remember_move
        if remember_move(directory(key), saved, path):
            return key
    if unbound:
        return unbound
    key=hashlib.sha256(str(path).casefold().encode()).hexdigest()[:24]
    root=directory(key)
    # A same-family upgrade keeps the profile ID of the previous executable.
    while (root/"runner.json").exists() or (recovery and (
            root.parent.exists() or managed_player.folder_for(key).exists())):
        key=hashlib.sha256((key+str(path).casefold()).encode()).hexdigest()[:24]
        root=directory(key)
    root.mkdir(parents=True,exist_ok=True)
    if (root/"inactive.json").exists():
        (root/"inactive.json").replace(root/"runner.json")
    else:
        record = dict(version=1, executable=str(path))
        if recovery:
            record["label"] = "Replacement profile"
        save(root/"runner.json", record)
    return key

def _alternate_key(primary, original, layered, *, generation=""):
    # Do not change the path-derived key, approvals or shortcuts of older profiles.
    identity = f"original-vfs-alternate\0{primary}\0{str(original).casefold()}\0{int(layered)}"
    if generation:
        identity += "\0" + generation
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def required_layered(key, record):
    """A secondary profile fixes the requested mode, never the permission to use it."""
    if "alternateOf" not in record and "requiredLayered" not in record:
        return None
    primary = record.get("alternateOf")
    mode = record.get("requiredLayered")
    generation = record.get("runtimePin", "")
    if "runtimePin" in record and (mode is not True or not isinstance(generation, str)
                                   or not re.fullmatch("[0-9a-f]{64}", generation)):
        raise ValueError("Invalid alternate runtime identity.")
    bound = "managedSourceSha256" in record
    original = Path(record["originalRunner"] if bound else record["executable"])
    if (not isinstance(primary, str) or not re.fullmatch("[a-f0-9]{24}", primary)
            or primary == key or not original.is_absolute() or not isinstance(mode, bool)
            or key != _alternate_key(primary, original, mode, generation=generation)
            or (bound and (record.get("originalVfs") is not True or record.get("layeredVfs", False) is not mode))
            or (not bound and set(record) - {"version", "executable", "alternateOf", "requiredLayered", "runtimePin", "label"})):
        raise ValueError("Invalid alternate runner profile. Check the original installation.")
    return mode


def _verified_original(key, record):
    """Verify a bound player even if its game setup still needs an XML export."""
    from . import stock_player
    if record.get("originalVfs") is not True or "managedSourceSha256" not in record:
        raise ValueError("Prepare a verified original runner before adding another VISE profile.")
    required_layered(key, record)
    target = managed_player.check_binding(directory(key), record)
    host = Path(record["executable"])
    layered = record.get("layeredVfs") is True
    if not stock_player.approved(host, target, layered=layered):
        raise ValueError("Confirm the existing original runner pairing first.")
    stock_player.verify(host, target, layered=layered)
    return Path(record["originalRunner"]), layered


def add_alternate(key):
    """Select the other VISE profile. Never copy a player, session, library or approval."""
    import tempfile
    from . import library, player, stock_player
    platform_support.require_windows_runner()
    if key == REFERENCE:
        raise ValueError("Select a prepared original runner.")
    with library.locked():
        record = directory(key) / "runner.json"
        player.regular(record)
        current = load(record)
        if current.get("nativeMod"):
            from . import mod_service
            pair = mod_service.target(directory(key))
            original, fingerprint = Path(pair["path"]), pair["hostSha256"]
            # The separate profile must prepare its own proxy and session.
            # Use the same version of Vise Forge while keeping identity,
            # library and authorization separate.
            layered = False
        else:
            original, layered = _verified_original(key, current)
            fingerprint = current["managedSourceSha256"]
        target = managed_player.check_source(original, fingerprint)
        if not stock_player.available(original, target, fingerprint):
            raise ValueError("Select the complete matching original runner folder.")
        primary = current.get("alternateOf")
        # Legacy experimental secondaries keep their old key and approval.
        # Fresh Forge profiles are scoped to this exact published artifact.
        generation = player.LAYERED_PIN if not primary and not layered else ""
        other = primary or _alternate_key(key, original, not layered, generation=generation)
        root = directory(other)
        active_file, inactive = root / "runner.json", root / "inactive.json"
        for path in (active_file, inactive):
            player.regular(path)
        if active_file.exists() and inactive.exists():
            raise ValueError("Conflicting runner profiles. Check the profile folder.")
        if active_file.exists() or inactive.exists():
            saved = load(active_file if active_file.exists() else inactive)
            if saved.get("alternateOf") != (None if primary else key):
                raise ValueError("This runner folder belongs to a different profile.")
            if primary and saved.get("nativeMod") is True:
                from . import mod_service
                pair = mod_service.target(root)
                if Path(pair["path"]) != original or pair["hostSha256"] != fingerprint:
                    raise ValueError("Restore the matching original runner before switching.")
                if inactive.exists():
                    inactive.rename(active_file)
                return other
            if "managedSourceSha256" in saved:
                source, mode = _verified_original(other, saved)
            else:
                source, mode = Path(saved["executable"]), required_layered(other, saved)
            if source != original or mode is None or mode is layered:
                raise ValueError("Expected the same installation with the other VISE version.")
            if inactive.exists():
                inactive.rename(active_file)
            return other
        if primary or root.parent.exists() or managed_player.folder_for(other).exists():
            raise ValueError("Missing or incomplete profile. Check the existing player folders.")
        # Publish only a selection, using a fresh sibling so a failed save leaves
        # neither a partial profile nor a newly authorised executable.
        with tempfile.TemporaryDirectory(dir=root.parent.parent) as tmp:
            pending = Path(tmp) / other
            (pending / root.name).mkdir(parents=True)
            save(pending / root.name / "runner.json",
                 dict(version=1, executable=str(original), alternateOf=key, requiredLayered=not layered,
                      **({"runtimePin": generation} if generation else {})))
            pending.rename(root.parent)
        return other


def detect(*, auto_select=True):
    if not platform_support.IS_WINDOWS:
        return
    # Never search unrelated folders. Only revisit saved registrations.
    if auto_select and not (HOME/"active-runner.json").exists():
        from .runner_selection import preferred
        rows = {}
        for key in profiles():
            try:
                rows[key] = inspect(key, display=True)
            except (OSError, ValueError, KeyError):
                continue
        selected = preferred(rows)
        if selected and not (HOME/"multi-host.json").exists():
            save(HOME/"active-runner.json", dict(profile=selected))


def inspect(key, *, display=False):
    root=directory(key)
    path=executable(key)
    if display and key != REFERENCE and not path.is_file():
        from .mod_service import relocation
        path = relocation(root, load(root / "runner.json")) or path
    fingerprint=digest(path)
    from . import stock_player
    private = False
    update = False
    original_vfs = False
    layered = False
    original = None
    required = None
    if key != REFERENCE:
        binding = load(root/"runner.json")
        required = required_layered(key, binding)
        if "managedSourceSha256" in binding and path != Path(binding["originalRunner"]):
            if display and binding.get("originalVfs") and binding["managedSourceSha256"] != digest(Path(binding["originalRunner"])):
                from .runner_update import candidate
                replacement = candidate(key, binding)
                if not replacement:
                    raise ValueError("The original runner changed. Verify its folder or restore the original version to reuse this player.")
                path, fingerprint = replacement
                update = True
            else:
                managed_player.check_binding(root, binding)
                original_vfs = bool(binding.get("originalVfs"))
                layered = original_vfs and binding.get("layeredVfs") is True
                original = binding["originalRunner"]
                private = True
    stock_target = managed_player.identify(path, fingerprint) if not private else None
    name,abi=HOSTS.get(fingerprint,("Unknown executable",0))
    spec=PROFILES.get(name)
    if spec:spec.validate(abi)
    local = approval(path, fingerprint) if not spec else None
    if local:
        name = f"{local['runner']} (local evaluation)"
        if local["runner"].startswith(("pascalvodka-", "vodka-0.")):
            family = "PascalVODKA" if local["runner"].startswith("pascal") else "VODKA"
            name = family + " (local evaluation)"
        abi = 1
    from .player import HOSTS as PLAYERS
    eligible = PLAYERS.get(fingerprint)
    if private and local and local.get("sourceRecipe"):
        eligible = local["runner"]
    recognized=fingerprint in HOSTS or local is not None or bool(eligible)
    if private and local:
        name = "LARP More Better" if local["runner"].startswith("lmb-") else "VODKA"
    if eligible and not local:
        name = eligible + " · VISE setup required"
    # Resolve once from trusted evidence, independently of display names and file version metadata.
    profile_id = spec.profile_id if spec else local["runner"] if local else eligible
    if not profile_id and not abi:
        profile_id = stock_target or (managed_player.identify(path, fingerprint) if original_vfs else None)
        if profile_id:
            recognized = True
            name = adapters.label(profile_id)
    pair,missing=component_pair(fingerprint,{name:path.parent/name for name in COMPONENTS},path)
    if original_vfs:
        # The approved original program and VISE are scoped to this private
        # directory. Neither the global host table nor ABI-1 policies change.
        policy = {"layered": True} if layered else {}
        if abi or local or not stock_player.approved(path, profile_id, **policy):
            raise ValueError("Confirm the original VISE pairing for this private player.")
        stock_player.verify(path, profile_id, **policy)
        pair, missing = stock_player._components(layered), []
    if eligible and not local:
        # Only for display until the user approves the precise host and set.
        from .player import UPSTREAM_097
        pair = UPSTREAM_097
        missing = [n for n,sha in pair.items() if not (path.parent/n).is_file() or digest(path.parent/n)!=sha]
    config=root/"multi-host.json"
    game="unconfigured"
    error=""
    if not abi and not original_vfs:
        error="No verified synchronous startup adapter for this executable"
    elif missing:
        error="Missing or incompatible components: "+", ".join(missing)
    elif not config.exists():
        error="No modded game environment configured"
    try:
        if config.exists() and not update and (key == REFERENCE or not binding.get("nativeMod")):
            cfg=load(config)
            base=Path(cfg["root"]).resolve(strict=True)
            args=cfg["arguments"]
            bin_dir = base/"bin" if key==REFERENCE else path.parent
            if not (bin_dir/cfg["process"]).samefile(path) or cfg["process"]!=path.name:
                raise ValueError("Profile executable mismatch")
            if args[:1]!=["run"] or len(args)<2:
                raise ValueError("Unsupported game invocation")
            # A stock profile has no writable aliases to original game files while idle.
            if original_vfs:
                title = Path(args[1])
                from .library import ordinary_path
                ordinary_path(title, missing=True)
                source_root = cfg.get("sharedGameSource")
                if not isinstance(source_root, str) or not Path(source_root).is_absolute():
                    raise ValueError("Original game binding missing. Reconnect Original game files in Runner setup "
                                     "and prepare this runner again.")
                source_title = Path(source_root) / title.name
                ordinary_path(source_title)
            else:
                title = Path(args[1]).resolve(strict=True)
                source_title = title
            game=BUILD if digest(source_title)==TITLE else "unknown"
            if game!=BUILD:
                error="Unknown game executable. Startup disabled"
            overlay=cfg.get("archiveOverlay")
            if overlay is not None and (overlay!="startup-v1" or not local or local.get("startupArchiveOverlay")!=1):
                raise ValueError("The approved runner does not support private startup archive redirection")
            if not overlay and title.parent!=Path(cfg["privateArchive"]).resolve().parent:
                error="Title and private archive directories differ"
            if key!=REFERENCE:
                game_inputs = environment(HOME, layered=True) if layered else environment(HOME)
                archive=isolated_archive(cfg["privateArchive"],game_inputs["archive"])
                if cfg.get("sharedGameSource"):
                    source=Path(cfg["sharedGameSource"]).resolve(strict=True)
                    if source!=Path(game_inputs["archive"]).resolve().parent:
                        raise ValueError("The modded game environment belongs to different original game files")
                    from .game_environment import validate_view,validate_overlay
                    if overlay:
                        if title.parent!=source:
                            raise ValueError("Overlay profile must launch the verified original title")
                        from .game_environment import destination_for
                        if archive.parent != destination_for(HOME, key, source, overlay=True):
                            raise ValueError("The private archive belongs to another workspace. Prepare this runner again.")
                        validate_overlay(source,archive.parent)
                    elif original_vfs:
                        from .game_environment import validate_session
                        validate_session(source, title.parent)
                    else:
                        validate_view(source,title.parent)
                elif overlay:
                    raise ValueError("Missing protected original GameData binding")
                from .package_storage import runtime_data
                if base != runtime_data(root).parent/"session" or archive_in_use(archive,key):
                    error="A separate modded game environment and runner session are required"
                if args != adapters.args(profile_id, title):
                    error="Unexpected title invocation"
                if cfg["provider"]!=PROVIDER or (base/cfg["provider"]).resolve()!=base/cfg["provider"]:
                    error="Unsafe provider directory"
                for field,folder in (("LARP_DATA_DIR","data"),("LARP_CACHE_DIR","cache")):
                    if Path(cfg["environment"][field]).resolve()!=base/folder:
                        error="Profile data and cache must be isolated"
            if original_vfs:
                expected_scope = stock_player.LAYERED_SCOPE if layered else stock_player.SCOPE
                if (cfg.get("transport") != expected_scope or not cfg.get("sharedGameSource")
                        or overlay or set(cfg["environment"]) != {"LARP_DATA_DIR", "LARP_CACHE_DIR"}):
                    raise ValueError("Expected a protected game view for this original runner.")
                from .game_environment import destination_for
                if title.parent != destination_for(HOME, key, source):
                    raise ValueError("The original runner is bound to another game view.")
            elif cfg.get("transport") in (stock_player.SCOPE, stock_player.LAYERED_SCOPE) or not cfg["environment"].get("VISE_NOTIFY_ONLY"):
                error="Startup bridge disabled"
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        if not display:
            raise
        if game == "unconfigured":
            game = "unavailable"
        error = str(exc) or "Invalid isolated game profile"
    # Display can report runtime dependencies independently of other blockers.
    # Only the existing ABI/title/profile success path can affect launch readiness.
    # Stock eligibility is independent of the legacy ABI-1 build manifest.
    original_candidate = stock_player.eligible(stock_target, fingerprint)
    issue, runner_sizes = stock_player.check_installation(path, stock_target) if original_candidate else ("", None)
    direct = original_candidate and not issue
    dependency_status = "not-checked"
    runtime_missing = []
    runtime_recovery = ""
    if not error or display or original_candidate:
        from .runner_dependencies import requirements, runtime_errors, recovery_message
        runner = profile_id if profile_id != "larp-city" else None
        if original_vfs or direct:
            dependency_status = "available"  # Exact original inventory verified above.
        elif issue:
            dependency_status, runtime_missing, runtime_recovery = "missing", [issue], issue
        elif adapters.is_darner(runner) or adapters.dynamic(runner):
            dependency_status = "missing"
        elif runner:
            revision = RUNNER_PROFILES[runner][0]
            try:
                runtime_spec = requirements(runner, revision)
                runtime_missing = runtime_errors(path.parent, runtime_spec, revision)
                dependency_status = ("no-profile" if runtime_spec is None else
                                     "missing" if runtime_missing else "available")
                if runtime_missing:
                    runtime_recovery = recovery_message(runtime_missing, runtime_spec)
            except (OSError, ValueError, KeyError) as exc:
                if not display:
                    raise
                dependency_status = "unavailable"
                runtime_recovery = ("Could not check runtime dependencies: " + str(exc) +
                                    ". Select a complete local installation.")
            if runtime_recovery and not error:
                error = runtime_recovery
        elif recognized:
            dependency_status = "no-profile"
    pairing_status = "not-authorized" if not (abi or original_vfs) else "mismatch" if missing else "verified"
    if stock_target:
        original = str(path)
    support_available = direct
    source_build = source_cached = False
    component = None
    if required is not None and not private and not original_candidate:
        raise ValueError("This alternate profile requires the complete original runner installation.")
    if original_candidate:
        error = issue or ("Review the runner update." if update else
                          "Choose Check and prepare to set up a private copy of this original runner.")
    elif stock_target and stock_target in managed_player.INVENTORIES:
        support_available = (managed_player.archive(stock_target).is_file()
                             or (managed_player.folder_for(key) / path.name).is_file())
        from .source_player import possible, pointer
        from .player_component import available
        source_cached = pointer(stock_target).is_file()
        if not source_cached and not support_available:
            component = available(stock_target)
            support_available = component is not None
        developer = os.environ.get("VEHICLE_FORGE_DEVELOPER_BUILD") == "1"
        source_build = ((source_cached and not managed_player.archive(stock_target).is_file())
                        or (developer and not support_available and possible(stock_target)))
    from .runner_identity import identify, compatibility_state
    identity = identify(path, fingerprint) if display and not recognized else None
    if identity and identity.family:
        name = identity.title
        error = identity.message
    reviewable = False
    if identity and adapters.adapter(identity.family) and not identity.problem:
        reviewable = not adapters.probe(path, identity.family)
    row = dict(identity=identity, stock_target=stock_target,private_player=private,original_path=original,
        runner_update=update, reviewable=reviewable,
        original_vfs=original_vfs, layered_vfs=layered, prepare_original=direct,
        required_layered=None if private else required,
        source_build=source_build,source_cached=source_cached,
        runner_component=component.archive if component else None,
        support_available=support_available,
        name="LARP City" if name=="Series-X reference" else name,abi=abi,game=game,path=str(path),missing=missing,error=error,
        profile_id=profile_id, startup_archive_overlay=bool(local and local.get("startupArchiveOverlay")==1),
        recognized=recognized,pairing_status=pairing_status,
        dependency_status=dependency_status,runtime_missing=runtime_missing,runtime_recovery=runtime_recovery,
        sha256=fingerprint,version=spec.version if spec else adapters.version(profile_id) if profile_id else "unknown",
        capabilities=["profile", "package-v1", "original-vfs"] if original_vfs else list(spec.capabilities) if spec else ["profile", "package-v1", "startup-v1"] if local else [],
        packages=[1] if original_vfs else list(spec.packages) if spec else [1] if local else [],
        limitations=("Original installation remains read only." if issue else
                     "Private game view requires Windows hardlinks on the game drive." if direct or original_vfs
                     else "Verified player cache. Separate review required." if source_build and source_cached
                     else "Isolated local compilation and separate review required." if source_build
                     else "Missing startup notification and private archive redirection." if stock_target and not support_available
                     else "Uses a separate Vehicle Forge folder. Original installation stays unchanged." if stock_target or private
                     else spec.limitations if spec else "Local native evaluation only" if local else "Unreviewed executable"),
        player_eligible=bool(eligible and (not local or local["scope"]=="upstream-097-player")),
        provider=stock_player.FORGE_NAME if layered else "Original VISE 0.9.7" if original_vfs or eligible and (not local or local.get("scope")=="upstream-097-player") else
            "Approved diagnostic profile" if local else "Existing installation",
        runtime="Optional diagnostics off" if original_vfs or eligible and (not local or local.get("scope")=="upstream-097-player") else
            "missing or incompatible" if "plugins/vehicle_runtime.asi" in missing else pair.get("plugins/vehicle_runtime.asi","")[:12],
        vise="missing or incompatible" if any("vise" in f or "xinput" in f for f in missing) else pair.get("vise_core.dll","")[:12])

    if runner_sizes:
        row["runner_payload"], row["runner_space"] = runner_sizes
    if identity and identity.version:
        row["version"] = identity.version
    row["compatibility_state"] = compatibility_state(row)
    if issue:
        row["installation_issue"] = issue
    if direct or original_vfs:
        contract = adapters.adapter(profile_id)
        row["interfaces"] = dict(architecture="x64", startup="private game view", config=contract.config,
                                 components=contract.components or ".", arguments=adapters.args(profile_id, path.parent / "game_scarlett_master.exe")[2:])
    if key != REFERENCE and (binding.get("nativeMod") or (direct and not update)):
        from .mod_service import annotate
        annotate(root, binding, row)
        if adapters.direct_title(profile_id):
            # This host starts the native title directly. A classic proxy
            # installation would pass the wrong command line and startup ABI.
            row.update(prepare_original=False, support_available=bool(row.get("native_offer")),
                       player_eligible=False)
            if not row.get("native_offer") and not row.get("native_mod"):
                row["error"] = row.get("native_unavailable") or row["error"]
        row["compatibility_state"] = compatibility_state(row)
    if key != REFERENCE and (original_candidate or binding.get("nativeMod") or original_vfs):
        from . import graphics_runtime
        try:
            graphics_runtime.prerequisites(path)
        except (ValueError, OSError) as exc:
            row.update(system_dependency=str(exc), dependency_status="missing",
                       runtime_missing=[str(exc)], runtime_recovery=str(exc))
            if not row.get("error"):
                row["error"] = str(exc)
    if key != REFERENCE and binding.get("alternateOf"):
        parent = directory(binding["alternateOf"]) / "runner.json"
        if parent.is_file():
            from . import player
            player.regular(parent)
            row["native_primary"] = load(parent).get("nativeMod") is True
    if adapters.dynamic(profile_id):
        row["origin_source"] = (adapters.release(profile_id) or {}).get("source")
        row["origin_unverified"] = row["origin_source"] == adapters.UNVERIFIED
        if key != REFERENCE and row["origin_unverified"] and private:
            row["trusted_local"] = binding.get("localTrust") == fingerprint
        if row["origin_unverified"]:
            row["compatibility_state"] = adapters.ORIGIN_WARNING
    row["compatibility"] = adapters.classify(row).value
    return row


def diagnostics(key):
    from .package_storage import installed
    info=inspect(key, display=True)
    base = directory(key)
    if info.get("private_player") and load(base/"runner.json").get("sourceBuild"):
        from . import reference_host, package_status
        info["lastSessionStartup"] = "pending"
        if not info.get("error") and (base / "multi-host.json").is_file():
            log = reference_host.session_log_path(base, Path(load(base / "multi-host.json")["root"]))
            receipt = base / "studio-active.json"
            if receipt.is_file():
                info["lastSessionStartup"] = package_status.startup_evidence(log, load(receipt))
    if info.get("identity"):
        info["identity"] = vars(info["identity"])
    return json.dumps(dict(info,profile=label(key),library=str(installed(base))),indent=2)

def require(key):
    if key == REFERENCE and not (directory(key)/"multi-host.json").is_file():
        raise ValueError("No runner configured. Open Settings > Runner profiles and compatibility, "
                         "choose Select runner folder, then Prepare modded game environment and Finish.")
    status=inspect(key)
    if status["error"] == "No modded game environment configured":
        raise ValueError("No modded game environment configured. Prepare the original game files, then open "
                         "Settings > Runner profiles and compatibility > Prepare modded game environment. "
                         "Advanced users may select an isolated copy with its own packs.rpf.")
    if status["error"]:
        raise ValueError(status["error"])
    return directory(key)

def update_host(key, replacement):
    """Switch only a bound profile's executable. Keep the upstream cache in place."""
    platform_support.require_windows_runner()
    from .reference_host import idle
    from .library import locked
    if key == REFERENCE:
        raise ValueError("The reference profile cannot be switched")
    path = directory(key) / "runner.json"
    replacement = Path(replacement).resolve(strict=True)
    with locked():
        cfg = load(path.parent / "multi-host.json")
        idle(cfg)
        before = load(path)
        old = executable(key).resolve(strict=True)
        if old == replacement:
            return
        if before.get("managedSourceSha256"):
            raise ValueError("Private players are bound to their installation. Select a new original folder instead.")
        if any(other != key and executable(other).resolve() == replacement
               for other in profiles() if other != REFERENCE):
            raise ValueError("This runner already has a profile. Select that profile instead.")
        def family(exe):
            fingerprint = digest(exe)
            policy = approval(exe, fingerprint)
            if policy:
                return policy["runner"].split("-")[0]
            return "vodka" if fingerprint == VODKA_NATIVE_HOST else None
        current = family(old)
        if current not in ("vodka", "pascalvodka", "lmb") or family(replacement) != current:
            raise ValueError("Choose an approved pair of the same family. Other families require a separate profile.")
        save(path, dict(before, executable=str(replacement), previousExecutable=str(old)))
        try:
            require(key)
        except BaseException:
            save(path, before)
            raise


def configure(key, title, *, shared_game_source=None, overlay_archive=None, session=None, session_view=None):
    """Bind an isolated test copy. Only a later explicit stage can write to it."""
    platform_support.require_windows_runner()
    from .startup import original
    from metadata_append import BASE_SHA
    info=inspect(key)
    if key==REFERENCE or not supports_startup(info) or info["missing"]:
        raise ValueError("Select a compatible runner with the verified VISE components")
    home=directory(key)
    config=home/"multi-host.json"
    if config.exists():
        raise ValueError("Profile already configured")
    title=Path(title).resolve(strict=True)
    if digest(title)!=TITLE:
        raise ValueError("Choose the supported title executable in the isolated copy")
    game_inputs = environment(HOME, layered=True) if info.get("layered_vfs") else environment(HOME)
    source_archive=Path(game_inputs["archive"]).resolve(strict=True)
    if session_view is not None:
        from .game_environment import destination_for, validate_session
        if (not info.get("original_vfs") or overlay_archive is not None or not shared_game_source
                or title.parent != source_archive.parent or session_view != destination_for(HOME, key, title.parent)):
            raise ValueError("Choose the verified game directory for this profile.")
        validate_session(title.parent, session_view)
        title = session_view/title.name
    if overlay_archive is not None:
        if not info.get("startup_archive_overlay") or shared_game_source is None or title.parent!=source_archive.parent:
            raise ValueError("Choose a verified startup overlay runner and its original game files")
        from .game_environment import destination_for,validate_overlay
        expected=destination_for(HOME,key,title.parent,overlay=True)/"packs.rpf"
        if Path(overlay_archive).resolve(strict=True)!=expected:
            raise ValueError("Private startup archive is outside the configured workspace")
        validate_overlay(title.parent,expected.parent)
        pack=isolated_archive(expected,source_archive)
    else:
        pack=isolated_archive(title.parent/"packs.rpf",source_archive)
    if archive_in_use(pack,key):
        raise ValueError("This modded game environment is already assigned to another runner")
    original({"archive":str(pack)})
    from .package_storage import runtime_data
    base=runtime_data(home).parent/"session"
    if session is not None:
        if overlay_archive is None or session.resolve(strict=True) != base:
            raise ValueError("The existing runner session cannot be reused")
        base=session.resolve(strict=True)
    provider=PROVIDER
    if (base/provider).resolve()!=base/provider or not (base/provider).is_relative_to(base/"data"):
        raise ValueError("Unsafe mount path")
    for path in (base/"logs",base/"cache",(base/provider).parent):
        path.mkdir(parents=True,exist_ok=True)
    direct = info.get("original_vfs")
    if direct and not shared_game_source:
        raise ValueError("Use the protected game view for this original runner.")
    env={} if direct else dict(VISE_NOTIFY_ONLY="1",VISE_PRIVATE_EARLY_FRAGMENTS="1")
    env.update(LARP_CACHE_DIR=str(base/"cache"),LARP_DATA_DIR=str(base/"data"))
    cfg=dict(root=str(base),process=Path(info["path"]).name,privateArchive=str(pack),
             arguments=adapters.args(info.get("profile_id"), title),
             provider=provider,lastBody=BASE_SHA,environment=env)
    if shared_game_source is not None:
        source=Path(shared_game_source).resolve(strict=True)
        if source!=source_archive.parent:
            raise ValueError("Original game files do not match the prepared title")
        if overlay_archive is not None:
            cfg["archiveOverlay"]="startup-v1"
        elif session_view is None:
            from .game_environment import validate_view
            validate_view(source,title.parent)
        cfg["sharedGameSource"]=str(source)
    if direct:
        from .stock_player import SCOPE, LAYERED_SCOPE
        cfg["transport"] = LAYERED_SCOPE if info.get("layered_vfs") else SCOPE
    save(config,cfg)
