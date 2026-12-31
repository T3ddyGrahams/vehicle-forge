# SPDX-License-Identifier: GPL-3.0-only
"""Application-local Direct3D for a confirmed x64 runner. Discovery never runs an image."""
from dataclasses import dataclass
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import tempfile

from . import player, runner_dependencies, source_player
from .package_storage import ordinary_path, require_space
from .runtime_capability import imported_libraries, sdk_exports

CORE = "D3D12Core.dll"
FILES = (CORE, "LICENSE.txt", "LICENSE-CODE.txt")
PACKAGE = source_player.AGILITY_PACKAGE
# Size of the runtime and notices in the pinned Microsoft archive, before allocation rounding.
RUNTIME_BYTES = 4874024 + 13152 + 1093
ARCHIVE_BYTES = 35006223


def exports(path, *, core=False):
    """Read only mapped PE sections. Machine, sizes and data exports are checked separately."""
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size < 64:
            return None
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            return sdk_exports(image, core=core)


def system_directory():
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if 0 < ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf)) < len(buf):
            return Path(buf.value)
    return None


VC_REDIST = "https://aka.ms/vc14/vc_redist.x64.exe"
_VC = re.compile(r"(?:msvcp140(?:_[a-z0-9_]+)?|vcruntime140(?:_1)?|concrt140|vcomp140)\.dll")
_WINDOWS = {"d3d12.dll", "d3dcompiler_47.dll", "dxgi.dll", "ucrtbase.dll"}


def imports(path):
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size < 64:
            return ()
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            return imported_libraries(image)


def prerequisites(exe, *, runtime_root=None):
    """Check only statically needed files. Never trust a DLL in cwd, PATH or the workspace."""
    system = system_directory()
    if not system:
        return
    pending = list(imports(exe))
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen or not (_VC.fullmatch(name) or name in _WINDOWS):
            continue
        seen.add(name)
        local, inbox = (runtime_root or exe.parent) / name, system / name
        if os.path.lexists(local):
            ordinary_path(local)
            if not local.is_file() or player.executable_architecture(local) != "x64":
                raise ValueError(f"Damaged or incompatible local {name}. Restore the runner's x64 files.")
            selected = local
        else:
            if not inbox.is_file() or player.executable_architecture(inbox) != "x64":
                if name in _WINDOWS:
                    raise ValueError(f"Windows runtime {name} is missing or damaged. Install Windows updates and retry.")
                raise ValueError(f"Microsoft Visual C++ x64 is missing or damaged ({name}). "
                                 "Install or repair the Microsoft runtime, then rescan.")
            selected = inbox
        if _VC.fullmatch(name) and len(seen) <= 24:
            pending.extend(imports(selected))


def system_version():
    system = system_directory()
    try:
        if system:
            return exports(system / CORE, core=True) or 0
    except (OSError, ValueError):
        pass
    return 0


def directory(exe, raw):
    """SDK paths are relative to the process image. Never use cwd, PATH or absolute paths."""
    value = os.fsdecode(raw).replace("\\", "/")
    error = "Invalid Direct3D SDK path. Restore the original runner or use a separate player."
    if value.startswith("/") or ":" in value or not value:
        raise ValueError(error)
    parts = value.rstrip("/").split("/")
    if parts[0] == ".":
        parts.pop(0)
    folder = exe.parent
    ordinary_path(folder)
    for part in parts:
        if (not part or part.endswith((".", " ")) or player.reserved(part)
                or not re.fullmatch(r"[\w. -]+", part) or part.casefold() in ("mods", "plugins", "scripts")):
            raise ValueError(error)
        folder /= part
        if os.path.lexists(folder):
            ordinary_path(folder)
            if not folder.is_dir():
                raise ValueError(error)
    return folder


def package_spec(version):
    """Select by declared SDK generation. Do not guess a package from a runner release."""
    profiles = json.loads(runner_dependencies.INVENTORY.read_bytes())["profiles"]
    for entry in profiles.values():
        release = entry.get("agilityPackage", "")
        if ("D3D12-" + release + ".nupkg" == PACKAGE and release.split(".")[1] == str(version)
                and set(entry["agilityFiles"]) == set(FILES)):
            return entry
    return None


@dataclass(frozen=True)
class Repair:
    folder: Path
    version: int
    reason: str
    replace: bool = False

    def summary(self):
        return f"{self.reason} Studio will prepare Microsoft Direct3D {self.version} for this runner."


def _receipt(exe, folder):
    key = hashlib.sha256(os.fsencode(str(exe)) + b"\0" + os.fsencode(str(folder))).hexdigest()
    return source_player.workspace() / "GraphicsReceipts" / (key + ".json")


def _identity(core):
    stat = core.stat()
    return [stat.st_dev, stat.st_ino, stat.st_ctime_ns if os.name == "nt" else 0]


