"""Materialize reviewed local player files outside a selected stock installation.

Stock executables retain ABI 0. Only isolated, verified copies can receive
a path-specific approval, with a separate scope for the original VFS route.
"""
import json
from pathlib import Path
import tempfile
import zipfile

from . import player, runner_adapters as adapters
from .local_pairing import RUNNER_PROFILES
from .runner_dependencies import MANIFEST, requirements
from .compatibility import HOSTS, PROFILES

# These digests bind the runtime inventory itself, including all shader hashes.
INVENTORIES = {
    "vodka-0.9.0": "031bafa6a82e93cca8a3c7c121554323a6925dc7fe8eaf742fddd8ed00a0c48b",
    "lmb-0.8.1": "99b2da8f1ff08ab49e36b0b7f89d92f0a6050f135dad85ad16d723fe30daa92b",
}


def identify(exe, fingerprint):
    name, abi = HOSTS.get(fingerprint, (None, None))
    if abi != 0:
        return adapters.match(exe, fingerprint) if abi is None else None
    target = PROFILES[name].profile_id if name in PROFILES else None
    if target in INVENTORIES:
        binary = RUNNER_PROFILES[target][1] + ".exe"
        if exe.name.lower() == binary or (target == "lmb-0.8.1" and exe.name.lower() == "larp-znver5.exe"):
            return target
        # A renamed stock program is eligible only with its original SHA-256
        # AND the complete authenticated inventory at this location.
        from . import stock_player
        if stock_player.eligible(target, fingerprint) and not stock_player.installation_issue(exe, target):
            return target
    return None


def prefer_standard(paths):
    """Treat the two reviewed LMB CPU variants in one bin folder as one installation."""
    standard = {p.parent for p in paths if p.name.lower() == "larp.exe"
                and identify(p, player.digest(p)) == "lmb-0.8.1"}
    return [p for p in paths if not (p.name.lower() == "larp-znver5.exe" and p.parent in standard
            and identify(p, player.digest(p)) == "lmb-0.8.1")]


def host_hash(target):
    return next(sha for sha, profile in player.HOSTS.items() if profile == target)


def archive(target):
    return player.OFFLINE / ("VehicleForge-" + target + "-player.zip")


def inventory(target, manifest):
    """Derive the only files the private host can receive from its pinned inventory."""
    revision, binary, _ = RUNNER_PROFILES[target]
    if not player.exact(manifest, INVENTORIES[target]):
        raise ValueError("The local support files failed verification. Restore the complete Studio folder.")
    spec = requirements(target, revision)
    doc = json.loads(manifest.read_bytes())
    shaders = doc["shaderSha256"]
    if (doc["revision"] != revision or doc["schema"] != 1 or
            doc["agilityPackage"] != spec["agilityPackage"] or set(shaders) != set(spec["shaderFiles"])):
        raise ValueError("This runner support pack belongs to a different revision.")
    files = {binary + ".exe": host_hash(target), MANIFEST: INVENTORIES[target]}
    files.update(("D3D12/" + n, sha) for n, sha in spec["agilityFiles"].items())
    files.update(("shader-replace/" + n, sha) for n, sha in shaders.items())
    return files


def _cancel(cancelled):
    if cancelled():
        raise InterruptedError("Setup cancelled. Your original installation is unchanged.")


def unpack(target, pack, folder, cancelled):
    """Read allowlisted names only. Stage and verify all bytes before publication."""
    player.regular(pack)
    if not pack.is_file():
        raise ValueError("This copy of Studio lacks local support for " + target +
                         ". This original version cannot load new vehicles at startup. Offline editing is available.")
    if pack.stat().st_size > 96 * 1024**2:
        raise ValueError("Unexpected local runner support pack size.")
    with zipfile.ZipFile(pack) as z:
        names = z.namelist()
        if (len(names) != len(set(names)) or MANIFEST not in names or
                z.getinfo(MANIFEST).file_size > 256 * 1024 or
                sum(item.file_size for item in z.infolist()) > 96 * 1024**2):
            raise ValueError("Invalid local runner support archive.")
        manifest = folder / MANIFEST
        with manifest.open("xb") as out:
            out.write(z.read(MANIFEST))
        files = inventory(target, manifest)
        if set(names) != files.keys():
            raise ValueError("Unexpected or missing files in the local runner support pack.")
        for name, expected in files.items():
            _cancel(cancelled)
            if name == MANIFEST:
                continue
            path = folder / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with z.open(name) as src, path.open("xb") as out:
                while chunk := src.read(1024 * 1024):
                    _cancel(cancelled)
                    out.write(chunk)
            if not player.exact(path, expected):
                raise ValueError("Restore the local runner support pack. Verification failed for " + name)


def installation(stock):
    if stock.parent.name.lower() == "bin":
        if stock.name.lower().startswith("larp"):
            return stock.parent.parent
        if stock.is_file() and stock.suffix.casefold() == ".exe":
            from .stock_player import PINS
            if any(family.startswith("lmb-") and player.exact(stock, pins[0]) for family, pins in PINS.items()):
                return stock.parent.parent
    return stock.parent


