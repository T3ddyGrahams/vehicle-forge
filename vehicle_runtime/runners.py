"""Private, local runner profiles. No executable is launched during discovery."""
import hashlib, os, json
import re
from pathlib import Path
from reference_data import environment
from project import HOME, load, save, digest
from . import platform_support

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
            if archive.samefile(load(path)["privateArchive"]):
                return True
        except FileNotFoundError:
            continue
    return False

from .compatibility import (
    BUILD, TITLE, HOSTS, COMPONENTS, PROFILES, VODKA_NATIVE_HOST, VODKA_NATIVE_PAIR,
)
from .local_pairing import approval, RUNNER_PROFILES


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
    return pair, differences(pair)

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


def target_error(target, info):
    """Build intent never supplies identity or authorizes a path."""
    if not target:
        return ""
    verified = info.get("profile_id")
    if not verified:
        return (f"{target} selected. No verified runner identity at this path. "
                "Select the original approved executable in evaluation-pair or verified-pair, "
                "or use Prepare source for this target and approve the exact ABI-1 pair.")
    if target != verified:
        return (f"Selected {target}, but this executable is {verified}. "
                "Choose a matching installation or explicitly use the detected version.")
    if not info.get("abi"):
        return f"{target} needs the ABI-1 integration. Choose a prepared build or use Prepare source."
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
    return Path(load(root/"runner.json")["executable"])

def label(key):
    if key==REFERENCE:return "LARP City"
    return load(directory(key)/"runner.json").get("label",key[:8])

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
        candidates = []
        for f in path.glob("*.exe"):
            fingerprint = digest(f)
            if fingerprint in HOSTS or approval(f, fingerprint):
                candidates.append(f)
        if len(candidates)!=1:raise ValueError("Choose one recognized runner directory or select the executable directly")
        path=candidates[0]
    if path.suffix.lower()!=".exe" or not path.is_file():
        raise ValueError("Select the runner executable")
    for key in profiles():
        if (directory(key)/"multi-host.json").exists() or key!=REFERENCE:
            if executable(key).resolve()==path:
                return key
    key=hashlib.sha256(str(path).casefold().encode()).hexdigest()[:24]
    root=directory(key)
    # A same-family upgrade keeps the profile ID of the previous executable.
    while (root/"runner.json").exists():
        key=hashlib.sha256((key+str(path).casefold()).encode()).hexdigest()[:24]
        root=directory(key)
    root.mkdir(parents=True,exist_ok=True)
    if (root/"inactive.json").exists():
        (root/"inactive.json").replace(root/"runner.json")
    else:
        save(root/"runner.json",dict(version=1,executable=str(path)))
    return key