def owned(exe, folder):
    """Only reclaim a previously installed, still identical file object on a damaged install."""
    try:
        path = _receipt(exe, folder)
        ordinary_path(path)
        if not path.is_file() or path.stat().st_size > 2048:
            return False
        row = json.loads(path.read_bytes())
        return ((folder / CORE).stat().st_ino != 0 and row.get("package") == source_player.AGILITY_ID
                and row.get("owner") == player.digest(exe)
                and row.get("identity") == _identity(folder / CORE))
    except (OSError, ValueError, AttributeError):
        return False


def inspect(exe, *, expected=None, require_local=False):
    """Return a repair plan or None. Raise on unsafe paths and foreign runtime conflicts."""
    exe = Path(exe)
    ordinary_path(exe)
    prerequisites(exe)
    declared = exports(exe)
    if not declared:
        # Keep prior integrity checks for launchers without application-local exports.
        if expected and (exe.parent / "D3D12").exists():
            ordinary_path(exe.parent / "D3D12")
            for name, pin in expected.items():
                if name.lower().endswith(".dll") and not player.exact(exe.parent / "D3D12" / name, pin):
                    raise ValueError("Restore the original Direct3D files or use a separate player.")
        return None
    version, raw = declared
    folder = directory(exe, raw)
    core = folder / CORE
    spec = package_spec(version)
    if os.path.lexists(core):
        ordinary_path(core)
        player.regular(core)
        if not core.is_file():
            raise ValueError("Invalid Direct3D runtime location. Choose a separate player.")
        actual = exports(core, core=True)
        if actual == version:
            if spec and player.exact(core, spec["agilityFiles"][CORE]):
                if require_local and not all(player.exact(folder / n, pin)
                                             for n, pin in spec["agilityFiles"].items()):
                    return Repair(folder, version, "Incomplete Direct3D package.")
                return None
            if not spec and not expected and folder == exe.parent / "D3D12":
                # Portable releases with bundled files bind them in the runner inventory.
                return None
            reason = "Direct3D runtime integrity check failed."
        elif actual is None:
            reason = "Damaged or incompatible x64 Direct3D runtime."
        else:
            reason = f"Direct3D SDK version mismatch. Runner requests {version}, found {actual}."
        if not spec or not owned(exe, folder):
            raise ValueError(reason + " Restore the original runtime or choose a separate player. Existing files were kept.")
        return Repair(folder, version, reason, replace=True)
    inbox = system_version()
    if inbox >= version and not require_local:
        return None
    if not inbox:
        system = system_directory()
        if system and not (system / CORE).is_file():
            raise ValueError("Windows lacks the Direct3D 12 Agility loader. Update Windows and retry setup.")
    if not spec:
        raise ValueError(f"Missing Microsoft Direct3D SDK {version}. No verified package for this version. "
                         "Restore the complete runner distribution or update Windows.")
    return Repair(folder, version, f"Missing {CORE}.")


def cache_ready():
    for root in source_player._input_roots():
        archive = root / PACKAGE
        if archive.is_file():
            ordinary_path(archive)
            return archive.stat().st_size == ARCHIVE_BYTES and player.exact(archive, source_player.AGILITY_ID)
    return False


def _commit_no_replace(path, dest):
    """Use a no-replace rename on Windows, or an exclusive link on POSIX test hosts."""
    if os.name == "nt":
        path.rename(dest)
    else:
        os.link(path, dest)
        path.unlink()


def _install(exe, task, staged, spec, host_hash, cancelled, require_local):
    folder = task.folder
    core = folder / CORE
    pins = spec["agilityFiles"]
    receipt = _receipt(exe, folder)
    ordinary_path(receipt.parent.parent, missing=True)
    receipt.parent.parent.mkdir(exist_ok=True)
    ordinary_path(receipt.parent.parent)
    ordinary_path(receipt.parent, missing=True)
    receipt.parent.mkdir(exist_ok=True)
    ordinary_path(receipt.parent)
    player.regular(receipt)
    if player.digest(exe) != host_hash or inspect(exe, require_local=require_local) != task:
        raise ValueError("Runner files changed during graphics preparation. Scan again.")
    # No writing through a redirected directory. Check each segment after creation as well.
    location = exe.parent
    for part in folder.relative_to(location).parts:
        location /= part
        location.mkdir(exist_ok=True)
        ordinary_path(location)
    for name in FILES[1:]:
        dest = folder / name
        if os.path.lexists(dest) and not player.exact(dest, pins[name]):
            raise ValueError("Direct3D notices conflict with existing files. Use a separate player.")
    source_player._cancel(cancelled)
    added = []
    backup = None
    try:
        for name in (*FILES[1:], CORE):
            dest = folder / name
            ordinary_path(folder)
            if name == CORE and task.replace:
                if not owned(exe, folder) or inspect(exe, require_local=require_local) != task:
                    raise ValueError("The graphics files changed. Check this installation again.")
                # Retain the previous bytes through commit so failures can roll back.
                backup = staged.parent / "previous"
                dest.rename(backup)
            elif player.exact(dest, pins[name]):
                continue
            _commit_no_replace(staged / name, dest)
            added.append(dest)
        if (not all(player.exact(folder / n, pin) for n, pin in pins.items())
                or exports(core, core=True) != task.version or player.digest(exe) != host_hash):
            raise ValueError("Direct3D validation failed. Check this installation again.")
        with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
            record = Path(tmp) / "ready"
            record.write_text(json.dumps(dict(package=source_player.AGILITY_ID,
                owner=host_hash, identity=_identity(core))), encoding="utf-8")
            record.replace(receipt)
    except BaseException:
        for path in reversed(added):
            if player.exact(path, pins[path.name]):
                path.unlink()
        if backup and backup.is_file() and not os.path.lexists(core):
            _commit_no_replace(backup, core)
        raise


