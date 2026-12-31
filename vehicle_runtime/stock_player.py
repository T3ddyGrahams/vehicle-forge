"""Integrity-checked local copies for the ordinary VISE VFS transport.

A separate user decision is bound to the exact path and local runtime set.
The original binary continues to have startup ABI 0.
"""
import hashlib
import json
from pathlib import Path
import tempfile

from . import player, runner_adapters as adapters
from .local_pairing import RUNNER_PROFILES, UPSTREAM_097, approval_path
from .compatibility import BUILD
from .package_storage import scan, copy_verified, ordinary_path
from .runner_dependencies import requirements

SCOPE = "original-vfs-097"
# Never reuse the crashed official 0.9.10 profile or its path-bound approval.
LEGACY_LAYERED_SCOPE = "original-vfs-0910"
FORGE_NAME = "Vise Forge " + player.FORGE_VERSION
LAYERED_SCOPE = "vise-forge-" + player.FORGE_VERSION
FORGE_0910 = player.FORGE_0910
LAYERED_NOTICE = "Original VISE 0.9.10 cannot start this profile. Choose a separate Vise Forge or VISE 0.9.7 profile."
_LMB_FILES = ("msvcp140.dll", "SDL3.dll", "vcruntime140.dll", "vcruntime140_1.dll")
_LMB_DIRS = ("dlss", "fsr", "legal", "presets", "streamline", "xess")


def _runtime(executable, target, *, prepared=False):
    if adapters.direct_title(target):
        from .moonshot import inspect
        return inspect(executable)[1]
    root = executable.parent
    files = {executable.name: executable}
    folders = [] if adapters.is_darner(target) else ["shader-replace"]
    if adapters.portable(target):
        # Carry runtime dependencies and notices only. Never copy a launcher,
        # settings, existing plugins, caches, data or other user executables.
        folders = [name for name in (*_LMB_DIRS, "D3D12", "dlssnr", "dlss-nr-compat",
                                     "shader-replace") if (root / name).is_dir()]
        # Keep the runner notices separate from the VISE archive's own licenses.
        notices = root / ("runner-notices" if prepared else "licenses")
        if notices.is_dir():
            for path, relative, info in scan(notices, Path("runner-notices")):
                if info and path.suffix.casefold() in {".txt", ".md", ".rtf", ".html", ".pdf", ""}:
                    files[relative.as_posix()] = path
        # A separately supplied Agility runtime is verified by _graphics, not
        # part of the publisher's inventory. Do not mix it with bundled DLLs.
        if "D3D12" in folders and _needs_graphics(target):
            from .graphics_runtime import FILES, CORE, owned, package_spec, exports
            declaration = exports(executable)
            spec = package_spec(declaration[0]) if declaration else None
            if prepared or (spec and all(
                    not (root/"D3D12"/n).exists() or player.exact(root/"D3D12"/n, spec["agilityFiles"][n])
                    or (n == CORE and owned(executable, root/"D3D12"))
                    for n in FILES)
                    and all(p.name in FILES for p in (root/"D3D12").iterdir())):
                folders.remove("D3D12")
        for name in (*_LMB_FILES, "build-info.json", "LICENSE", "NOTICE.md",
                     "SOURCE.txt", "discord-app-id.txt"):
            if (root / name).is_file():
                files[name] = root / name
    if target.startswith("lmb-"):
        folders.extend(_LMB_DIRS)
        files.update({k: root / k for k in _LMB_FILES})
    for folder in folders:
        for path, relative, info in scan(root / folder, Path(folder)):
            if info is not None:
                if adapters.portable(target) and path.suffix.casefold() in {
                        ".exe", ".asi", ".bat", ".cmd", ".ps1", ".lua", ".luau", ".lnk"}:
                    raise ValueError("Unexpected program in runner dependencies: " + relative.as_posix())
                files[relative.as_posix()] = path
    return files


def inventory_names(files, exe, target):
    """Use one stable program key for publisher checks, inventory and renamed copies."""
    canonical = adapters.adapter(target).executable or "runner.exe"
    if exe.name == canonical:
        return files
    normalized = dict(files)
    normalized[canonical] = normalized.pop(exe.name)
    return normalized


def file_hashes(files):
    hashes = {}
    for name, file in sorted(files.items()):
        player.regular(file)
        hashes[name] = player.digest(file)
    return hashes


def _fingerprint(files):
    return _inventory_hash(file_hashes(files))


def _inventory_hash(hashes):
    return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# Original program and aggregate path+SHA256 of the required local runtime
