# SPDX-License-Identifier: GPL-3.0-only
"""Studio's native mod lifecycle. The managed runner remains a separate profile."""
from pathlib import Path
import hashlib
import os
import subprocess

from . import library, mod_bundle, mod_target, mod_transaction, player, runner_adapters, stock_player
from .core import HOME, digest, load, save
from .package_storage import ordinary_path, runtime_data, scan, storage_id
from .platform_support import no_window_flags, require_windows_runner


def _stream_ready():
    """Package capability only. Pairing independently checks the selected loader and inventory."""
    return bool(player.MOD_PIN and player.STREAM_CATALOGUE)


def _verify_record(record, pair):
    if (record.get("nativeMod") is not True or record.get("layeredVfs") is not True
            or record.get("executable") != pair["path"] or record.get("runner") != pair["runner"]
            or record.get("mods") != pair["mods"] or record.get("hostSha256") != pair["hostSha256"]
            or "managedSourceSha256" in record or "alternateOf" in record
            or not mod_target.approved(pair)):
        raise ValueError("Confirm the exact mod, original runner and installation folder in Runner setup.")


_REDIRECT = "pending-mod-location.json"


def _origin(record, pair):
    if (record.get("nativeMod") is not True or record.get("runner") != pair["runner"]
            or not Path(record["mods"]).is_absolute() or not Path(record["executable"]).is_absolute()):
        raise ValueError("Restore the original mod configuration first.")
    previous = dict(pair, path=record["executable"], mods=record["mods"])
    _verify_record(record, previous)
    return previous


def remember_move(base, record, executable):
    """Only keep a selection hint. Never transfer an approval to a new path."""
    target_id = record.get("runner")
    if (not _stream_ready() or record.get("nativeMod") is not True
            or Path(record["executable"]).exists() or not executable.is_file()):
        return False
    try:
        if relocation(base, record) == executable:
            # Reopen the same pending selection even if one of its two
            # ownership writes was interrupted. Setup will reverify in full.
            return True
        pair = mod_target.pairing(executable, target_id)
        previous = _origin(record, pair)
        mod_transaction.relocated_manifest(previous, pair, full=False)
    except (OSError, ValueError, TypeError, KeyError):
        return False
    hint = base / _REDIRECT
    player.regular(hint)
    save(hint, {"origin": previous["path"], "path": str(executable)})
    return True


def relocation(base, record):
    """Used for display and setup only. Never consult a pending move on launch."""
    if not record.get("nativeMod") or Path(record["executable"]).exists():
        return None
    hint = base / _REDIRECT
    player.regular(hint)
    if not hint.is_file() or hint.stat().st_size > 32768:
        return None
    saved = load(hint)
    if not isinstance(saved, dict) or saved.get("origin") != record["executable"]:
        return None
    path = Path(saved["path"])
    if path.is_absolute() and path.is_file() and path.resolve(strict=True) == path:
        return path
    return None


def _reconnect(base, record, pair, cancelled):
    from .reference_host import idle
    previous = _origin(record, pair)
    idle({"process": Path(pair["path"]).name})
    root = Path(pair["mods"])
    mod_transaction.recover(root)
    # A previous attempt may already have published the new ownership pair
    # before the profile/configuration writes could both complete.
    try:
        manifest = _installed(pair, full=True)
    except (OSError, ValueError):
        manifest = None
    if manifest is None:
        mod_transaction.reconnect(previous, pair, cancelled=cancelled)


def target(base):
    record = load(base / "runner.json")
    pair = mod_target.pairing(Path(record["executable"]), record["runner"])
    _verify_record(record, pair)
    return pair