def prepare(exe, host_hash, progress, cancelled, *, expected=None, allow_download=True,
            require_local=False, check_idle=None):
    """Call under the runner lock, only for a trusted exact pairing, never during discovery."""
    exe = Path(exe)
    task = inspect(exe, expected=expected, require_local=require_local)
    if task is None:
        return False
    if player.digest(exe) != host_hash:
        raise ValueError("The runner changed. Review it in Runner setup before repair.")
    if check_idle:
        check_idle()
    cached = cache_ready()
    if not allow_download and not cached:
        raise ValueError(task.reason + " Open Runner setup to prepare the official Microsoft runtime.")
    spec = package_spec(task.version)
    progress(task.summary())
    if not cached:
        cache = source_player.inputs()
        ordinary_path(cache.parent, missing=True)
        cache.parent.mkdir(exist_ok=True)
        ordinary_path(cache, missing=True)
        cache.mkdir(exist_ok=True)
        ordinary_path(cache)
        require_space(cache, ARCHIVE_BYTES, "Microsoft Direct3D download")
    require_space(exe.parent, 2 * RUNTIME_BYTES, "Direct3D runtime")
    source_player._cancel(cancelled)
    try:
        with tempfile.TemporaryDirectory(dir=exe.parent, prefix=".vf-graphics-") as tmp:
            staged = Path(tmp) / "D3D12"
            source_player._obtain(PACKAGE, source_player.AGILITY if allow_download else None,
                                  lambda p: source_player._agility(p, staged, spec), progress, cancelled)
            source_player._cancel(cancelled)
            if check_idle:
                check_idle()
            _install(exe, task, staged, spec, host_hash, cancelled, require_local)
    except PermissionError as exc:
        raise ValueError("Cannot write the runner graphics folder. Choose a writable installation "
                         "or the separate managed player in Runner setup.") from exc
    progress(f"Microsoft Direct3D SDK {task.version} verified.")
    return True


def diagnostic(tail):
    """Explain a terminal initialization failure, not an intermediate adapter probe."""
    text = tail.decode("utf-8", "replace").casefold()
    # A rejected adapter followed by a working device is normal on hybrid laptops.
    for marker in ("created d3d12 device", "d3d12 device ready", "d3d12 device created",
                   "d3d12 initialized", "presenting frames"):
        text = text.rpartition(marker)[2]
    missing = r"(?:missing|not found|cannot find|could not load|failed to load|not installed)"
    if re.search(r"(?:msvcp140|vcruntime140)[\w]*\.dll.{0,70}"+missing, text) or re.search(
            missing+r".{0,70}(?:msvcp140|vcruntime140)[\w]*\.dll", text):
        return "Missing Visual C++ x64 runtime. Open Runner setup for the Microsoft installer."
    if re.search(missing+r".{0,40}d3d12core\.dll|d3d12core\.dll.{0,40}"+missing, text):
        return "Missing application-local D3D12Core.dll. Repair Direct3D in Runner setup."
    if "0x887e0003" in text or "d3d12_error_invalid_redist" in text:
        return ("Direct3D 12 rejected the Agility SDK configuration (0x887E0003). "
                "Check the SDK version, relative folder and runtime files in Runner setup.")
    if not any(term in text for term in ("could not initialize direct3d 12", "no d3d12 device",
                                         "failed to initialize d3d12", "d3d12 initialization failed",
                                         "failed to create d3d12 device", "fatal d3d12")):
        return ""
    if re.search(r"(d3d12core|agility|direct3d).{0,60}(corrupt|invalid image|damaged|checksum)", text):
        return "Damaged Direct3D component. Verify the runner files in Runner setup."
    if re.search(r"(agility|sdk).{0,60}(version mismatch|wrong version|incompatible)", text):
        return "Incompatible Direct3D SDK version. Check the runner's required runtime in Runner setup."
    if "unsupported windows" in text or re.search(r"windows.{0,40}(too old|not supported|unsupported)", text):
        return "Unsupported Windows version for this runtime. Update Windows before retrying."
    if re.search(r"feature level.{0,50}(unsupported|not supported|too low)|unsupported feature level", text):
        return "Required GPU feature level unavailable. Check the selected graphics adapter and its driver."
    if re.search(r"driver.{0,60}(outdated|too old|incompatible)|(?:outdated|incompatible) driver", text):
        return "Incompatible graphics driver reported. Check the driver for the selected adapter."
    return "Direct3D 12 initialization failed. Check dependencies in Runner setup and review the session log."