# (including the original program). No runner or vendor library is distributed.
PINS = {
    "vodka-0.9.0": ("815b6ab5012f08f1cb6d917ce56204da7303aa794b2c5ef74b22354ab74ecb87",
                    "f3a5ebd8afaa916acde9db221a1bc7f7ace4bd4ba6d774f73ae58e803e73f5de"),
    "lmb-0.8.1": ("b5c223483973cadf346830588501bda7d236e008aa8fbc70b55db7ea39efda3d",
                  "85be3469e5d25dffabbb40fb3819dcf52fddb68caf27a8ef97920f7271b1a7b1"),
}


def eligible(target, fingerprint):
    pins = PINS.get(target) or adapters.pins(target)
    return bool(pins and fingerprint == pins[0])


def _needs_graphics(target):
    return adapters.portable(target) and (adapters.release(target) or {}).get("needsGraphics") is True


def _graphics(target):
    if _needs_graphics(target):
        # Same reviewed graphics package as the other external-shader players.
        return _graphics(adapters.ADAPTERS["vodka"].graphics)
    profile = adapters.adapter(target)
    if profile and not profile.graphics:
        return {"agilityFiles": {}}
    key = profile.graphics if profile else target
    return requirements(key, RUNNER_PROFILES[key][0])


INVENTORY = Path(__file__).with_name("stock-runtime.json")


def _original_files(exe, pins, *, original_name=None):
    """Select the pinned subset of an installation, never a user's presets or add-ons.

    The same aggregate previously used to check the whole directory authenticates
    both relative paths and file hashes *before* any listed path is opened.
    Newly reviewed releases without an itemized inventory keep exact tree checks.
    """
    try:
        table = json.loads(INVENTORY.read_bytes())
        expected = table.get(pins[1]) if isinstance(table, dict) else None
    except (OSError, ValueError) as exc:
        raise ValueError("Cannot read the Studio runner inventory. Restore the complete Studio folder.") from exc
    if expected is None and isinstance(table, dict):
        return None
    canonical = original_name or exe.name
    if (not isinstance(expected, dict) or _inventory_hash(expected) != pins[1]
            or expected.get(canonical) != pins[0]):
        raise ValueError("Studio runner inventory failed verification. Restore the complete Studio folder.")
    from .runner_manifest import installed
    installed(exe, canonical, hashes=expected)
    files = {}
    for name, checksum in expected.items():
        if name == canonical:
            name = exe.name
        path = exe.parent / name
        try:
            ordinary_path(path)
            if not player.exact(path, checksum):
                raise ValueError("File differs from the original release")
        except (OSError, ValueError) as exc:
            reason = ("Missing" if isinstance(exc, FileNotFoundError) else
                      "Cannot read" if isinstance(exc, OSError) else "Changed or linked")
            raise ValueError(f"{reason} runner file: {name}. Restore the matching original files and retry setup.") from exc
        files[name] = path
    return files


def _inputs(exe, target, *, source=False):
    pins = PINS.get(target) or adapters.pins(target)
    if not pins or exe.suffix.casefold() != ".exe" or adapters.moonshot(exe) != adapters.direct_title(target):
        raise ValueError("Check the original runner executable name and release.")
    canonical = adapters.adapter(target).executable or exe.name
    renamed = exe.name != canonical
    if renamed:
        if ((target not in PINS and not adapters.dynamic(target) and target not in adapters.DARNER)
                or adapters.generated(exe) or
                (exe.name.casefold() != canonical and (exe.parent / canonical).exists()) or
                not player.exact(exe, pins[0])):
            raise ValueError("Check the original runner executable name and release.")
    if source:
        from .runner_contract import manifest_issue
        if issue := manifest_issue(exe, pins[0]):
            raise ValueError(issue)
    if source and target in PINS:
        files = _original_files(exe, pins, original_name=canonical)
        if files is not None:
            return files
    # The private copy must still match in full, even after setup.
    files = _runtime(exe, target, prepared=not source)
    # Authenticate the original distribution names, while binding the
    # actual selected filename and full path in the approval and host record.
    checked = inventory_names(files, exe, target)
    actual = file_hashes(checked)
    if source:
        from .runner_manifest import installed
        installed(exe, canonical, hashes={canonical if k == "runner.exe" else k: h for k, h in actual.items()})
    if not player.exact(exe, pins[0]) or _inventory_hash(actual) != pins[1]:
        raise ValueError("Original runtime files changed. Select the complete matching runner folder.")
    if target not in PINS:
        problem = adapters.probe(exe, target.partition("-")[0], verified_name=renamed)
        if problem:
            raise ValueError(problem)
    return files


def _components(layered):
    if not isinstance(layered, bool):
        raise ValueError("Invalid original player mode.")
    return FORGE_0910 if layered else UPSTREAM_097