def _configuration(base, pair):
    from .game_environment import source_title
    from . import runners
    title = source_title(HOME, layered=True)
    root = runtime_data(base).parent / "session"
    exe = Path(pair["path"])
    if runner_adapters.direct_title(pair["runner"]):
        from .moonshot import check_source
        check_source(exe, title.parent)
    return dict(nativeMod=True, root=str(root), sharedGameSource=str(title.parent),
                transport=stock_player.LAYERED_SCOPE, process=exe.name,
                arguments=runner_adapters.args(pair["runner"], title),
                environment={"LARP_DATA_DIR": str(root / "data"), "LARP_CACHE_DIR": str(root / "cache")},
                mods=pair["mods"], provider=runners.PROVIDER)


def _ensure(path):
    for parent in reversed((path, *path.parents)):
        if not parent.exists():
            ordinary_path(parent, missing=True)
            parent.mkdir()
    ordinary_path(path)
    if not path.is_dir():
        raise ValueError("Restore the private runner session folder.")


def _paths(cfg, *, create=False):
    for name in ("logs", "data", "cache"):
        folder = Path(cfg["root"]) / name
        if create:
            _ensure(folder)
        ordinary_path(folder)
        if not folder.is_dir():
            raise ValueError("Restore the private runner session folder.")


def configured(base, pair):
    file = base / "multi-host.json"
    ordinary_path(file)
    cfg = _configuration(base, pair)
    if load(file) != cfg:
        raise ValueError("The original game, Studio workspace or mod location changed. Reopen runner setup.")
    _paths(cfg)
    return cfg


def stream_catalogue(base, scratch=None):
    """Require the configured, approved pair and its actual pinned stream adapter."""
    from . import runtime_capability, stock_vfs
    if not _stream_ready():
        return False
    pair = target(base)
    configured(base, pair)
    root = Path(pair["mods"])
    if scratch is None:
        _installed(pair, full=False)
    else:
        # During update the live generation may still carry an older adapter.
        # Inspect only the verified entry in this pair's pending transaction.
        runtime = runtime_capability.pending_runtime(base, pair)
        if runtime is None:
            return False
        if (runtime != scratch.parent / mod_bundle.OWNER / "runtime"
                or stock_vfs._scratch_destination(scratch, runtime / "mods") !=
                root / mod_bundle.OWNER / "runtime/mods"):
            raise ValueError("Unexpected catalogue staging directory")
        root = scratch.parent
    return mod_bundle._entry(root)[2]


def _installed(pair, *, full):
    if not mod_target.approved(pair):
        raise PermissionError("Confirm the native mod location and component set first.")
    root = Path(pair["mods"])
    manifest, missing, damaged = mod_transaction.assess(root, full=full)
    if not manifest or manifest.get("pairing") != pair or manifest.get("version") != player.FORGE_VERSION:
        raise ValueError("Set up the current Vise Forge components for this runner.")
    if missing or damaged:
        raise ValueError("Repair the native mod in Runner setup. Affected files: " +
                         ", ".join((missing + damaged)[:3]))
    mod_bundle.validate_paths(root, manifest["files"])
    return manifest


def _graphics(pair, progress, cancelled, *, allow_download=False):
    from . import graphics_runtime
    # setup has obtained an exact authorization. All other entry points
    # reach this via target(), which checks that same host and mod pair.
    if not mod_target.approved(pair):
        raise PermissionError("Confirm the exact installation in Runner setup before graphics preparation.")
    return graphics_runtime.prepare(Path(pair["path"]), pair["hostSha256"], progress, cancelled,
                                    expected=stock_player._graphics(pair["runner"])["agilityFiles"],
                                    allow_download=allow_download,
                                    check_idle=lambda: mod_transaction._idle(pair))


