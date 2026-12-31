# SPDX-License-Identifier: GPL-3.0-only
"""Validate LMB's split launcher and prepare an isolated vendor Native Setup output.

The release inventory describes the launcher and its DLLs. A second manifest
describes the locally generated title. Neither is a publisher signature.
"""
import json
from pathlib import Path
import re

from . import graphics_runtime as dx, player, runner_manifest
from .compatibility import TITLE
from .package_storage import ordinary_path

LAUNCHER = "larp-launcher.exe"
HOST = "larp.exe"
RELEASE = "release-manifest.json"
OUTPUT = "larp-manifest.json"
RUNTIME = "larp_runtime.dll"
HAL = "larp_hal.dll"
CORE = "D3D12/D3D12Core.dll"
LIBRARIES = ("SDL3.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll",
             "dstorage.dll", "dstoragecore.dll", CORE)
INCOMPLETE = "LMB Moonshot needs Native Setup. Select the complete launcher folder or a verified direct installation."
_BAD = "Incomplete LMB Moonshot package. Restore the original distribution."
_INVALID = "LMB Native Setup failed integrity checks. Verify the installation in the LMB launcher."


def _ordinary(path, limit=512 * 1024**2):
    ordinary_path(path)
    player.regular(path)
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Missing or incomplete Moonshot file: {path.name}. Restore the original package.")
    return path


def _document(path):
    raw = _ordinary(path, runner_manifest.LIMIT).read_bytes()
    try:
        doc = json.loads(raw, object_pairs_hook=runner_manifest._unique)
    except (ValueError, RecursionError):
        raise ValueError("Unreadable LMB Moonshot manifest.") from None
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        raise ValueError("Unsupported LMB Moonshot manifest format.")
    return raw, doc


def _x64(path):
    if player.executable_architecture(_ordinary(path)) != "x64":
        raise ValueError(f"LMB requires an intact x64 component: {path.name}.")


def distribution(folder):
    raw, doc = _document(folder / RELEASE)
    version, files = runner_manifest.parse(raw)
    runner_manifest.scoped(files, LAUNCHER)
    if doc.get("package_format") != "moonshot-v1" or not version or len(files) > 256:
        raise ValueError("Unsupported LMB Moonshot package format.")
    if doc.get("abi_version") != "larp-abi-1":
        raise ValueError("Unsupported LMB HAL interface. Keep your existing runner profile.")
    components = doc.get("components")
    if not isinstance(components, dict) or any(
            not isinstance(components.get(n), dict) or components[n].get("abi_version") != doc["abi_version"]
            for n in ("runtime", "launcher", "hal")):
        raise ValueError("The LMB runtime, launcher and HAL interfaces do not match.")
    if not set((LAUNCHER, "tools/larp-convert.exe", "tools/" + HAL,
                "tools/" + RUNTIME, *LIBRARIES)).issubset(files):
        raise ValueError(_BAD)
    return version, files


def _verify(file, expected):
    if not player.exact(_ordinary(file), expected):
        raise ValueError(f"Moonshot SHA-256 mismatch: {file.name}. Restore the matching original files.")


def _graphics(runtime, core):
    decl = dx.exports(runtime)
    if not decl or decl[1].replace(b"/", b"\\").lower() not in (b".\\d3d12\\", b"d3d12\\"):
        raise ValueError("Unsupported LMB Direct3D SDK declaration.")
    if dx.exports(core, core=True) != decl[0]:
        raise ValueError(f"LMB requires Direct3D SDK {decl[0]}. Restore its matching D3D12 folder.")
    dx.prerequisites(runtime, runtime_root=core.parent.parent)
    return decl[0]


def check_package(folder):
    version, files = distribution(folder)
    for name in (LAUNCHER, "tools/larp-convert.exe", "tools/" + RUNTIME, "tools/" + HAL, *LIBRARIES):
        path = folder / name
        _verify(path, files[name])
        _x64(path)
    return version, _graphics(folder / "tools" / RUNTIME, folder / CORE)


