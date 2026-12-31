# SPDX-License-Identifier: GPL-3.0-only
"""Inspect in-place original runner updates. Only managed players are replaced here."""
from contextlib import ExitStack
from pathlib import Path
import tempfile

from . import library, managed_player, player, runner_adapters, runners, stock_player, stock_vfs
from .core import load, save
from .package_storage import copy_verified, ordinary_path


def _record(key):
    if not key or key == runners.REFERENCE:
        return {}
    file = runners.directory(key) / "runner.json"
    player.regular(file)
    return load(file)


def changed_source(key):
    """Return only the bound original, never a sibling found by scanning."""
    return _changed_source(_record(key))


def _changed_source(data):
    if data.get("nativeMod") is True:
        target = data.get("runner")
        if (data.get("layeredVfs") is not True or data.get("managedOnly")
                or any(k in data for k in ("originalVfs", "managedSourceSha256", "alternateOf",
                                          "requiredLayered", "sourceBuild"))
                or not isinstance(target, str) or not runner_adapters.adapter(target)
                or not all(isinstance(data.get(k), str) and data[k] for k in ("executable", "mods", "hostSha256"))):
            return None
        source = Path(data["executable"])
        if (not source.is_absolute() or source.drive.startswith("\\\\") or ".." in source.parts
                or source.suffix.casefold() != ".exe" or str(source) != data["executable"]):
            return None
        try:
            ordinary_path(source)
        except FileNotFoundError:
            return None  # Moves are a separate operation with a separate review.
        player.regular(source)
        if not source.is_file():
            return None
        # The inventory includes the executable and all required companion files.
        # A companion-only change must never establish a new trust baseline.
        if not stock_player.eligible(target, data["hostSha256"]) or stock_player.installation_issue(source, target):
            return source
        return None
    if (not data.get("originalVfs") or not data.get("layeredVfs") or not data.get("managedSourceSha256")
            or any(field in data for field in ("alternateOf", "requiredLayered", "sourceBuild"))
            or data.get("runtimePin", player.LAYERED_PIN) != player.LAYERED_PIN):
        return None
    source = Path(data["originalRunner"])
    if not source.is_absolute() or not source.is_file():
        return None
    player.regular(source)
    if not player.exact(source, data["managedSourceSha256"]):
        return source
    return None


def _native_binding(base, data, source):
    """Require the previously approved installation, even after its program changed."""
    from . import mod_service, mod_target, mod_transaction
    roots = mod_target.locations(source, data["runner"])
    if not roots or str(roots[0]) != data["mods"] or not mod_service._stream_ready():
        raise ValueError("Check the original mod location and loader in Runner setup.")
    config = base / "multi-host.json"
    state = _state(config)
    if state:
        saved = load(config)
        if (saved.get("nativeMod") is not True or saved.get("mods") != data["mods"]
                or "privateArchive" in saved):
            raise ValueError("The saved mod session differs. Check it in Runner setup.")
    manifest, missing, damaged = mod_transaction.assess(roots[0], full=False)
    if not manifest or missing or damaged:
        raise ValueError("Review the installed mod in Runner setup before updating this runner.")
    mod_service._verify_record(data, manifest["pairing"])
    return state, manifest