def annotate(base, record, row):
    """Report a separate original-loader route, without granting an ABI-1 capability."""
    active = record.get("nativeMod") is True
    target_id = row["profile_id"]
    eligible = _stream_ready()
    if active and record.get("hostSha256") != row.get("sha256"):
        row["runner_update"] = True
    if not active and ("alternateOf" in record or record.get("managedSourceSha256")
                       or record.get("managedOnly") or (base / "multi-host.json").exists()):
        return
    if not active and not eligible:
        row["native_note"] = "This Studio runtime does not include verified mods-folder streaming."
        return
    row.update(native_mod=False, native_bound=active)
    error = ""
    try:
        if not target_id:
            raise ValueError("Check the updated runner before updating the installed mod.")
        pair = mod_target.pairing(Path(row["path"]), target_id)
        from . import graphics_runtime
        graphics = graphics_runtime.inspect(Path(pair["path"]))
        if graphics:
            row.update(graphics_action=graphics.summary(), graphics_version=graphics.version,
                       dependency_status="missing", runtime_missing=[graphics.reason],
                       runtime_recovery="Open Runner setup to prepare Microsoft Direct3D.",
                       graphics_download=not graphics_runtime.cache_ready(),
                       graphics_folder=str(graphics.folder))
        if eligible:
            row.update(native_offer=pair, native_approved=mod_target.approved(pair))
        elif active:
            if record.get("hostSha256") != pair["hostSha256"]:
                raise ValueError("This runner update still needs native mod verification. Keep the existing profile.")
            # Keep a previously verified installation readable, but never let
            # an updated, unvalidated component set replace it implicitly.
            _verify_record(record, pair)
            row.update(native_offer=pair, native_approved=True)
        else:
            return
        if "interfaces" in row:
            row["interfaces"]["startup"] = "Native mods folder"
        row["limitations"] = ("Launch the private direct player from Studio."
                              if runner_adapters.direct_title(target_id) else "Use the normal launcher with mods enabled.")
        if not active:
            row.update(error="Connect the original runner through its mods folder.",
                       provider=stock_player.FORGE_NAME)
            return
        _verify_record(record, pair)
        manifest = _installed(pair, full=False)
        from .mod_evidence import current as observed
        row["native_evidence"] = observed(base, manifest)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if not active:
            row["native_unavailable"] = str(exc)
            return
        row.update(error=str(exc), pairing_status="mismatch", original_vfs=False,
                   native_repair=True, stock_target=target_id)
        return
    game = "unconfigured"
    if (base / "multi-host.json").is_file():
        try:
            configured(base, pair)
            game = pair["titleBuild"]
        except (OSError, ValueError, TypeError, KeyError) as exc:
            error = str(exc)
    if game == "unconfigured":
        row["native_game_error"] = error
        error = "No modded game environment configured"
    row.update(native_mod=True, original_vfs=True, layered_vfs=True, original_path=row["path"],
               stock_target=None, prepare_original=False, support_available=True,
               player_eligible=False, error=error, recognized=True, game=game,
               missing=[], pairing_status="verified", dependency_status="available",
               runtime_missing=[], runtime_recovery="", provider=stock_player.FORGE_NAME,
               runtime="Native mods folder", vise=player.FORGE_0910["vise_core.dll"][:12],
               capabilities=["profile", "package-v1", "original-vfs", "native-mod"], packages=[1],
               limitations="Use the normal launcher with mods enabled.")
    if row.get("graphics_action"):
        row.update(dependency_status="missing", runtime_missing=[row["graphics_action"]],
                   runtime_recovery="Open Runner setup to prepare Microsoft Direct3D.")
    if runner_adapters.direct_title(target_id):
        row["limitations"] = "Experimental direct player. Start it with Launch Game in Studio."
    row.pop("installation_issue", None)


def _revisions(rows):
    from .package_status import revision
    return {row["modelId"]: revision(row) for row in rows}


def _rows(base):
    from .reference_host import check_installed_catalog
    rows = list(library.discover(base))
    check_installed_catalog(base, rows)
    return rows