def check_location(stock):
    from . import runners
    root = installation(stock).resolve()
    if runners.HOME.resolve().is_relative_to(root):
        raise ValueError("Keep the Studio data folder outside the original runner installation.")


def check_workspace(stock, workspace):
    if workspace.resolve().is_relative_to(installation(stock).resolve()):
        raise ValueError("Choose a workspace outside the original runner installation.")


def check_source(stock, fingerprint):
    target = identify(stock, fingerprint)
    if not target or not player.exact(stock, fingerprint):
        raise ValueError("The original runner changed. Select the matching original folder again.")
    check_location(stock)
    return target


def folder_for(key):
    """Keep the sizable verified player inventory beside its active private session."""
    from . import runners
    from .package_storage import runtime_data
    return runtime_data(runners.directory(key)) / "Player"


def original_for(exe):
    """Recognize only a recorded profile owned by this Studio data root."""
    from .core import load
    from . import runners
    root = exe.parent.parent
    if exe.parent.name != "Player" or root.parent.parent.name not in ("Runners", "RunnerSessions"):
        return None
    if exe.parent != folder_for(root.parent.name):
        raise ValueError("This player belongs to another workspace. Select the original installation in Runner setup.")
    root = runners.directory(root.parent.name)
    data = load(root / "runner.json")
    if "managedSourceSha256" not in data:
        return None
    check_binding(root, data)
    if Path(data["executable"]) != exe:
        raise ValueError("Check the selected private player in Studio.")
    return Path(data["originalRunner"])


def check_binding(root, data):
    """Fail closed if an update changed either side of the stored binding."""
    stock = Path(data["originalRunner"])
    target = check_source(stock, data["managedSourceSha256"])
    exe = folder_for(root.parent.name) / stock.name
    if "layeredVfs" in data and (data["layeredVfs"] is not True or data.get("originalVfs") is not True):
        raise ValueError("Invalid original player mode. Choose a separate profile.")
    if data.get("originalVfs"):
        from . import stock_player
        if (data.get("sourceBuild") or Path(data["executable"]) != exe or
                not stock_player.eligible(target, data["managedSourceSha256"]) or
                not player.exact(exe, data["managedSourceSha256"])):
            raise ValueError("The original player binding changed. Check the selected installation.")
    elif data.get("sourceBuild"):
        from .source_player import matches
        if (Path(data["executable"]) != exe or not matches(exe, data["sourceBuild"], target)
                or not player.exact(exe, data["sourceBuild"])):
            raise ValueError("The local build changed. Check the original installation and rebuild.")
    elif (Path(data["executable"]) != exe or not player.exact(exe, host_hash(target)) or
          not player.exact(exe.parent / MANIFEST, INVENTORIES[target])):
        raise ValueError("The private player changed. Restore its verified files or select a clean installation.")
    return target


def _record_local_trust(binding, target):
    """Describe the exact user decision. Never use this label as an authorization."""
    binding.pop("localTrust", None)
    if (adapters.release(target) or {}).get("source") == adapters.UNVERIFIED:
        binding["localTrust"] = binding["managedSourceSha256"]