def detect(*, auto_select=True):
    if not platform_support.IS_WINDOWS:
        return
    candidates=[Path.home()/"Downloads/VODKA/vodka.exe", HOME/"Vodka072/bin/vodka.exe"]
    if os.getenv("APPDATA"):
        try:
            cfg=load(platform_support.roaming_app_data()/"app.skuza.vodka/launcher-config.json")
            from .launcher_link import original
            configured=original(Path(cfg["paths"]["larpExe"]))
            if configured.is_absolute() and not str(configured).startswith(chr(92)*2):
                candidates.append(configured)
        except (OSError,ValueError,TypeError,KeyError):
            pass
    import workspace_paths
    roots = [HOME/"RunnerBuilds", HOME.parent/"Vodka", HOME.parent/"PascalVodka"]
    try:
        extra = workspace_paths.root(HOME)/"RunnerBuilds"
        if extra not in roots:
            roots.append(extra)
    except (OSError,ValueError):
        pass  # Existing profiles must remain selectable with an offline workspace.
    for folder in roots:
        try:
            for pattern in ("*/evaluation-pair/vodka.exe", "*/verified-pair/vodka.exe",
                            "*/evaluation-pair/larp.exe", "*/verified-pair/larp.exe",
                            "*/bin/larp.exe", "bin/larp.exe", "*/vodka.exe", "vodka.exe"):
                candidates.extend(folder.glob(pattern))
        except OSError:
            continue
    for path in dict.fromkeys(candidates):
        try:
            if not path.is_file() or path.suffix.lower()!=".exe":
                continue
            resolved = path.resolve()
            if str(resolved).startswith(chr(92)*2):
                continue
            key=hashlib.sha256(str(resolved).casefold().encode()).hexdigest()[:24]
            if not (directory(key)/"inactive.json").exists():
                add(resolved)
        except (OSError, ValueError, KeyError):
            continue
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
    fingerprint=digest(path)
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
    recognized=fingerprint in HOSTS or local is not None
    # Resolve once from trusted evidence, independently of display names and file version metadata.
    profile_id = spec.profile_id if spec else local["runner"] if local else None
    pair,missing=component_pair(fingerprint,{name:path.parent/name for name in COMPONENTS},path)
    config=root/"multi-host.json"
    game="unconfigured"
    error=""
    if not abi:
        error="No verified synchronous startup adapter for this executable"
    elif missing:
        error="Missing or incompatible components: "+", ".join(missing)
    elif not config.exists():
        error="No modded game environment configured"
    try:
        if config.exists():
            cfg=load(config)
            base=Path(cfg["root"]).resolve(strict=True)
            args=cfg["arguments"]
            bin_dir = base/"bin" if key==REFERENCE else path.parent
            if not (bin_dir/cfg["process"]).samefile(path) or cfg["process"]!=path.name:
                raise ValueError("Profile executable mismatch")
            if args[:1]!=["run"] or len(args)<2:
                raise ValueError("Unsupported game invocation")
            title=Path(args[1]).resolve(strict=True)
            game=BUILD if digest(title)==TITLE else "unknown"
            if game!=BUILD:
                error="Unknown game executable. Startup disabled"
            overlay=cfg.get("archiveOverlay")
            if overlay is not None and (overlay!="startup-v1" or not local or local.get("startupArchiveOverlay")!=1):
                raise ValueError("The approved runner does not support private startup archive redirection")
            if not overlay and title.parent!=Path(cfg["privateArchive"]).resolve().parent:
                error="Title and private archive directories differ"
            if key!=REFERENCE:
                archive=isolated_archive(cfg["privateArchive"],environment(HOME)["archive"])
                if cfg.get("sharedGameSource"):
                    source=Path(cfg["sharedGameSource"]).resolve(strict=True)
                    if source!=Path(environment(HOME)["archive"]).resolve().parent:
                        raise ValueError("The modded game environment belongs to different original game files")
                    from .game_environment import validate_view,validate_overlay
                    if overlay:
                        if title.parent!=source:
                            raise ValueError("Overlay profile must launch the verified original title")
                        from workspace_paths import state
                        roots=[HOME,*map(Path,state(HOME)["locations"].values())]
                        expected={p/"GameEnvironments"/(key+"-overlay") for p in roots}
                        if archive.parent not in expected:
                            raise ValueError("Private startup archive is outside a registered workspace")
                        validate_overlay(source,archive.parent)
                    else:
                        validate_view(source,title.parent)
                elif overlay:
                    raise ValueError("Missing protected original GameData binding")
                from workspace_paths import state
                locations=state(HOME)["locations"].values()
                allowed={root.parent/"session",*(Path(p)/"RunnerSessions"/key/"session" for p in locations)}
                if base not in allowed or archive_in_use(archive,key):
                    error="A separate modded game environment and runner session are required"
                if args!=["run",str(title),"--execute","--","-skipToIIS"]:
                    error="Unexpected title invocation"
                if cfg["provider"]!=PROVIDER or (base/cfg["provider"]).resolve()!=base/cfg["provider"]:
                    error="Unsafe provider directory"
                for field,folder in (("LARP_DATA_DIR","data"),("LARP_CACHE_DIR","cache")):
                    if Path(cfg["environment"][field]).resolve()!=base/folder:
                        error="Profile data and cache must be isolated"
            if not cfg["environment"].get("VISE_NOTIFY_ONLY"):
                error="Startup bridge disabled"
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        if not display:
            raise
        if game == "unconfigured":
            game = "unavailable"
        error = str(exc) or "Invalid isolated game profile"
    # Display can report runtime dependencies independently of other blockers.
    # Only the existing ABI/title/profile success path can affect launch readiness.
    dependency_status = "not-checked"
    runtime_missing = []
    runtime_recovery = ""
    if not error or display:
        from .runner_dependencies import requirements, runtime_errors, recovery_message
        runner = profile_id if profile_id != "larp-city" else None
        if runner:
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
                                    ". Check the runner build and restore its runtime profile (docs/BUILD.md).")
            if runtime_recovery and not error:
                error = runtime_recovery
        elif recognized:
            dependency_status = "no-profile"
    pairing_status = "not-authorized" if not abi else "mismatch" if missing else "verified"
    return dict(name="LARP City" if name=="Series-X reference" else name,abi=abi,game=game,path=str(path),missing=missing,error=error,
        profile_id=profile_id, startup_archive_overlay=bool(local and local.get("startupArchiveOverlay")==1),
        recognized=recognized,pairing_status=pairing_status,
        dependency_status=dependency_status,runtime_missing=runtime_missing,runtime_recovery=runtime_recovery,
        sha256=fingerprint,version=spec.version if spec else RUNNER_PROFILES[local["runner"]][2] if local else "unknown",
        capabilities=list(spec.capabilities) if spec else ["profile", "package-v1", "startup-v1"] if local else [],
        packages=list(spec.packages) if spec else [1] if local else [],
        limitations=spec.limitations if spec else "Local native evaluation only" if local else "Unreviewed executable",
        runtime="missing or incompatible" if "plugins/vehicle_runtime.asi" in missing else pair.get("plugins/vehicle_runtime.asi","")[:12],
        vise="missing or incompatible" if any("vise" in f or "xinput" in f for f in missing) else pair.get("vise_core.dll","")[:12])