def _matches(base, current, rows, archive):
    from body_attachments import ATTACHMENT_POLICY
    from startup_family import PLATE_POLICY
    from vehicle_fit import session_mounts
    from .session_audio import selection
    if current.get("revisions") != _revisions(rows):
        return False
    if player.STREAM_CATALOGUE:
        from .catalogue import NAME, STREAM_NAME
        expected = {mod_bundle.OWNER + "/runtime/mods/" + STREAM_NAME} if rows else set()
        if {path for path in current["files"] if Path(path).name in (NAME, STREAM_NAME)} != expected:
            return False
    if not rows:
        return current.get("body") is None
    voices, recipes = selection(base, rows, archive, layered=True)
    policy = dict(platePolicy=PLATE_POLICY, attachmentPolicy=ATTACHMENT_POLICY,
                  importedMounts=sorted(session_mounts(rows)), nativeAudio=voices,
                  packageStore=storage_id(base))
    if policy != current.get("policy"):
        return False
    expected = hashlib.sha256(recipes).hexdigest() if recipes else None
    return current["files"].get("VehicleForge/session/engines.bin") == expected


def _can_reuse(root, old, pair, missing, damaged):
    if not old or old["pairing"].get("archiveSha256") != pair["archiveSha256"]:
        return None
    names = set(pair["components"])
    names.update(mod_bundle.OWNER + "/" + s for s in (*player.FORGE_NOTICES, *player.MOD_NOTICES))
    if not names <= old["files"].keys() or names.intersection(missing + damaged):
        return None
    if any(old["files"][key] != checksum for key, checksum in pair["components"].items()):
        return None
    return root, old


def _update(base, pair, cfg, progress, cancelled, *, repair=False, on_commit=None):
    """Rebuild only a stale generation. Never write into a managed provider."""
    from . import reference_host, runtime_capability, startup
    root = Path(pair["mods"])
    host = Path(pair["path"])
    reference_host.idle({"process": host.name})
    mod_transaction.recover(root)
    rows = _rows(base)
    if rows and not cfg:
        raise ValueError("Restore the original game resources before staging installed vehicles.")
    archive = Path(reference_host.game_inputs(cfg)["archive"]) if cfg else None
    old, missing, damaged = mod_transaction.assess(root)
    if (old and not missing and not damaged and old.get("pairing") == pair
            and old.get("version") == player.FORGE_VERSION and _matches(base, old, rows, archive)):
        mod_bundle.validate_paths(root, old["files"])
        progress("Installed mod and vehicle resources verified.")
        return old
    if old and set(old["revisions"]) - set(_revisions(rows)) and not cfg:
        raise ValueError("Reconnect this runner's installed vehicle library before updating.")
    reuse = _can_reuse(root, old, pair, missing, damaged)

    def build(pending):
        def generate(runtime):
            progress("Preparing the vehicle catalogue and streams…")
            scratch = pending / ".compiled"
            scratch.mkdir()
            with runtime_capability.assembling(base, pair, runtime):
                startup.compile_set(scratch, base)
            # Finish sealing this private output even on cancellation. The
            # transaction checks cancellation before exposing either slot
            # and can then retire the verified generation normally.
            return scratch
        manifest = mod_bundle.prepare(pending, pair, archive, generate, rows, progress, cancelled,
                                      reuse=reuse, store=library.installation_folder(base) if rows else None)
        if _revisions(_rows(base)) != manifest["revisions"] or target(base) != pair:
            raise ValueError("Runner or installed packages changed during preparation.")
        return manifest

    progress("Checking the native mod and its private resources…")
    return mod_transaction.publish(host, pair["runner"], pair, build, cancelled=cancelled,
                                   confirmed_repair=repair, on_commit=on_commit)


def _config_file(base):
    file = base / "multi-host.json"
    ordinary_path(file, missing=True)
    if file.exists() and load(file).get("nativeMod") is not True:
        raise ValueError("Keep the existing managed game session. Use a separate profile.")
    return file


def _restore(path, before):
    if before is None:
        path.unlink(missing_ok=True)
    else:
        save(path, before)