def inspect_change(key, cancelled):
    """Re-evaluate new bytes before the existing transactional replacement is considered."""
    from .runner_release import inspect_selected
    managed_player._cancel(cancelled)
    data = _record(key)
    source = _changed_source(data)
    if data.get("nativeMod") is True:
        managed_player._cancel(cancelled)
    if source is None:
        return None
    if data.get("nativeMod") is True:
        from . import mod_target
        if player.exact(source, data["hostSha256"]):
            # A missing receipt must not let inspect_selected seal changed companion
            # files under a previously approved program digest.
            raise ValueError("Runner files or their inventory could not be verified. "
                             "Restore the matching original files and retry Runner setup.")
        base = runners.directory(key)
        before = _native_binding(base, data, source)
        family = data["runner"].partition("-")[0]
        managed_player._cancel(cancelled)
        target, sha = inspect_selected(source, expected_family=family, cancelled=cancelled)
        managed_player._cancel(cancelled)
        # Re-evaluate the exact native loader after checking the new release.
        # Never authorize it here or route a native profile to managed apply().
        pair = mod_target.pairing(source, target)
        if (target.partition("-")[0] != family or pair["path"] != data["executable"]
                or pair["mods"] != data["mods"] or pair["hostSha256"] != sha
                or sha == data["hostSha256"] or _record(key) != data
                or _native_binding(base, data, source) != before):
            raise ValueError("The update cannot use this mod profile. Check the original installation.")
        managed_player._cancel(cancelled)
        return source, sha
    old = data["managedSourceSha256"]
    host = Path(data["executable"])
    if (host != managed_player.folder_for(key) / source.name or not player.exact(host, old)
            or source != Path(data["originalRunner"])):
        raise ValueError("The saved private player changed. Check its installation before updating.")
    previous = managed_player.identify(host, old)
    if not previous or not stock_player.approved(host, previous, layered=True):
        raise ValueError("The existing private player needs a matching runtime.")
    _, sha = inspect_selected(source, expected_family=previous.partition("-")[0], cancelled=cancelled)
    if candidate(key, data) != (source, sha):
        raise ValueError("The update cannot use this profile. The previous player has been kept.")
    return source, sha


def candidate(key, data):
    """Offer only a complete, same-family replacement of an intact primary player."""
    if (key == runners.REFERENCE or not isinstance(data, dict)
            or data.get("originalVfs") is not True or data.get("layeredVfs") is not True
            or any(field in data for field in ("alternateOf", "requiredLayered", "sourceBuild"))
            or data.get("runtimePin", player.LAYERED_PIN) != player.LAYERED_PIN):
        return None
    try:
        stock = Path(data["originalRunner"])
        host = Path(data["executable"])
        old = data["managedSourceSha256"]
        if (not stock.is_absolute() or host != managed_player.folder_for(key) / stock.name
                or host == stock or not stock.is_file()):
            return None
        player.regular(stock)
        fingerprint = player.digest(stock)
        if old == fingerprint or not player.exact(host, old):
            return None
        previous = managed_player.identify(host, old)
        target = managed_player.identify(stock, fingerprint)
        if (not previous or not target or previous.split("-", 1)[0] != target.split("-", 1)[0]
                or not stock_player.approved(host, previous, layered=True)
                or not stock_player.available(stock, target, fingerprint)):
            return None
        managed_player.check_location(stock)
        stock_player.verify(host, previous, layered=True)
        return stock, fingerprint
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _state(path):
    player.regular(path)
    return player.digest(path) if path.exists() else None


def _move(transaction, source, destination, *, replace_on_rollback=False):
    # Register first: an interruption can arrive between rename and Python's return.
    def restore():
        if destination.exists() and (replace_on_rollback or not source.exists()):
            destination.replace(source)

    ordinary_path(destination, missing=True)
    if destination.exists():
        raise ValueError("Unexpected files in the staged player. Retry runner setup.")
    transaction.callback(restore)
    source.rename(destination)


def _replace_record(transaction, path, updated, recovery, expected):
    if _state(path) != expected:
        raise ValueError("The selected profile changed during the update. Retry runner setup.")
    backup = path.with_suffix("." + recovery.name + ".json")
    copy_verified(path, backup)
    transaction.callback(backup.replace, path)
    save(path, updated)


def _layer(folder):
    """Never adopt an unowned mods tree just because the host is approved."""
    layer, receipt = folder / "mods", folder / "forge-layer.json"
    for path in (layer, receipt):
        ordinary_path(path, missing=True)
    if not layer.exists() and not receipt.exists():
        return ()
    stock_vfs._check_receipt(receipt, stock_vfs._inventory(layer, layered=True))
    return layer.name, receipt.name


