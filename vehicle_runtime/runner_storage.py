"""Reuse a verified launcher profile while keeping Forge startup resources isolated."""
import os
from pathlib import Path
import tempfile
import shutil
from contextlib import ExitStack

from .core import digest, load, save
from .library import ordinary_path
from . import platform_support, runners
from .package_storage import scan, copy_verified


def identity(executable):
    checksum = digest(executable)
    name, _ = runners.HOSTS.get(checksum, (None, 0))
    spec = runners.PROFILES.get(name)
    if spec:
        return spec.profile_id
    from .runner_adapters import match
    reviewed = match(executable, checksum)
    if reviewed:
        return reviewed
    local = runners.approval(executable, checksum)
    return local["runner"] if local else None


def game_folder(value):
    """Normalize a launcher hint, never a relative path against Studio's working directory."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, (str, Path)):
        path = Path(value)
        if path.is_absolute() and ".." not in path.parts:
            if path.suffix.lower() == ".exe" and path.is_file():
                path = path.parent
            if path.is_dir():
                return path.resolve(strict=True)
    raise ValueError("Reconnect the original game drive and select Original game files in Runner setup.")


def lmb_profile(stock):
    """Current and portable LMB formats. The launcher can save settings before choosing a title."""
    import tomllib
    from .managed_player import installation
    path = installation(stock) / "lmb.toml"
    config = {}
    if os.path.lexists(path):
        ordinary_path(path)
        message = "Open LARP More Better, save its launcher settings again and retry Play."
        if not path.is_file() or path.stat().st_size > 4 * 1024**2:
            raise ValueError(message)
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise ValueError(message) from exc
        if any(not isinstance(config.get(k, {}), dict) for k in ("meta", "graphics", "overrides")):
            raise ValueError(message)
    declared = game_folder(config.get("meta", {}).get("game_dir"))
    hint = path.with_name("game-dir.txt")
    if declared is None and os.path.lexists(hint):
        ordinary_path(hint)
        if not hint.is_file() or hint.stat().st_size > 8192:
            raise ValueError("Select the original game in the LMB launcher and retry Play.")
        declared = game_folder(hint.read_text(encoding="utf-8-sig").strip())
    return path, config, declared


def lmb_storage(stock, original_game, *, private=False):
    if not platform_support.IS_WINDOWS:
        return None
    import re
    path, config, declared = lmb_profile(stock)
    root = path.parent
    if not path.is_file():
        return None
    # runners.require validated the original archive, title, private view and
    # invocation. The launcher's optional hint cannot replace that binding.
    game = game_folder(original_game)
    if game is None or (declared is not None and declared != game):
        raise ValueError("Select the same original game in LARP More Better and Runner setup before Play.")
    if declared is None and not private:
        # Legacy shared installs must not publish into an unbound launcher.
        return None
    meta = config.get("meta", {})
    overrides = config.get("overrides", {})
    data = Path(overrides.get("LARP_DATA_DIR") or root / "data")
    cache = meta.get("cache_dir") or overrides.get("LARP_CACHE_DIR")
    if not cache:
        slot = meta.get("cache_slot", "")
        if slot and not re.fullmatch(r"[a-zA-Z0-9_-]+", slot):
            raise ValueError("Invalid LARP More Better cache slot")
        cache = Path(os.environ["LOCALAPPDATA"]) / "larp-more-better" / ("cache-" + (slot or "v07"))
    cache = Path(cache)
    for folder in (data, cache):
        # On a fresh portable installation the launcher may not have made
        # its default folders yet. Never create them on its behalf.
        fresh = private and ((folder == data and not overrides.get("LARP_DATA_DIR")) or
                             (folder == cache and not meta.get("cache_dir") and not overrides.get("LARP_CACHE_DIR")))
        if not folder.is_absolute() or not (folder.is_dir() or (fresh and not folder.exists())):
            raise ValueError("Reconnect LARP More Better data and cache storage.")
        if folder.is_dir():
            ordinary_path(folder)
        if folder.resolve().is_relative_to(game.resolve()) or game.resolve().is_relative_to(folder.resolve()):
            raise ValueError("Keep LARP More Better data outside GameData.")
    graphics = config.get("graphics", {})
    launch = dict(console=meta.get("console", "series-x"),
                  streamBudget=graphics.get("stream_budget"), cardBudget=graphics.get("card_budget"))
    return stock, cache, data, {"lmbConfig": str(path), "launch": launch}


def launcher_storage(executable, original_game, *, fresh=False):
    """Use launcher paths only when its executable and game match verified inputs."""
    if not platform_support.IS_WINDOWS or not os.environ.get("APPDATA"):
        return None
    try:
        from .launcher_link import config_path, stock_path
        target = identity(executable)
        if target and target.startswith("lmb-"):
            stock = stock_path(executable)
            if not stock:
                return None
            return lmb_storage(stock, original_game)
        config = load(config_path(executable))
        paths = config["paths"]
        launcher = Path(paths["larpExe"])
        if not launcher.is_absolute():
            return None
        ordinary_path(launcher)
        from .launcher_link import original
        launcher = original(launcher)
        ordinary_path(launcher)
        if not target or target != identity(launcher):
            return None
        original_game = game_folder(original_game)
        declared = game_folder(paths.get("gameDir"))
        if original_game is None or (declared != original_game and not (fresh and declared is None)):
            return None
        cache = Path(paths["cacheDir"])
        data = Path(paths["dataDir"])
        for path in (cache, data):
            if not path.is_absolute():
                return None
            if ".." in path.parts or path.is_relative_to(original_game) or original_game.is_relative_to(path):
                return None
            if fresh and not path.exists() and path.parent.is_dir():
                ordinary_path(path, missing=True)
                continue
            ordinary_path(path)
            if not path.is_dir():
                return None
        return launcher, cache, data, config
    except (OSError, ValueError, TypeError, KeyError):
        return None


def inventory(folder):
    if not folder.exists():
        return {}
    return {rel.as_posix():digest(path) for path,rel,info in scan(folder,Path()) if info is not None}


def check_previous_saves(private, data, marker):
    title = Path(runners.PROVIDER).parts[1]
    ordinary_path(marker, missing=True)
    local = inventory(private/title/"saves")
    if not local:
        return local
    current = inventory(data/title/"saves")
    if marker.is_file():
        previous = load(marker)
        if previous == {"data":str(data),"privateSaves":local}:
            return local  # The old private copy is unchanged since switching to the shared saves.
    if any(current.get(name) != checksum for name,checksum in local.items()):
        raise ValueError("Studio and the launcher contain different savegames. Back up both save folders and reconcile them with the launcher's save manager before continuing.")
    return local


OWNER = ".vehicleforge-provider.json"


def publish_provider(source, destination):
    """Publish only Forge's managed provider namespace in the canonical data directory."""
    platform_support.require_windows_runner()
    expected = inventory(source)
    if not expected or OWNER in expected:
        raise ValueError("Invalid private startup provider")
    # Create only the path beneath the validated launcher data directory.
    for folder in reversed((destination.parent,*destination.parent.parents)):
        ordinary_path(folder, missing=True)
        if not folder.exists():
            folder.mkdir()
    ordinary_path(destination, missing=True)
    if destination.exists():
        actual = inventory(destination)
        owner = destination/OWNER
        if not owner.is_file():
            raise ValueError("Existing Vise add-on provider belongs to another installation. Back it up and remove that provider before launching through Studio.")
        actual.pop(OWNER)
        if load(owner) != {"schema":1,"files":actual}:
            raise ValueError("Existing Vise add-on provider has changed. Back it up before replacing it.")
        if actual == expected:
            return
    temp = Path(tempfile.mkdtemp(prefix=".forge-provider-",dir=destination.parent))
    pending, backup = temp/"incoming", temp/"previous"
    committed = False
    try:
        for path,rel,info in scan(source,Path()):
            target = pending/rel
            if info is None:
                target.mkdir()
            else:
                copy_verified(path,target)
        if inventory(pending) != expected:
            raise ValueError("Startup provider verification failed")
        save(pending/OWNER,{"schema":1,"files":expected})
        with ExitStack() as transaction:
            if destination.exists():
                def restore():
                    if backup.exists():
                        backup.rename(destination)
                transaction.callback(restore)
                destination.rename(backup)
            def undo():
                if not pending.exists() and destination.exists():
                    destination.rename(pending)
            transaction.callback(undo)
            pending.rename(destination)
            transaction.pop_all()
            committed = True
    finally:
        if committed or not backup.exists():
            # Keep the original managed provider if rollback itself could not finish.
            shutil.rmtree(temp,ignore_errors=True)