def _check_bound_source(base, record, executable, target_id):
    """Selecting the installation again must honor the original mod update checks."""
    from .runner_update import _native_binding
    if record["runner"].partition("-")[0] != target_id.partition("-")[0]:
        raise ValueError("This runner family needs a separate profile.")
    if record["hostSha256"] != player.digest(executable):
        _native_binding(base, record, executable)
        return
    # This applies even when the original inventory receipt was lost and the
    # same folder was selected again. Missing mod files are still repairable.
    prior, _, _ = mod_transaction.assess(Path(record["mods"]), full=False)
    if prior:
        old = prior["pairing"]
        pins = stock_player.PINS.get(target_id) or runner_adapters.pins(target_id)
        if old["runtime"] != pins[1] or old["hostSha256"] != record["hostSha256"]:
            raise ValueError("The runner files differ from the installed mod’s original inventory.")


def setup(key, executable, target_id, *, reviewed, progress, cancelled, repair=False):
    """Install or repair only after reviewing the selected host and exact runtime."""
    from . import managed_player, runners
    import workspace_paths
    require_windows_runner()
    if key == runners.REFERENCE:
        raise ValueError("Choose a local original runner.")
    base = runners.directory(key)
    file = base / "runner.json"
    player.regular(file)
    with library.locked():
        record = load(file)
        if not _stream_ready():
            raise ValueError("This runner and mod have not passed native play validation. Use a separate player.")
        move = relocation(base, record) == executable
        if ((record.get("executable") != str(executable) and not move) or "managedSourceSha256" in record
                or "alternateOf" in record or "requiredLayered" in record
                or "originalVfs" in record or record.get("managedOnly")):
            raise ValueError("Select the original program in a separate runner profile.")
        managed_player.check_location(executable)
        managed_player.check_workspace(executable, workspace_paths.root(HOME))
        config = _config_file(base)
        before = load(config) if config.exists() else None
        if record.get("nativeMod") and not move:
            roots = mod_target.locations(executable, target_id)
            if not roots or record.get("mods") != str(roots[0]):
                raise ValueError("Review the moved mod directory before changing this profile.")
            _check_bound_source(base, record, executable, target_id)
        pair = mod_target.authorize(executable, target_id, reviewed=reviewed)
        _graphics(pair, progress, cancelled, allow_download=True)
        _ensure(runtime_data(base))
        cfg = _configuration(base, pair) if before or _rows(base) else None
        if cfg:
            _paths(cfg, create=True)
        changed = dict(record, executable=str(executable), runner=target_id, hostSha256=pair["hostSha256"], nativeMod=True,
                       layeredVfs=True, mods=pair["mods"])
        # Startup compilation reads the same verified profile as a regular
        # managed build. Restore both bindings on any pre-publication failure.
        if cancelled():
            raise InterruptedError("Cancelled before updating the profile.")
        if move:
            progress("Verifying the moved installation and preserving its vehicle library…")
            _reconnect(base, record, pair, cancelled)
        committed = False

        def mark_committed():
            nonlocal committed
            committed = True

        try:
            if changed != record:
                save(file, changed)
            if cfg and before != cfg:
                save(config, cfg)
            result = _update(base, pair, cfg, progress, cancelled, repair=repair, on_commit=mark_committed)
        except BaseException:
            # Cleanup may fail after the mod is live. Keep its matching profile
            # and propagate the failure so the journal can be recovered on retry.
            if committed:
                raise
            if changed != record and load(file) == changed:
                save(file, record)
            if cfg and before != cfg and config.exists() and load(config) == cfg:
                _restore(config, before)
            raise
        if move:
            (base / _REDIRECT).unlink(missing_ok=True)
        return result


def bind(key, progress=print):
    """Use verified original game resources, with no startup archive copy."""
    from . import runners
    base = runners.directory(key)
    with library.locked():
        pair = target(base)
        file = _config_file(base)
        cfg = _configuration(base, pair)
        previous = load(file) if file.exists() else None
        _paths(cfg, create=True)
        _graphics(pair, progress, lambda: False)
        if previous != cfg:
            save(file, cfg)
        try:
            _update(base, pair, cfg, progress, lambda: False)
        except BaseException:
            if previous != cfg and load(file) == cfg:
                _restore(file, previous)
            raise
    return Path(cfg["mods"])


