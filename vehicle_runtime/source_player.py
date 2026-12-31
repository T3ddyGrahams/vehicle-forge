"""Pinned, local-only runner compilation. No executable is taken from a source ZIP."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

from . import player
from .local_pairing import RUNNER_PROFILES
from .runner_dependencies import MANIFEST, requirements, runtime_errors

# IDs are SHA-256 over relative names and normalized file hashes, before AND
# after adaptation. No tags, user-controlled URLs, git checkout or runner metadata.
RECIPES = {
    "lmb-0.8.1": (
        "https://codeload.github.com/larp-more-better/larp-more-better/zip/82a3657af3d76bd4daaa305663344a59ff32d8b5",
        "8b5aee63058aad0a359077456255952ac9b2a87e648d8a0b3277a54669df9451",
        "9539b3aab110246ad13fe6f6e63fcbe2e0fbae08a51d8403faa148f35bbf25af"),
    # Upstream source unavailable. Accept only the reviewed, locally held revision.
    "vodka-0.9.0": (
        None,
        "d33ad1dbbf5e9935a5dc85330341473d5c0aa012ea4a3f66f8c5fe25948eb6c4",
        "01a5ea4fc4ff4a4ee766061f2436790f7831af92b1c660277272b813c5e2bd33"),
}
VISE = "https://codeload.github.com/letilav0/VISE/zip/refs/tags/v0.9.7"
SDK_ID = "94f90c40ef21c4d4c0a43e772c9ba7669ef7d1bf9b116b6727033388bdab2d32"
AGILITY_PACKAGE = "D3D12-1.620.2.nupkg"
AGILITY = "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/1.620.2/microsoft.direct3d.d3d12.1.620.2.nupkg"
AGILITY_ID = "70489669c2bbeaf318b62d72b0ac3e753d521387bfc848c9763791c4e920bfcc"
TRIPLE = "x86_64-pc-windows-msvc"
RUST = "1.100.0"
MARKERS = (b"VISE_BRIDGE owner=", b"VISE_BRIDGE thread=", b"vise_core_notify_phase2_v1",
           b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 active", b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 selected")
LIMIT = 64 * 1024**2


def home():
    return Path(os.environ["LOCALAPPDATA"]) / "VehicleForge"


def workspace():
    import workspace_paths
    return workspace_paths.cache_root(home())


def inputs():
    return workspace() / "RunnerSources"


def _input_roots():
    # A previous local download is still usable after selecting another
    # workspace, but never direct a new download to the previous drive.
    return dict.fromkeys((inputs(), home() / "RunnerSources", player.OFFLINE))


def source_name(target):
    return target + "-source.zip"


def possible(target):
    if target not in RECIPES:
        return False
    return bool(RECIPES[target][0] or pointer(target).is_file()
                or any((root / source_name(target)).is_file() for root in _input_roots()))


def recipe(target):
    identity = [RUNNER_PROFILES[target][0], *RECIPES[target][1:], SDK_ID, AGILITY_ID, RUST, TRIPLE]
    return hashlib.sha256("\n".join(identity).encode()).hexdigest()


def pointer(target):
    return home() / "LocalRunnerBuilds" / (recipe(target) + ".json")


def _cancel(stop):
    if stop():
        raise InterruptedError("Preparation cancelled. The original installation is unchanged.")


def _unpack(archive, dest, pin, stop, *, headers=False):
    """Read only pinned build inputs from one ordinary GitHub-style source root."""
    from tools import runner_adapter as adapter
    dest.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > 5000 or sum(e.file_size for e in entries) > 128 * 1024**2:
            raise ValueError("Unexpected source archive size.")
        roots = {e.filename.split("/")[0] for e in entries}
        if len(roots) != 1:
            raise ValueError("Expected one source folder.")
        player.check_entries(bundle, root=roots.pop())
        for entry in entries:
            _cancel(stop)
            name = entry.filename.partition("/")[2]
            include = name in adapter.HEADERS if headers else name.split("/")[0] in adapter.INPUTS
            if pin == RECIPES["vodka-0.9.0"][1] and name in (
                    "rust-toolchain.toml", "launcher/src/vram-model.json", "launcher/src/theme.css"):
                include = True  # VODKA's translator fingerprints this file.
            if entry.is_dir() or not include:
                continue
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(adapter.canonical(bundle.read(entry)))
    if adapter.tree_id(dest) != pin:
        raise ValueError("Source verification failed. Use the exact supported revision.")


def _obtain(name, url, consume, progress, stop):
    """Validate before caching. Never retry a bad local input with unverified bytes."""
    source = inputs() / name
    player.regular(source)
    _cancel(stop)
    for folder in _input_roots():
        path = folder / name
        if path.is_file():
            player.regular(path)
            if path.stat().st_size > LIMIT:
                raise ValueError("Unexpected archive size for " + name)
            progress("Checking local " + name + "…")
            consume(path)
            return
    if not url:
        raise ValueError("This runner's reviewed source is unavailable online. No programs were installed. "
                         "Use a previously prepared profile or an authorized local source archive.")
    source.parent.mkdir(parents=True, exist_ok=True)
    progress("Downloading " + name + " from " + url.split("/")[2] + "…")
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        path = Path(tmp) / name
        player._windows_download(path, stop, url=url, limit=LIMIT)
        _cancel(stop)
        consume(path)
        _cancel(stop)
        if not source.exists():
            path.rename(source)


def _agility(archive, folder, spec):
    if player.digest(archive) != AGILITY_ID:
        raise ValueError("Microsoft Direct3D package verification failed.")
    from .package_storage import ordinary_path
    ordinary_path(folder, missing=True)
    folder.mkdir(exist_ok=True)
    ordinary_path(folder)
    with zipfile.ZipFile(archive) as bundle:
        for name, pin in spec["agilityFiles"].items():
            member = ("build/native/bin/x64/" if name.endswith(".dll") else "") + name
            path = folder / name
            with path.open("xb") as out:
                out.write(bundle.read(member))
            if not player.exact(path, pin):
                raise ValueError("Direct3D dependency verification failed for " + name)


def stage_sources(target, root, result, progress, stop):
    from tools import runner_adapter as adapter
    url, original, patched = RECIPES[target]
    spec = requirements(target, RUNNER_PROFILES[target][0])
    source = root / "source"
    _obtain(source_name(target), url, lambda z: _unpack(z, source, original, stop), progress, stop)
    progress("Checking the startup dispatcher and early private archive selection…")
    adapter.adapt(source, target)
    if adapter.tree_id(source) != patched:
        raise ValueError("Adapted source differs from the reviewed build. Restore Studio and retry.")
    _obtain("VISE-0.9.7-source.zip", VISE,
            lambda z: _unpack(z, root / "sdk", SDK_ID, stop, headers=True), progress, stop)
    _obtain(AGILITY_PACKAGE, AGILITY, lambda z: _agility(z, result / "D3D12", spec), progress, stop)


def _environment(progress, stop, install):
    """Reuse a working release compiler first. Setup requires separate informed consent."""
    from tools import setup_sources as setup
    setup.cache().mkdir(parents=True, exist_ok=True)
    env = setup.build_environment()
    for key in ("RUSTUP_TOOLCHAIN", "CARGO_TARGET_DIR", "RUSTUP_DIST_SERVER", "RUSTUP_UPDATE_ROOT",
                "DXC", "CC", "CXX", "AR"):
        env.pop(key, None)
    channel = RUST + "-" + TRIPLE
    progress("Checking the Windows x64 compiler…")

    def ready():
        try:
            return all(setup.run([shutil.which(tool, path=env["PATH"]) or tool, "--version"], env, 20)
                       .startswith(tool + " " + RUST + " ") for tool in ("rustc", "cargo"))
        except (ValueError, OSError, subprocess.SubprocessError):
            return False

    if not ready():
        env["RUSTUP_TOOLCHAIN"] = channel
    if not ready():
        _cancel(stop)
        if not install:
            raise ValueError("A local source build requires Rust " + RUST + " for Windows x64.")
        progress("Setting up the minimal Rust toolchain…")
        rustup = shutil.which("rustup", path=env["PATH"])
        if rustup:
            setup.run([rustup, "toolchain", "install", channel, "--profile", "minimal", "--no-self-update"], env)
        else:
            exe = setup.installer("rustup-init.exe", progress)
            setup.run([str(exe), "-y", "--no-modify-path", "--profile", "minimal",
                       "--default-toolchain", channel], env)
            env["PATH"] = setup.build_environment()["PATH"]
        if not ready():
            raise ValueError("Rust setup did not finish. Check your connection and retry.")
    _cancel(stop)
    rustup = shutil.which("rustup", path=env["PATH"])
    if rustup and not env.get("RUSTUP_TOOLCHAIN"):
        # Keep the verified compiler even when a source manifest names another version.
        env["RUSTUP_TOOLCHAIN"] = setup.run([rustup, "show", "active-toolchain"], env, 20).split()[0]
    probe = [sys.executable, "-I", "-B", str(setup.ROOT / "tools/build_preflight.py"), "encoder"]
    progress("Checking the Microsoft linker and Windows SDK…")
    try:
        setup.run(probe, env)
    except ValueError as exc:
        if not install or "BLOCKED | Rust target / MSVC linker / Windows SDK" not in str(exc):
            raise
        _cancel(stop)
        setup.setup_msvc(env, progress)
        _cancel(stop)
        setup.run(probe, env)
    return env


def _compile(root, binary, env, progress, stop):
    from tools import setup_sources as setup
    cargo = shutil.which("cargo", path=env["PATH"])
    if not cargo:
        raise ValueError("Cargo is unavailable. Retry preparation.")
    env.update(VISE_STARTUP_SOURCE=str(root / "sdk"), CARGO_TARGET_DIR=str(root / "output"),
               CARGO_ENCODED_RUSTFLAGS="\x1f".join(f"--remap-path-prefix={path}=/forge-build"
                   for folder in (root, Path.home()) for path in (folder, folder.as_posix())))
    command = [cargo, "build", "--release", "--locked", "--target", TRIPLE,
               "-p", "larp", "--bin", binary, "-j", str(min(6, os.cpu_count() or 2))]
    for offline in (True, False):
        _cancel(stop)
        progress("Building with cached dependencies…" if offline else "Fetching required locked crates and building…")
        with (root / "build.log").open("w+b") as log:
            with subprocess.Popen(command + (["--offline"] if offline else []), cwd=root / "source",
                                  env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=setup.HIDDEN) as proc:
                pending = False
                while proc.poll() is None:
                    try:
                        proc.wait(1)
                    except subprocess.TimeoutExpired:
                        if stop() and not pending:
                            pending = True
                            progress("Waiting for the compiler to release its files before cancelling…")
            _cancel(stop)
            if not proc.returncode:
                return
            log.seek(0)
            output = log.read().decode("utf-8", "replace")
            if offline and ("--offline" in output or "offline mode" in output):
                continue
            raise ValueError("Runner build failed. Check free space and the Windows SDK in Details.\n"
                             + output[max(0, output.find("error:")):][:3500] + "\n" + output[-1200:])


def collect(root, result, target):
    """Only copy reviewed runtime names, never the source tree, caches, or debug symbols."""
    revision, binary, _ = RUNNER_PROFILES[target]
    spec = requirements(target, revision)
    exe = result / (binary + ".exe")
    shutil.copyfile(root / "output" / TRIPLE / "release" / exe.name, exe)
    data = exe.read_bytes()
    if player.executable_architecture(exe) != "x64" or not all(m in data for m in MARKERS):
        raise ValueError("The compiled player lacks the startup bridge or early archive support.")
    shaders = {}
    for name in spec["shaderFiles"]:
        dest = result / "shader-replace" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / "source/target/shader-replace" / name, dest)
        shaders[name] = player.digest(dest)
    manifest = result / MANIFEST
    manifest.write_text(json.dumps(dict(schema=1, revision=revision, agilityPackage=spec["agilityPackage"],
                                        shaderSha256=shaders), sort_keys=True), encoding="utf-8")
    if runtime_errors(result, spec, revision):
        raise ValueError("The new player's Direct3D or shader inventory failed verification.")
    return dict(schema=1, target=target, recipe=recipe(target), host=player.digest(exe),
                manifest=player.digest(manifest))


def _receipt(record, target):
    player.regular(record)
    if record.stat().st_size > 2048:
        raise ValueError("Invalid local runner build record.")
    data = json.loads(record.read_bytes())
    if (not isinstance(data, dict) or data.get("schema") != 1 or data.get("target") != target
            or data.get("recipe") != recipe(target)
            or not all(isinstance(data.get(k), str) and len(data[k]) == 64
                       and all(c in "0123456789abcdef" for c in data[k]) for k in ("host", "manifest"))):
        raise ValueError("The local build record does not match this recipe.")
    if "component" in data:
        from .player_component import review
        pin = review(target)
        if not pin or (pin.archive, pin.host, pin.manifest) != (data["component"], data["host"], data["manifest"]):
            raise ValueError("This player package is out of date. Recheck the original folder in Runner setup.")
    return data


def matches(exe, fingerprint, target):
    """A local build receipt is evidence of preparation only. Approval is separate."""
    if target not in RECIPES or exe.parent.name != "Player":
        return False
    try:
        record = _receipt(pointer(target), target)
        return (fingerprint == record["host"] and exe.name == RUNNER_PROFILES[target][1] + ".exe"
                and player.exact(exe.parent / MANIFEST, record["manifest"]))
    except (OSError, ValueError, TypeError):
        return False


def _cache(target):
    relative = Path("RunnerBuilds") / recipe(target)
    current = workspace() / relative
    legacy = home() / relative
    if not current.exists() and pointer(target).is_file() and legacy.is_dir():
        return legacy  # cached() still verifies the local receipt and every file.
    return current


def cached(target, expected=None):
    """Do not consult a manifest supplied alongside an unknown binary for trust."""
    record = _receipt(pointer(target), target)
    folder = _cache(target)
    player.regular(folder)
    revision, binary, _ = RUNNER_PROFILES[target]
    exe = folder / (binary + ".exe")
    spec = requirements(target, revision)
    if ((expected is not None and record["host"] != expected)
            or not player.exact(exe, record["host"])
            or not player.exact(folder / MANIFEST, record["manifest"])
            or runtime_errors(folder, spec, revision)):
        raise ValueError("Cached runner files changed. Check the build cache before retrying.")
    return record


def runtime_names(target):
    revision, binary, _ = RUNNER_PROFILES[target]
    spec = requirements(target, revision)
    names = [binary + ".exe", MANIFEST]
    names.extend("D3D12/" + n for n in spec["agilityFiles"])
    names.extend("shader-replace/" + n for n in spec["shaderFiles"])
    return names


def copy_build(target, expected, folder, stop):
    cached(target, expected)
    for name in runtime_names(target):
        _cancel(stop)
        src = _cache(target) / name
        player.regular(src)
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as input_file, path.open("xb") as out:
            shutil.copyfileobj(input_file, out)
    player.inspect_host(folder / (RUNNER_PROFILES[target][1] + ".exe"), expected, built=target)


def prepare(stock, fingerprint, *, consent, install, progress, cancelled):
    """Stage an unapproved host only. No profile change, game access or host launch."""
    from . import managed_player, runners
    import workspace_paths
    if not consent:
        raise PermissionError("Confirm the source preparation and downloads first.")
    target = managed_player.check_source(stock, fingerprint)
    managed_player.check_workspace(stock, workspace_paths.root(runners.HOME))
    _cancel(cancelled)
    pointer_file = pointer(target)
    player.regular(pointer_file)
    if pointer_file.is_file():
        progress("Verifying the previously compiled player…")
        return cached(target)
    if not possible(target):
        raise ValueError("Reviewed source unavailable. No installation was changed.")
    dest = _cache(target)
    player.regular(dest)
    scratch = workspace()
    scratch.mkdir(exist_ok=True, parents=True)
    from .package_storage import require_space
    require_space(scratch, 4 * 1024**3, "local runner build")
    with tempfile.TemporaryDirectory(dir=scratch, prefix="src-") as tmp:
        root = Path(tmp)
        result = root / "Player"
        result.mkdir()
        stage_sources(target, root, result, progress, cancelled)
        _cancel(cancelled)
        env = _environment(progress, cancelled, install)
        _cancel(cancelled)
        _compile(root, RUNNER_PROFILES[target][1], env, progress, cancelled)
        _cancel(cancelled)
        progress("Checking the new executable, Direct3D and shader files…")
        record = collect(root, result, target)
        return install_cache(stock, fingerprint, root, record, cancelled)


def install_cache(stock, fingerprint, root, record, cancelled):
    """Commit a complete unapproved inventory or restore the original state."""
    from . import managed_player, library
    target = record["target"]
    result = root / "Player"
    dest, receipt = _cache(target), pointer(target)
    # The small trust record stays local. Both atomic renames must be
    # on their own destination volumes, including an external workspace.
    home().mkdir(parents=True, exist_ok=True)
    with library.locked(), tempfile.TemporaryDirectory(dir=home(), prefix=".receipt-") as temp:
        pending = Path(temp) / "build.json"
        pending.write_text(json.dumps(record), encoding="utf-8")
        _receipt(pending, target)
        _cancel(cancelled)
        if managed_player.check_source(stock, fingerprint) != target:
            raise ValueError("The original installation changed. Select it again.")
        player.regular(receipt)
        player.regular(dest)
        if receipt.exists():
            return cached(target, record["host"])
        if dest.exists():
            raise ValueError("Unrecognized runner build folder. Check the local cache before retrying.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        result.rename(dest)
        try:
            pending.rename(receipt)
            try:
                _cancel(cancelled)
                return cached(target, record["host"])
            except BaseException:
                receipt.rename(pending)
                raise
        except BaseException:
            dest.rename(result)
            raise