def diagnostics(key):
    from .package_storage import installed
    info=inspect(key, display=True)
    return json.dumps(dict(info,profile=label(key),library=str(installed(directory(key)))),indent=2)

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


def configure(key, title, *, shared_game_source=None, overlay_archive=None, session=None):
    """Bind an isolated test copy. Only a later explicit stage can write to it."""
    platform_support.require_windows_runner()
    from .startup import original
    from metadata_append import BASE_SHA
    info=inspect(key)
    if key==REFERENCE or not info["abi"] or info["missing"]:
        raise ValueError("Select an experimental adapter with the verified VISE components")
    home=directory(key)
    config=home/"multi-host.json"
    if config.exists():
        raise ValueError("Profile already configured")
    title=Path(title).resolve(strict=True)
    if digest(title)!=TITLE:
        raise ValueError("Choose the supported title executable in the isolated copy")
    source_archive=Path(environment(HOME)["archive"]).resolve(strict=True)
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
        from workspace_paths import state
        roots=state(HOME)["locations"].values()
        allowed={home.parent/"session",*(Path(p)/"RunnerSessions"/key/"session" for p in roots)}
        if overlay_archive is None or session.resolve(strict=True) not in allowed:
            raise ValueError("The existing runner session cannot be reused")
        base=session.resolve(strict=True)
    provider=PROVIDER
    if (base/provider).resolve()!=base/provider or not (base/provider).is_relative_to(base/"data"):
        raise ValueError("Unsafe mount path")
    for path in (base/"logs",base/"cache",(base/provider).parent):
        path.mkdir(parents=True,exist_ok=True)
    env=dict(VISE_NOTIFY_ONLY="1",VISE_PRIVATE_EARLY_FRAGMENTS="1")
    env.update(LARP_CACHE_DIR=str(base/"cache"),LARP_DATA_DIR=str(base/"data"))
    cfg=dict(root=str(base),process=Path(info["path"]).name,privateArchive=str(pack),
             arguments=["run",str(title),"--execute","--","-skipToIIS"],
             provider=provider,lastBody=BASE_SHA,environment=env)
    if shared_game_source is not None:
        source=Path(shared_game_source).resolve(strict=True)
        if source!=Path(environment(HOME)["archive"]).resolve().parent:
            raise ValueError("Original game files do not match the prepared title")
        if overlay_archive is not None:
            cfg["archiveOverlay"]="startup-v1"
        else:
            from .game_environment import validate_view
            validate_view(source,title.parent)
        cfg["sharedGameSource"]=str(source)
    save(config,cfg)