def remove(key):
    """Remove only our generation. The original, session data and library stay."""
    from . import runners
    require_windows_runner()
    base = runners.directory(key)
    file = base / "runner.json"
    with library.locked():
        pair = target(base)
        cfg = _config_file(base)
        record = load(file)
        mod_transaction.publish(Path(pair["path"]), pair["runner"], pair, None)
        cfg.unlink(missing_ok=True)
        for k in ("nativeMod", "mods", "layeredVfs", "hostSha256", "runner"):
            record.pop(k, None)
        save(file, record)


def stage(base):
    with library.locked():
        pair = target(base)
        cfg = configured(base, pair)
        _graphics(pair, print, lambda: False)
        return _update(base, pair, cfg, print, lambda: False)


def current(base):
    from .reference_host import game_inputs, idle
    pair = target(base)
    cfg = configured(base, pair)
    idle(cfg)
    rows = _rows(base)
    manifest = _installed(pair, full=True)
    return _matches(base, manifest, rows, Path(game_inputs(cfg)["archive"]))


def staged(base):
    return _installed(target(base), full=False)["revisions"]


def launch(base, *, wait=False, options=None):
    """Studio convenience launch. The regular launcher needs none of these switches."""
    from . import reference_host, runner_contract, runner_storage, shared_game
    from .package_status import record_launch
    from .mod_evidence import binding
    import time
    require_windows_runner()
    with library.locked():
        pair = target(base)
        cfg = configured(base, pair)
        reference_host.idle(cfg)
        manifest = _installed(pair, full=True)
        rows = _rows(base)
        archive = Path(reference_host.game_inputs(cfg)["archive"])
        if not _matches(base, manifest, rows, archive):
            raise ValueError("The installed vehicles changed. Prepare startup and retry.")
        _graphics(pair, print, lambda: False)
        exe = Path(pair["path"])
        root = Path(cfg["root"])
        source = Path(cfg["sharedGameSource"])
        env = stock_player.launch_environment(os.environ.copy())
        env.update(cfg["environment"])
        runner_storage.startup_options(pair["runner"], env)
        saved = []
        runner_storage.private_storage(exe, exe, source, env, reference_host.idle, options is not None, saved)
        stock_player.runtime_paths(exe, env)
        arguments = cfg["arguments"]
        selected = options if options is not None else saved or arguments[3:]
        # Storage preferences and launcher options must not redirect a direct
        # launch to the original saves, settings, mods or mutable caches.
        arguments = [*arguments[:3], *runner_contract.direct_paths(pair, root, env, selected)]
        if runner_adapters.direct_title(pair["runner"]):
            from .moonshot import launch_arguments
            arguments = launch_arguments(exe, source, env, arguments)
        log = reference_host.session_log_path(base, root)
        log.parent.mkdir(parents=True, exist_ok=True)
        player.regular(log)
        files = [p for p, _, info in scan(source, Path(".")) if info]
        if archive not in files:
            raise ValueError("Restore the original game resources.")
        with shared_game.shared_file_handles(files) as startup, log.open("wb") as stream:
            started = time.time_ns()
            child = subprocess.Popen([str(exe), *arguments], cwd=exe.parent if runner_adapters.direct_title(pair["runner"]) else root,
                                     env=env, stdout=stream,
                                     stderr=subprocess.STDOUT, creationflags=no_window_flags(),
                                     startupinfo=startup, close_fds=True)
        try:
            record_launch(base, child.pid, dict(native=binding(manifest), startedNs=started,
                                                models=sorted(manifest["revisions"]), revisions=manifest["revisions"],
                                                handling=[m["modelId"] for m in rows if m.get("privateHandlingInfo")]))
        except OSError as exc:
            print("Warning: cannot save session status:", exc)
    return child.wait() if wait else child.pid