def apply(key, stock, fingerprint, *, consent, progress, cancelled):
    """Stage before taking the library lock; publish only after an exact recheck."""
    import workspace_paths
    from . import reference_host
    from .platform_support import require_windows_runner
    require_windows_runner()
    if consent is not True:
        raise PermissionError("Confirm the updated private runner and Vise Forge pairing first.")
    managed_player._cancel(cancelled)
    base = runners.directory(key)
    record, config = base / "runner.json", base / "multi-host.json"
    active = runners.HOME / "active-runner.json"
    player.regular(record)
    before = load(record)
    if candidate(key, before) != (stock, fingerprint):
        raise ValueError("Runner update unavailable. Check the original installation and private player.")
    managed_player.check_workspace(stock, workspace_paths.root(runners.HOME))
    host = Path(before["executable"])
    folder = host.parent
    previous = managed_player.identify(host, before["managedSourceSha256"])
    target = managed_player.check_source(stock, fingerprint)
    proof = stock_player.approval_path(host)
    states = {path: _state(path) for path in (record, config, proof, active)}
    selection = load(active) if states[active] else {}
    if not isinstance(selection, dict):
        raise ValueError("Invalid active runner selection. Check your runner settings.")
    retarget = selection.get("profile") == key and selection.get("target") == previous

    progress("Preparing the updated runner in a separate folder…")
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".update-") as tmp:
        stage = Path(tmp) / "Player"
        stage.mkdir()
        stock_player.materialize(stock, target, stage, progress, cancelled, layered=True)
        managed_player._cancel(cancelled)
        progress("Checking the installed vehicles and the existing runner…")
        with library.locked(), ExitStack() as transaction:
            reference_host.idle({"process": host.name})
            if (any(_state(path) != value for path, value in states.items())
                    or load(record) != before or candidate(key, before) != (stock, fingerprint)
                    or managed_player.check_source(stock, fingerprint) != target):
                raise ValueError("The runner or profile changed during preparation. Retry runner setup.")
            managed_player.check_workspace(stock, workspace_paths.root(runners.HOME))
            current = runner_adapters.component_root(folder, previous)
            layer = _layer(current)
            if runner_adapters.is_darner(previous):
                from .darner import reusable_files
                layer += tuple(reusable_files(current))
            stock_player.verify(stage / host.name, target, layered=True)
            managed_player._cancel(cancelled)

            # Each rename stays on its own volume. A workspace can be on a
            # different drive from the profile and path-scoped user approval.
            recovery = Path(tempfile.mkdtemp(dir=folder.parent, prefix="previous-"))
            # A failed update should leave no empty recovery entry. If rollback
            # itself fails, keep every remaining file for manual recovery.
            def discard_empty():
                try:
                    recovery.rmdir()
                except OSError:
                    pass

            transaction.callback(discard_empty)
            old_player = recovery / "Player"
            old_proof = proof.with_suffix("." + recovery.name + ".json")
            _move(transaction, folder, old_player)
            _move(transaction, stage, folder)
            for name in layer:
                _move(transaction, runner_adapters.component_root(old_player, previous) / name,
                      runner_adapters.component_root(folder, target) / name)

            # A new digest requires its own authorization. Never transfer the
            # old approval to the staged executable, even for the same family.
            if _state(proof) != states[proof]:
                raise ValueError("The private player's authorization changed. Retry runner setup.")
            _move(transaction, proof, old_proof, replace_on_rollback=True)
            stock_player.authorize(host, target, consent=consent, layered=True)
            updated = dict(before, managedSourceSha256=fingerprint)
            managed_player._record_local_trust(updated, target)
            if (managed_player.check_binding(base, updated) != target
                    or not stock_player.approved(host, target, layered=True)):
                raise ValueError("The new runner binding could not be verified.")
            _replace_record(transaction, record, updated, recovery, states[record])

            # A pending package change is valid. Play stages only stale
            # snapshots. Missing packages or an invalid game view abort here.
            if states[config]:
                if not reference_host.snapshot_current(key):
                    progress("Pending vehicle changes will be prepared at launch.")
            else:
                reference_host.check_installed_catalog(base, list(library.discover(base)))
            managed_player._cancel(cancelled)
            stock_player.verify(host, target, layered=True)
            if (_state(config) != states[config] or load(record) != updated
                    or managed_player.check_binding(base, updated) != target
                    or not stock_player.approved(host, target, layered=True)):
                raise ValueError("The runner or game profile changed during the update.")
            if retarget:
                _replace_record(transaction, active, dict(selection, target=target), recovery, states[active])
            transaction.pop_all()