def apply_launcher_settings(config, env, launcher):
    """Map verified launcher presentation options; keep startup and plugin policies separate."""
    if "lmbConfig" in config:
        env["LARP_CONFIG"] = config["lmbConfig"]
        apply_runtime_paths(config, env, launcher)
        return
    from .launch_preferences import apply_vodka
    apply_vodka(config.get("launch", {}), env)
    for key,name in (("bindings","LARP_MNK_BINDINGS"),("shaderReplace","LARP_SHADER_REPLACE")):
        path = Path(config["paths"].get(key) or ".")
        if path.is_absolute() and path.exists():
            ordinary_path(path)
            env[name] = str(path)
    apply_runtime_paths(config, env, launcher)


def apply_runtime_paths(config, env, launcher):
    # The prepared bridge may live in a different folder from the stock executable.
    # Reuse the stock installation's optional renderer and input dependencies.
    for name,folder,file in (("LARP_DLSS_PATH","dlss","nvngx_dlss.dll"),
                             ("LARP_FSR_PATH","fsr","amd_fidelityfx_loader_dx12.dll"),
                             ("LARP_XESS_PATH","xess","libxess.dll"),
                             ("LARP_STREAMLINE_DIR","streamline","sl.interposer.dll"),
                             ("LARP_SDL_PATH","","SDL3.dll")):
        path = launcher.parent/folder
        if (path/file).is_file():
            ordinary_path(path/file)
            env.setdefault(name,str(path))
    replacement = launcher.parent/"shader-replace"
    if "lmbConfig" not in config and replacement.is_dir():
        ordinary_path(replacement)
        env.setdefault("LARP_SHADER_REPLACE",str(replacement))