def inspect(executable):
    """Check both inventories before allowing a local, path-bound trust decision."""
    folder = executable.parent
    if executable.name.casefold() != HOST:
        raise ValueError(INCOMPLETE)
    version, pins = distribution(folder)
    _, doc = _document(folder / OUTPUT)
    checksum = _ordinary(folder / "larp-manifest.sha256", 128).read_bytes().strip()
    if checksum != player.digest(folder / OUTPUT).encode("ascii"):
        raise ValueError(_INVALID)
    flags = doc.get("flags")
    inputs = doc.get("input_sha256")
    outputs = doc.get("output_sha256")
    if (not isinstance(flags, dict) or not isinstance(inputs, dict) or not isinstance(outputs, dict)
            or not all(flags.get(k) is True for k in ("direct_boot", "runtime_staged", "readonly_text"))
            or inputs.get("title_exe") != TITLE or not {HOST, RUNTIME, HAL, "larp-game-dir.txt"} <= outputs.keys()
            or len(outputs) > 256):
        raise ValueError(_INVALID)
    result = {key: folder / key for key in (RELEASE, OUTPUT, "larp-manifest.sha256")}
    runner_manifest.scoped(outputs, HOST)
    for key, pin in outputs.items():
        if not isinstance(pin, str) or not re.fullmatch(r"[a-f0-9]{64}", pin):
            raise ValueError(_INVALID)
        if key in (HOST, HAL, RUNTIME, "larp-game-dir.txt", "static_byte_patches.json"):
            _verify(folder / key, pin)
            result[key] = folder / key
    for name in (RUNTIME, HAL):
        if not any(k in pins and pins[k] == outputs[name] for k in
                   ("tools/" + name, "tools/" + name.replace(".dll", "_znver5.dll"))):
            raise ValueError("LMB runtime differs from its release. Repeat Native Setup in a separate folder.")
    for name, pin in pins.items():
        if name in LIBRARIES or (name.startswith(("bin/fsr/", "bin/streamline/", "bin/xess/"))
                                 and name.endswith(".dll")):
            _verify(folder / name, pin)
            result[name] = folder / name
    for name in (HOST, RUNTIME, HAL, *LIBRARIES):
        _x64(result[name])
    if HAL not in dx.imports(executable):
        raise ValueError("LMB direct boot does not import the expected HAL.")
    data = result[RUNTIME].read_bytes()
    if not all(token in data for token in (b"LARP_NO_MODS", b"LARP_GAME_DIR", b"LARP_DATA_DIR",
                                           b"LARP_CACHE_DIR", b"LARP_CONFIG", b"native mod loader")):
        raise ValueError("LMB runtime lacks the required private paths or native mod interface.")
    _graphics(result[RUNTIME], result[CORE])
    return version, result



def pending(selected):
    path = Path(selected).absolute()
    folder = path.parent if path.name.casefold() == LAUNCHER else path
    if ((folder / LAUNCHER).is_file() and (folder / RELEASE).is_file() and
            (folder / "tools/larp-convert.exe").is_file() and (folder / "tools" / RUNTIME).is_file()
            and not (folder / HOST).exists()):
        return folder
    return None


def _inventory(folder, cancelled):
    from .managed_player import _cancel
    version, files = distribution(folder)
    if len(files) > 256:
        raise ValueError(_BAD)
    for name, pin in files.items():
        _cancel(cancelled)
        if not re.fullmatch(r"[a-zA-Z0-9._+/-]+", name) or any(player.reserved(p) for p in name.split("/")):
            raise ValueError(_BAD)
        _verify(folder / name, pin)
    return version, files


def plan(folder, cancelled):
    """Metadata and local integrity only. No components are run during discovery."""
    from . import runner_release
    receipt = player.digest(_ordinary(folder / RELEASE, runner_manifest.LIMIT))
    version, files = _inventory(folder, cancelled)
    _, sdk = check_package(folder)
    published = False
    try:
        for tag, _, assets in runner_release._assets("lmb", version):
            if tag.removeprefix("v") == version:
                published = runner_release._publisher_inventory(
                    "lmb", assets, files, runner_release._release_reader("lmb", tag, cancelled),
                    program=LAUNCHER)
                break
    except runner_release._NoChecksum:
        pass  # The user must explicitly trust the exact local installation.
    _verify(folder / RELEASE, receipt)
    size = sum((folder / f).stat().st_size for f in files)
    return folder, receipt, version, sdk, published, size


def _copy_verified(src, dst, pin):
    import shutil
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as stream, dst.open("xb") as output:
        shutil.copyfileobj(stream, output)
    _verify(dst, pin)


def _vendor_setup(staging, output, title, cancelled):
    import os
    import subprocess
    from .managed_player import _cancel
    from .platform_support import no_window_flags
    tools = staging / "tools"
    tool = tools / "larp-convert.exe"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("LARP_", "VISE_", "LMB_"))}
    for key in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
        (staging / key).mkdir()
        env[key] = str(staging / key)
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    for args in (["convert", "--game-dir", str(title.parent), "--title-exe", str(title),
                  "--tools-dir", str(tools), "--direct-boot", "--readonly-text",
                  "--tls-mode", "keep-index0", "--skip-shaders", "--skip-textures"], ["verify"]):
        _cancel(cancelled)
        try:
            subprocess.run([str(tool), *args, "--out-dir", str(output), "--rehost-http", "--rehost-bink"],
                           cwd=staging, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=300, check=True, creationflags=no_window_flags())
        except subprocess.SubprocessError as exc:
            raise ValueError(f"LMB Native Setup ({args[0]}) failed. Check the original game and LMB files.") from exc