def _policy(exe, target, *, layered=False):
    if adapters.direct_title(target):
        raise ValueError("This host requires the direct mods-folder integration.")
    pins = PINS.get(target) or adapters.pins(target)
    return dict(schema=1, scope=LAYERED_SCOPE if layered else SCOPE,
                titleBuild=BUILD, runner=target, startupAbi=0,
                path=str(exe.resolve()), hostSha256=pins[0], runtime=pins[1],
                componentSha256=_components(layered))


def approved(exe, target, *, layered=False):
    from .core import load
    path = approval_path(exe)
    player.regular(path)
    return path.is_file() and path.stat().st_size <= 32768 and load(path) == _policy(exe, target, layered=layered)


def _vfs_options(layered):
    from .stock_vfs import VFS_OPTIONS
    return VFS_OPTIONS + ("enable_xml_patches=true\n" if layered else "")


def _managed_graphics(exe, target):
    """Retain the managed inventory contract, including an alternate declared subdirectory."""
    from . import graphics_runtime as dx
    spec = _graphics(target)
    declared = dx.exports(exe)
    relative = Path("D3D12")
    if declared and spec["agilityFiles"]:
        sdk, raw = declared
        relative = dx.directory(exe, raw).relative_to(exe.parent)
        selected = dx.package_spec(sdk)
        if not selected or selected["agilityFiles"] != spec["agilityFiles"]:
            raise ValueError(f"No reviewed managed Direct3D package for SDK {sdk}. "
                             "Use the complete original runner with its own supported runtime.")
    return relative, spec


def repair_managed(base, binding, progress):
    """An approved Studio-owned player can restore missing Agility files without network access."""
    from . import graphics_runtime as dx, managed_player, reference_host
    from .core import load
    if not (binding.get("originalVfs") and binding.get("managedSourceSha256")):
        return
    host = Path(binding["executable"])
    target = managed_player.check_binding(base, binding)
    if not approved(host, target, layered=binding.get("layeredVfs") is True):
        raise ValueError("Confirm the private player before preparing Direct3D.")
    folder, spec = _managed_graphics(host, target)
    if not spec["agilityFiles"] or not dx.exports(host):
        return
    if all(player.exact(host.parent / folder / n, pin) for n, pin in spec["agilityFiles"].items()):
        return
    reference_host.idle(load(base / "multi-host.json"))
    _inputs(host, target)
    dx.prepare(host, binding["managedSourceSha256"], progress, lambda: False,
               expected=spec["agilityFiles"], allow_download=False, require_local=True)


def verify(exe, target, *, layered=False):
    """Check stock files against their own inventory, never an adapted build's."""
    components = _components(layered)
    folder = exe.parent
    files = _inputs(exe, target)
    relative, spec = _managed_graphics(exe, target)
    for name, value in spec["agilityFiles"].items():
        if not player.exact(folder / relative / name, value):
            raise ValueError("Check Direct3D in the private runner folder.")
    runtime = adapters.component_root(folder, target)
    player.regular(runtime)
    if player.conflicts(runtime) or any(not player.exact(runtime / f, h) for f, h in components.items()):
        name = "exact verified Vise Forge" if layered else "exact official VISE"
        raise ValueError(f"The private runner needs the {name} component set. Select the original folder again.")
    expected = set(files) | {(runtime / name).relative_to(folder).as_posix() for name in components}
    expected.update((relative/n).as_posix() for n in spec["agilityFiles"])
    if adapters.is_darner(target):
        if not layered:
            raise ValueError("Use Vise Forge for the Darner native runtime.")
        # The verified outer launcher validates or regenerates these parts
        # from its own payload and the supported title before starting them.
        expected.update(("native/darner.exe", "native/darner-native.exe", "native/darner_native.dll",
                         "native/D3D12/D3D12Core.dll"))
        for outer in (folder / "D3D12/D3D12Core.dll", runtime / "D3D12/D3D12Core.dll"):
            if not outer.exists():
                continue
            if not player.exact(outer, _graphics("vodka-0.9.0")["agilityFiles"]["D3D12Core.dll"]):
                raise ValueError("Unexpected Direct3D runtime in the private Darner folder.")
            expected.add(outer.relative_to(folder).as_posix())
    for item in folder.iterdir():
        if item == runtime / "mods":
            continue  # Validated separately against the current startup catalog on every launch.
        for path, rel, info in scan(item, Path(item.name)):
            if path.is_relative_to(runtime / "mods"):
                continue
            if info and path.is_relative_to(runtime) and path.suffix.lower() in (".dll", ".exe"):
                player.regular(path)
            if (info and path.suffix.casefold() in {".dll", ".exe", ".asi", ".lua", ".luau", ".dxil"}
                    and rel.as_posix() not in expected):
                raise ValueError("Unexpected component in the private runner folder: " + path.name)
    ini = runtime / "vise-vfs.ini"
    player.regular(ini)
    if ini.read_text(encoding="ascii") != _vfs_options(layered) or (runtime / "vise.ini").exists():
        raise ValueError("Unexpected VISE configuration. Restore the private runner profile.")