def lmb_input_library(stock, env):
    dll = stock.with_name("SDL3.dll")
    if dll.is_file():
        ordinary_path(dll)
        if digest(dll) == "66844f10251cc1c10619ed5d8e4e3224f564900ee6d69ba87d63de782addae40":
            env.setdefault("LARP_SDL_PATH", str(stock.parent))


def startup_options(profile, env):
    if profile and profile.startswith("lmb-"):
        # NativeProbe1021 validates the original critical section entry. LMB's
        # default spin fix and optional sync recomp both replace that entry.
        env["LARP_TTAS_SPINFIX"] = "0"
        env["LARP_RECOMP_SYNC"] = "0"
        env.pop("LARP_TUPDATE_JOB_TRACE", None)


def seed_private_saves(data, private):
    """One verified copy, never merge or replace either user's save set."""
    title = Path(runners.PROVIDER).parts[1]
    source = data / title / "saves"
    dest = private / title / "saves"
    if not source.is_dir():
        return
    ordinary_path(source)
    ordinary_path(dest.parent, missing=True)
    if dest.exists():
        ordinary_path(dest)
        return
    if dest.resolve().is_relative_to(source.resolve()):
        raise ValueError("Keep the private session separate from original savegames.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "saves"
        for path, rel, info in scan(source, Path()):
            if info is None:
                (stage / rel).mkdir()
            else:
                copy_verified(path, stage / rel)
        if inventory(stage) != inventory(source):
            raise ValueError("Save files changed while preparing the private session. Close the game and retry.")
        stage.rename(dest)


def private_storage(executable, source, game, env, idle, external, play_options):
    """Read settings from this installation. Keep every provider and save write private."""
    from .managed_player import installation
    root = installation(source).resolve()
    private = Path(env["LARP_DATA_DIR"])
    for path in (private, Path(env["LARP_CACHE_DIR"])):
        ordinary_path(path)
        if path.resolve().is_relative_to(root) or root.is_relative_to(path.resolve()):
            raise ValueError("Move the Forge session outside the original runner installation.")
    idle({"process": source.name})
    from . import runner_adapters as adapters
    target = identity(source)
    if adapters.is_darner(target) or (not target and source.name.lower() == "darner.exe"):
        return  # The private native child uses Darner folders, never launcher overrides.
    if adapters.portable(target) or adapters.direct_title(target):
        # Never apply another product's launcher settings to an unfamiliar fork.
        # runtime_paths maps the validated private data/cache paths at launch.
        return
    lmb = target.startswith("lmb-") if target else source.name.lower().startswith("larp")
    if lmb:
        lmb_input_library(source, env)
        storage = lmb_storage(source, game, private=True)
    else:
        storage = launcher_storage(executable, game, fresh=True)
    if storage and storage[0] == source:
        _, cache, data, config = storage
        from .launch_preferences import options, sync_settings
        if not external and play_options is not None:
            play_options.extend(options(config))
        if lmb:
            # LMB migrates its TOML during startup. Pass only our own copy.
            import tomllib
            isolated = private.parent / "lmb.toml"
            sync_settings(Path(config["lmbConfig"]), isolated)
            overrides = tomllib.loads(isolated.read_text(encoding="utf-8-sig")).get("overrides", {})
            reserved = {"LARP_CONFIG", "LARP_GAME_DIR", "LARP_DATA_DIR", "LARP_CACHE_DIR", "LARP_MODS_DIR",
                        "LARP_NO_MODS", "LARP_TTAS_SPINFIX", "LARP_RECOMP_SYNC",
                        "LARP_TUPDATE_JOB_TRACE", "LARP_SDL_PATH", "LARP_SHADER_REPLACE",
                        "LARP_PIPELINE_CACHE_DIR", "LOCALAPPDATA", "APPDATA", "PATH"}
            if any(k.upper() in reserved or k.upper().startswith(("VISE_", "VEHICLE_")) for k in overrides):
                raise ValueError("Check LMB advanced overrides. Remove conflicting storage, plugin or startup overrides before Play.")
            config = dict(config, lmbConfig=str(isolated))
            env["LARP_CONFIG"] = str(isolated)
        title = Path(runners.PROVIDER).parts[1]
        sync_settings(data / title / "settings.ini", private / title / "settings.ini")
        seed_private_saves(data, private)
        if cache.is_dir() and not (cache.resolve().is_relative_to(root) or root.is_relative_to(cache.resolve())):
            env["LARP_CACHE_DIR"] = str(cache)
        if external:
            apply_runtime_paths(config, env, source)
        else:
            apply_launcher_settings(config, env, source)
    if not lmb:
        # The original host's shader list differs from the verified ABI build.
        env["LARP_SHADER_REPLACE"] = str(executable.parent / "shader-replace")
    print("Using private saves and add-on data. Original installation is read only.", flush=True)


def reuse(executable, original_game, env, idle, provider, *, external=False, play_options=None):
    platform_support.require_windows_runner()
    private = Path(env["LARP_DATA_DIR"])
    marker = private.parent/"shared-player-data.json"
    ordinary_path(marker, missing=True)
    from .managed_player import original_for
    managed = original_for(executable)
    if managed:
        private_storage(executable, managed, original_game, env, idle, external, play_options)
        return provider
    from .launcher_link import stock_path
    source = stock_path(executable)
    if source and identity(source).startswith("lmb-"):
        storage = lmb_storage(source, original_game)
        # Fresh portable installs have no lmb.toml yet. Their controller
        # library is still beside the verified stock host, not the ABI build.
        if storage is None:
            lmb_input_library(source, env)
    else:
        storage = launcher_storage(executable, original_game)
    if storage is None:
        if marker.exists():
            raise ValueError("The matching launcher data is unavailable. Reconnect its storage or restore the matching executable and game paths in the launcher before starting Studio's game.")
        return provider
    launcher, cache, data, config = storage
    idle({"process": launcher.name})
    if private == data:
        raise ValueError("Runner session must retain a separate Forge startup snapshot")
    local = check_previous_saves(private,data,marker)
    shared_provider = data.joinpath(*Path(runners.PROVIDER).parts[1:])
    publish_provider(provider,shared_provider)
    save(marker,{"data":str(data),"privateSaves":local})
    env["LARP_DATA_DIR"] = str(data)
    env["LARP_CACHE_DIR"] = str(cache)
    if external:
        # Keep explicit launcher values, including disabled options. Only
        # supply missing runtime library paths and verified storage.
        apply_runtime_paths(config, env, launcher)
    else:
        if play_options is not None:
            from .launch_preferences import options
            play_options.extend(options(config))
        apply_launcher_settings(config,env,launcher)
    print("Using existing launcher saves, settings and cache. Forge startup snapshot remains private.",flush=True)
    return shared_provider