def prepare(key, stock, fingerprint, *, consent, progress, cancelled, source_build=None,
            component=None, original_vfs=False, layered=False):
    from .platform_support import require_windows_runner
    require_windows_runner()
    from .core import load, save
    from . import runners, library
    from .reference_host import idle
    import workspace_paths
    if not consent:
        raise PermissionError("Confirm the private player and VISE pairing first.")
    if not isinstance(layered, bool) or (layered and (
            original_vfs is not True or component is not None or source_build is not None)):
        raise ValueError("Layered VFS requires a separate original player profile.")
    target = check_source(stock, fingerprint)
    check_workspace(stock, workspace_paths.root(runners.HOME))
    root = runners.directory(key)
    record = root / "runner.json"
    player.regular(record)
    before = load(record)
    if before.get("nativeMod"):
        raise ValueError("Keep the native mod integration. Prepare a separate managed profile.")
    required = runners.required_layered(key, before)
    if "runtimePin" in before and before["runtimePin"] != player.LAYERED_PIN:
        raise ValueError("This profile is for a different Vise Forge version. Open the original runner again.")
    if required is not None and (original_vfs is not True or layered is not required):
        raise ValueError("This profile is bound to another VISE version. Choose a separate profile.")
    # A missing or relocated Player directory is not permission to change
    # a profile's original VISE selection, even when the host hash matches.
    bound = "managedSourceSha256" in before or "layeredVfs" in before or before.get("originalVfs")
    if bound and (before.get("layeredVfs", False) is not layered
                  or (layered and before.get("originalVfs") is not True)):
        raise ValueError("This profile uses another VISE version. Choose a separate profile.")
    selection = {"layered": True} if layered else {}
    folder = folder_for(key)
    config = root / "multi-host.json"
    previous = Path(before["executable"])
    if (original_vfs and layered and bound and previous != stock
            and before.get("managedSourceSha256") != fingerprint and not (source_build or component)):
        from .runner_update import apply
        return apply(key, stock, fingerprint, consent=consent, progress=progress, cancelled=cancelled)
    if (adapters.dynamic(target) or adapters.is_darner(target)) and not layered:
        raise ValueError("Choose Vise Forge for this original installation.")
    moved = (before.get("managedSourceSha256") == fingerprint and
             Path(before["originalRunner"]) == stock and
             (previous.parent != folder or not previous.exists()))
    if not moved and (previous != stock or "originalRunner" in before or config.exists()):
        raise ValueError("The selected profile changed. Select the original installation again.")
    old_config = player.digest(config) if config.is_file() else None
    player.regular(folder.parent)
    folder.parent.mkdir(parents=True, exist_ok=True)
    host = folder / stock.name
    if original_vfs:
        from . import stock_player
        if component or source_build or not stock_player.eligible(target, fingerprint):
            raise ValueError("Choose one supported original player.")
    if component is not None:
        from . import player_component
        if source_build is not None:
            raise ValueError("Choose only one player source.")
        receipt = player_component.prepare(stock, fingerprint, component, consent=consent,
                                           progress=progress, cancelled=cancelled)
        source_build = receipt["host"]
    sha = fingerprint if original_vfs else source_build or host_hash(target)
    built = target if source_build else None
    if built:
        from . import source_player
        source_player.cached(target, sha)
    progress("Checking the original installation and private player…")
    _cancel(cancelled)
    player.regular(folder)
    if not host.is_file():
        progress("Verifying local support files for " + target + "…")
        with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".prepare-") as tmp:
            stage = Path(tmp) / "Player"
            stage.mkdir()
            try:
                if original_vfs:
                    stock_player.materialize(stock, target, stage, progress, cancelled, **selection)
                elif built:
                    source_player.copy_build(target, sha, stage, cancelled)
                else:
                    unpack(target, archive(target), stage, cancelled)
            except zipfile.BadZipFile as exc:
                raise ValueError("Damaged player support archive. Restore the complete Studio folder.") from exc
            if not original_vfs:
                player.inspect_host(stage / host.name, sha, built=built)
            _cancel(cancelled)
            with library.locked():
                idle({"process": host.name})
                check_source(stock, fingerprint)
                if host.exists() or load(record) != before or folder != folder_for(key):
                    raise ValueError("Profile changed during setup. Select the folder again.")
                backup = None
                if folder.exists():
                    # Preserve a partial deployment as a sibling. Never replace
                    # an unknown binary or move user data into a live player.
                    import uuid
                    player.regular(folder)
                    if not folder.is_dir():
                        raise ValueError("Choose a clean player folder.")
                    backup = folder.with_name("Player.incomplete-" + uuid.uuid4().hex)
                    folder.rename(backup)
                try:
                    stage.rename(folder)
                except BaseException:
                    if backup:
                        backup.rename(folder)
                    raise
    # A previous interrupted setup may have placed the verified host but never
    # authorized it. Recheck it and use the exact same activation gate on retry.
    updated = dict(before, executable=str(host), originalRunner=str(stock),
                   managedSourceSha256=fingerprint)
    if original_vfs:
        updated["originalVfs"] = True
        if layered:
            updated["layeredVfs"] = True
    elif built:
        updated["sourceBuild"] = sha
    check_binding(root, updated)
    if original_vfs:
        idle({"process": host.name})
        _cancel(cancelled)
        stock_player.authorize(host, target, consent=consent, **selection)
        _record_local_trust(updated, target)
    else:
        player.activate(host, sha, consent=True, progress=progress, cancelled=cancelled, source=stock.parent, built=built)
    with library.locked():
        _cancel(cancelled)
        player.regular(record)
        if (load(record) != before or folder != folder_for(key) or
                (player.digest(config) if config.exists() else None) != old_config):
            raise ValueError("Profile changed during setup. Select the folder again.")
        check_binding(root, updated)
        if original_vfs:
            stock_player.verify(host, target, **selection)
            authorized = stock_player.approved(host, target, **selection)
        else:
            player.inspect_host(host, sha, built=built)
            authorized = player.approval(host, sha)
        components = stock_player.FORGE_0910 if layered else player.UPSTREAM_097
        runtime = adapters.component_root(folder, target)
        if not authorized or not all(player.exact(runtime / name, digest) for name, digest in components.items()):
            raise ValueError("Private player verification failed. Check the original installation and retry.")
        # A session binds absolute archive and provider paths. Never launch
        # through a previous workspace after acknowledging a new player.
        if old_config:
            import uuid
            player.regular(config)
            backup = root / ("multi-host.before-workspace-" + uuid.uuid4().hex + ".json")
            config.rename(backup)
        try:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                pending = Path(tmp) / "runner.json"
                save(pending, updated)
                pending.replace(record)
        except BaseException:
            if old_config:
                backup.rename(config)
            raise
