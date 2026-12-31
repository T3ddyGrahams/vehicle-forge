"""Side-by-side Windows activation. The running Studio is the rollback supervisor.

Never rename the running interpreter, replace an open DLL, or copy a project.
A complete signed version becomes active by a single durable receipt write.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
from . import app_release as release
from .app_release import VERSION, ROOT, REPO, INDEX, require, safe, state, checksum, atomic


@contextmanager
def exclusive():
    path = state()/"operation.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another Studio installation task is running.") from exc
        yield


def control(root):
    key = hashlib.sha256(os.fsencode(str(root).casefold())).hexdigest()
    return state()/(key+".active.json")


def owned(root, tag, kinds=("release",)):
    doc = release.inspect(root, tag, kinds=kinds, full=False)
    return {**doc["files"], INDEX: checksum(root/INDEX), INDEX+".sig": checksum(root/(INDEX+".sig"))}


def discard(root, files):
    """Only unmodified files from a signed inventory. Never recurse into another directory."""
    if not root.exists():
        return
    safe(root)
    dirs = set()
    blocked = False
    for name in sorted(files, key=lambda n: n.startswith(INDEX)):
        if blocked and name in (INDEX, INDEX+".sig"):
            continue
        path = safe(root/name)
        try:
            if checksum(path) != files[name]:
                continue
            path.unlink()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            blocked = True
            continue
        while path.parent != root:
            dirs.add(path.parent)
            path = path.parent
    if blocked:
        raise PermissionError("Close other programs using the installation and retry. Ownership records retained.")
    for folder in sorted(dirs | {root}, key=lambda p: -len(p.parts)):
        try:
            folder.rmdir()
        except OSError:
            pass


def destination(parent, tag, nonce):
    require(re.fullmatch("[a-f0-9]{32}", nonce))
    release.version(tag)
    return safe(parent / ("Vehicle Forge "+tag+" "+nonce[:12]))


def clean_pending(record):
    """After power loss, never activate an incomplete directory."""
    if not record.exists():
        return
    data = json.loads(safe(record).read_bytes())
    parent, tag, nonce = Path(data["parent"]), data["tag"], data["nonce"]
    dest = destination(parent, tag, nonce)
    stage = safe(parent/(".vf-stage-"+nonce))
    active = control(Path(data["origin"]))
    committed = active.exists() and json.loads(active.read_bytes()).get("nonce") == nonce
    for path in (stage, dest):
        if path.exists() and not committed:
            try:
                discard(path, owned(path, tag))
            except (OSError, KeyError, ValueError):
                pass  # No inventory means no assumed ownership.
    part = safe(parent/(".vf-stage-"+nonce+".part"))
    if part.exists() and release.regular(part):
        part.unlink()
    record.unlink()


def verify_target(path, tag):
    doc = release.inspect(path, tag)
    # A launcher must not find an unlisted interpreter, DLL or Python module.
    allowed = set(doc["files"]) | {INDEX, INDEX+".sig"}
    for folder, dirs, names in os.walk(path, onerror=lambda e: (_ for _ in ()).throw(e)):
        for name in dirs + names:
            safe(Path(folder)/name)
        for name in names:
            relative = (Path(folder)/name).relative_to(path).as_posix()
            require(relative in allowed or Path(name).suffix.lower() not in
                    {".exe", ".dll", ".pyd", ".py", ".pyc", ".pyw", ".pth", ".bat", ".cmd", ".zip"},
                    "Unexpected executable content in the update. The previous version is available.")
    return doc


def route(root=ROOT, current=VERSION):
    """Resolve a local shortcut chain. Damage, stale pointers and loops fail closed."""
    path, version = root, current
    seen = set()
    while control(path).is_file():
        require(path not in seen and len(seen) < 100)
        seen.add(path)
        doc = json.loads(safe(control(path)).read_bytes())
        key = release.version(doc["tag"])
        require(key >= release.version(version))
        path = destination(Path(doc["parent"]), doc["tag"], doc["nonce"])
        version = doc["tag"]
    if path != root:
        verify_target(path, version)
        return path


def launch(path, env):
    return subprocess.Popen([str(path/"VehicleForge.exe")], cwd=path, env=env)


def redirect():
    if os.name != "nt" or "VF_UPDATE_PROBE" in os.environ or any((p/".git").exists() for p in (ROOT, *ROOT.parents)):
        return False
    try:
        if (state()/"pending.json").is_file():
            try:
                with exclusive():
                    clean_pending(state()/"pending.json")
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if not control(ROOT).exists():
            return False
        path = route()
        if path:
            launch(path, os.environ.copy())
            return True
    except Exception:
        # The previous installation remains a usable recovery entry.
        return False
    return False


def remember_download(root):
    # Signed inventories are proof of superseded cache pins, not approval of any runner.
    old = root/INDEX
    if not old.is_file():
        return
    try:
        version = json.loads(safe(old).read_bytes())["version"]
        release.inspect(root, version, full=False)
        store = state().parent/"Downloads"
        prefix = checksum(old)
        for src, ext in ((old, ".json"), (root/(INDEX+".sig"), ".sig")):
            dest = safe(store/(prefix+ext))
            if not dest.exists():
                release.write(dest, src.read_bytes())
    except (OSError, KeyError, TypeError, ValueError):
        return


def runtime_check(doc):
    from . import player
    require(player.FORGE_VERSION == doc["runtime"] and player.LAYERED_PIN == doc["runtimeSha256"],
            "The required Vise Forge version is not available.")
    package = player.fetch(lambda _: None, lambda: False, layered=True)
    require(checksum(package) == doc["runtimeSha256"])
    # setup/repair already verifies each runner profile, including local user consent.
    # An update does not write into a runner that may still be in use.


def wait_for_start(dest, tag, nonce, timeout=180, start=launch):
    probe = state()/(nonce+".ready")
    require(not probe.exists())
    child = start(dest, dict(os.environ, VF_UPDATE_PROBE=nonce))
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if probe.exists():
            try:
                require(json.loads(safe(probe).read_bytes()) == [str(dest), tag, nonce])
                return
            finally:
                probe.unlink(missing_ok=True)
        if child.poll() not in (0, None):
            break
        time.sleep(0.2)
    raise ValueError("New Studio did not start. Previous version retained.")


def acknowledge(visible):
    nonce = os.environ.pop("VF_UPDATE_PROBE", "")
    if not nonce:
        return
    require(re.fullmatch("[a-f0-9]{32}", nonce))
    pending = state()/"pending.json"
    data = json.loads(pending.read_bytes())
    require(data["nonce"] == nonce and destination(Path(data["parent"]), VERSION, nonce) == ROOT)
    require(visible)
    inventory = release.inspect(ROOT, VERSION)
    runtime_check(inventory)
    atomic(state()/(nonce+".ready"), [str(ROOT), VERSION, nonce])
    # Do not let a late or orphaned child edit a project after rollback.
    for _ in range(150):
        pointer = control(Path(data["origin"]))
        if pointer.exists() and json.loads(pointer.read_bytes()).get("nonce") == nonce:
            return inventory
        if not pending.exists():
            break
        time.sleep(.05)
    raise ValueError('Startup confirmation expired.')


def install(info, parent, notify, *, root=ROOT, current=VERSION, repair=False,
            read=release.read_url, download=release.stream, wait=wait_for_start):
    tag = info["tag"]
    require(release.version(tag) > release.version(current) or (repair and tag == current),
            "This version is already installed or newer.")
    require(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64 is required.")
    parent = safe(parent)
    require(parent.is_dir() and not parent.is_relative_to(root) and not str(parent).startswith("\\\\"),
            "Choose a separate local folder outside this installation.")
    name = release.filename(tag)
    url = f"{REPO}/releases/download/{tag}/{name}"
    with exclusive():
        pending = state()/"pending.json"
        clean_pending(pending)
        marker = control(root)
        if marker.exists():
            try:
                routed = route(root, current)
            except (OSError, ValueError, KeyError, TypeError):
                routed = None
            require(not routed, "Restart Studio to use the installed update.")
        notify("Verifying release signature", 2)
        data = read(url+".manifest.json", 16384)
        doc = release.manifest(data, read(url+".manifest.json.sig", 384), tag)
        size = doc["size"]
        require(size == info["size"], "Unexpected download size.")
        require(shutil.disk_usage(parent).free >= size + 64*1024**2, "Not enough space for the update.")
        nonce = secrets.token_hex(16)
        dest = destination(parent, tag, nonce)
        stage = safe(parent/(".vf-stage-"+nonce))
        part = safe(parent/(stage.name+".part"))
        require(not any(p.exists() for p in (dest, stage, part)))
        record = dict(tag=tag, parent=str(parent), origin=str(root), nonce=nonce)
        atomic(pending, record)
        try:
            with part.open("xb") as file:
                download(url, size, file.write, lambda n: notify("Downloading", 5+int(n*65/size)))
            notify("Verifying", 74)
            require(part.stat().st_size == size and checksum(part) == doc["sha256"],
                    "Download incomplete or damaged. The previous version is unchanged.")
            inventory = release.unpack(part, stage, tag)
            require(inventory["revision"] == doc["revision"])
            notify("Installing", 84)
            require(not safe(dest).exists())
            stage.rename(dest)
            verify_target(dest, tag)
            notify("Restart Vehicle Forge", 93)
            wait(dest, tag, nonce)
            atomic(marker, record)
            remember_download(root)
            return dest
        finally:
            try:
                clean_pending(pending)
            except (OSError, ValueError):
                pass  # retry on next operation