def _source_title(title):
    # Existing read-only game views may already share this source on NTFS.
    # No links are permitted in the toolset or the executable we install.
    ordinary_path(title)
    if (not title.is_absolute() or title.resolve() != title or not title.is_file()
            or player.digest(title) != TITLE):
        raise ValueError("The original game executable differs from the verified source.")


def _destination(folder, receipt, title):
    import hashlib
    from . import source_player
    identity = "\n".join((str(folder.resolve()).casefold(), receipt, str(title.resolve()).casefold(), TITLE))
    return source_player.workspace() / "NativePlayers" / hashlib.sha256(identity.encode()).hexdigest()[:32]


def _reserve(size, title):
    return size + 2 * title.stat().st_size + 128 * 1024**2


def space_message(reviewed, title):
    folder, receipt, _, _, _, size = reviewed
    if _destination(folder, receipt, title).exists():
        return "Studio will check the existing private player for reuse."
    return f"Allow {_reserve(size, title) / 1024**2:,.0f} MiB in the workspace for preparation, including temporary files."


def prepare(reviewed, title, *, consent, cancelled):
    """Isolate the vendor conversion, verify and atomically publish a private title."""
    import tempfile
    from . import filesystem, managed_player, shared_game
    from .package_storage import require_space
    if consent is not True:
        raise PermissionError("Confirm the LMB installation before running Native Setup.")
    folder, receipt, version, _, _, _ = reviewed
    _verify(folder / RELEASE, receipt)
    current, files = _inventory(folder, cancelled)
    if current != version or folder != pending(folder):
        raise ValueError("The LMB package changed. Select the folder again.")
    if title.name.lower() != "game_scarlett_master.exe":
        raise ValueError("Select the original game installation.")
    _source_title(title)
    dest = _destination(folder, receipt, title)
    parent = dest.parent
    ordinary_path(parent, missing=True)
    if (parent.resolve().is_relative_to(folder.resolve()) or
            parent.resolve().is_relative_to(title.parent.resolve())):
        raise ValueError("Choose a workspace outside the game and runner folders.")
    if filesystem.volume_info(parent)[0].upper() != "NTFS":
        raise ValueError("LMB Native Setup requires a local NTFS workspace.")
    parent.mkdir(exist_ok=True, parents=True)
    ordinary_path(dest, missing=True)
    if dest.exists():
        _verify(dest / RELEASE, receipt)
        inspect(dest / HOST)
        check_source(dest / HOST, title.parent)
        return dest / HOST
    size = sum((folder / f).stat().st_size for f in files)
    require_space(parent, _reserve(size, title), "LMB Native Setup")
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        staging = Path(tmp)
        output = staging / "direct"
        held = [title, folder / RELEASE]
        for name, pin in files.items():
            managed_player._cancel(cancelled)
            # Do not even stage either shader/texture baker.
            if name.startswith("tools/") and "baker" not in name.casefold():
                _copy_verified(folder / name, staging / name, pin)
                held.append(staging / name)
        with shared_game.shared_file_handles(held):
            _verify(folder / RELEASE, receipt)
            _source_title(title)
            for path in held[2:]:
                _verify(path, files[path.relative_to(staging).as_posix()])
            _vendor_setup(staging, output, title, cancelled)
        _copy_verified(folder / RELEASE, output / RELEASE, receipt)
        for name, pin in files.items():
            managed_player._cancel(cancelled)
            if name in (*LIBRARIES, "LICENSE", "THIRD-PARTY.txt", "README.txt") or name.startswith(
                    ("bin/fsr/", "bin/streamline/", "bin/xess/")):
                _copy_verified(folder / name, output / name, pin)
        inspect(output / HOST)
        check_source(output / HOST, title.parent)
        managed_player._cancel(cancelled)
        output.rename(dest)
    return dest / HOST


def check_source(exe, source):
    supplied = _ordinary(exe.parent / "larp-game-dir.txt", 32768).read_text("utf-8-sig").strip()
    if Path(supplied) != source or not source.is_absolute():
        raise ValueError("LMB and Studio point to different game files. Repeat Native Setup for this installation.")


def launch_arguments(exe, source, env, arguments):
    # The shared configuration stores the original title at index 1. Only the
    # classic runner accepts the wrapper CLI. Direct boot runs the staged host.
    check_source(exe, source)
    if (arguments[:3] != ["run", str(source / "game_scarlett_master.exe"), "--execute"]
            or arguments[3:4] not in ([], ["--"])):
        raise ValueError("Incompatible launcher options. Use Studio's direct LMB session.")
    for key in list(env):
        if key.upper() in ("LARP_PC_DSTORAGE", "LARP_TTPF_PACKS", "LARP_NO_MODS"):
            del env[key]
    env.update(LARP_GAME_DIR=str(source), LARP_SHADER_PACK_ONLY="0")
    return arguments[4:]