def materialize(stock, target, stage, progress, cancelled, *, layered=False):
    from . import managed_player, player_component
    if not isinstance(layered, bool):
        raise ValueError("Invalid original player mode.")
    if adapters.direct_title(target):
        raise ValueError("Use the native mods folder for this direct title.")
    progress("Verifying original program and graphics files…")
    from .package_storage import require_space
    files = _inputs(stock, target, source=True)
    # Private runtime plus extraction room for graphics libraries and VISE.
    require_space(stage, original_sizes(files)[1],
                  "private runner setup")
    for name, source in files.items():
        managed_player._cancel(cancelled)
        dest = stage / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        copy_verified(source, dest)
    relative, spec = _managed_graphics(stock, target)
    if relative == Path("D3D12"):
        player_component._graphics(stock, stage, spec, progress, cancelled)
    else:
        player_component._graphics(stock, stage, spec, progress, cancelled, relative=relative)
    selection = {"layered": True} if layered else {}
    runtime = adapters.component_root(stage, target)
    if runtime != stage:
        runtime.mkdir()
    player.extract(player.fetch(progress, cancelled, **selection), runtime, **selection)
    (runtime / "vise-vfs.ini").write_text(_vfs_options(layered), encoding="ascii")
    verify(stage / stock.name, target, **selection)


def authorize(exe, target, *, consent, layered=False):
    from .managed_player import folder_for
    if not consent or exe.parent != folder_for(exe.parent.parent.parent.name):
        raise PermissionError("Confirm this exact private runner copy and VISE pairing.")
    selection = {"layered": layered} if layered is not False else {}
    verify(exe, target, **selection)
    path = approval_path(exe)
    player.regular(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            pending = Path(tmp) / "approval.json"
            pending.write_text(json.dumps(_policy(exe, target, **selection)), encoding="utf-8")
            pending.rename(path)
    if not approved(exe, target, **selection):
        raise ValueError("This folder already has a different approval. Choose a separate profile.")


def original_sizes(files):
    """Bytes copied and free space required during private player preparation."""
    payload = sum(path.stat().st_size for path in files.values())
    return payload, payload + 128 * 1024**2


def check_installation(stock, target):
    """Measure only the files authenticated for materialization."""
    try:
        from . import graphics_runtime
        graphics_runtime.prerequisites(stock)
        return "", original_sizes(_inputs(stock, target, source=True))
    except OSError as exc:
        name = Path(exc.filename).name if exc.filename else stock.name
        return f"Cannot read runner file or folder: {name}. Check the installation and retry setup.", None
    except ValueError as exc:
        return str(exc), None


def installation_issue(stock, target):
    return check_installation(stock, target)[0]


def available(stock, target, fingerprint):
    return eligible(target, fingerprint) and not installation_issue(stock, target)


def launch_environment(inherited):
    disabled = {"VISE_DISABLE_BOOTSTRAP", "VISE_XINPUT_NO_BOOTSTRAP", "LARP_NO_MODS"}
    if any(key.upper() in disabled and value not in ("0", "") for key, value in inherited.items()):
        raise ValueError("Turn off Clean Launch to play with add-ons.")
    # Do not inherit provider switches or private paths from another session.
    return {k: v for k, v in inherited.items()
            if not k.upper().startswith(("VISE_", "VEHICLE_FORGE_", "VEHICLE_SDK_"))
            and k.upper() not in ("LARP_CONFIG", "LARP_GAME_DIR", "LARP_DATA_DIR", "LARP_CACHE_DIR",
                                  "LARP_PIPELINE_CACHE_DIR", "LARP_MODS_DIR")}


def runtime_paths(exe, env):
    """Use only the verified runtime copies, retaining live launcher preferences."""
    from .runner_storage import apply_runtime_paths
    for name in ("LARP_DLSS_PATH", "LARP_FSR_PATH", "LARP_XESS_PATH",
                 "LARP_STREAMLINE_DIR", "LARP_SDL_PATH", "LARP_SHADER_REPLACE"):
        env.pop(name, None)
    from .runner_storage import identity
    target = identity(exe)
    if adapters.is_darner(target) or (not target and exe.name.lower() == "darner.exe"):
        return
    is_lmb = target.startswith(("lmb-", "moonshot-")) if target else exe.name.casefold() == "larp.exe"
    apply_runtime_paths({"lmbConfig": ""} if is_lmb else {}, env, exe)
    if adapters.portable(target):
        from .runner_contract import launch_paths
        launch_paths(exe, env)
