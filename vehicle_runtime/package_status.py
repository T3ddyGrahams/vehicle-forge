"""Read-only comparison of one profile's library, staged startup and launched session."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
from .core import load, save


def revision(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def process_stamp(pid):
    """Distinguish a live launcher child from a recycled PID."""
    if os.name != "nt":
        try:
            stat = Path(f"/proc/{pid}/stat").read_bytes()
            tail = stat.rsplit(b")", 1)[1].split()
            return None if tail[0] == b"Z" else int(tail[19])
        except (OSError, ValueError, IndexError):
            return None
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    h = ctypes.c_void_p(handle)
    try:
        times = (ctypes.c_ulonglong * 4)()
        if k.GetProcessTimes(h, *(ctypes.byref(times, i*8) for i in range(4))) and not times[1]:
            return times[0]
    finally:
        k.CloseHandle(h)


def record_launch(base, pid, index):
    stamp = process_stamp(pid)
    if stamp:
        data = dict(pid=pid, stamp=stamp, models=index["models"], revisions=index.get("revisions", {}),
                    handling=list(index.get("handling", {})))
        if "native" in index:
            data.update(native=index["native"], startedNs=index["startedNs"])
        save(base/"studio-active.json", data)


def compare(rows, staged, active):
    installed = {r["modelId"]: revision(r) for r in rows}
    states = {}
    for model in sorted(installed.keys() | staged.keys() | active.keys()):
        labels = []
        if model in installed:
            labels.append("Installed")
        if model in staged:
            labels.append("Staged")
        if model in active:
            labels.append("Active session")
        if model not in installed:
            labels.append("Pending removal" if model in staged else "Restart to remove")
        elif model not in staged:
            labels.append("Pending install")
        elif not staged[model]:
            labels.append("Rebuild to verify")
        elif installed[model] != staged[model]:
            labels.append("Pending update")
        elif active and active.get(model) != staged[model]:
            labels.append("Restart required")
        states[model] = " / ".join(labels)
    return states


def snapshot(base, rows):
    staged, active = {}, {}
    blocked_profile = False
    blocked = "Original VISE 0.9.10 · Play blocked. Use Vise Forge or VISE 0.9.7."
    note = "Local library only. Configure the isolated runner before staging."
    def unpack(data):
        return {name:data.get("revisions", {}).get(name) for name in data["models"]}
    try:
        session = load(base/"studio-active.json")
        if session["stamp"] and process_stamp(session["pid"]) == session["stamp"]:
            active = unpack(session)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ctypes.ArgumentError):
        pass
    if (base/"multi-host.json").is_file():
        try:
            from .stock_player import LEGACY_LAYERED_SCOPE
            cfg = load(base/"multi-host.json")
            if cfg.get("nativeMod") is True:
                from .mod_service import staged as installed_mod
                staged = installed_mod(base)
                states = compare(rows, staged, active)
                current = {row["modelId"]: revision(row) for row in rows}
                if staged != current:
                    return states, "Close the runner and prepare the updated mod."
                if active and active != staged:
                    return states, "Restart the game to use the updated mod."
                from .runner_adapters import direct_title
                if direct_title(load(base/"runner.json").get("runner")):
                    return states, "Installed in the private player. Use Launch Game in Studio."
                return states, "Installed in the runner’s mods folder. Use Play with mods enabled."
            blocked_profile = cfg.get("transport") == LEGACY_LAYERED_SCOPE
            root = Path(cfg["root"]).resolve()
            provider = (root/cfg["provider"]).resolve()
            if provider.name != "vise_addons" or not provider.is_relative_to(root/"data"):
                raise ValueError("Invalid provider path")
            if not rows and not active and not provider.exists():
                from metadata_append import BASE_SHA
                if cfg.get("lastBody") == BASE_SHA and root.is_dir():
                    if blocked_profile:
                        return {}, blocked + " Compile & Install is available."
                    return {}, "Choose a vehicle and use Compile & Install to prepare your first launch."
            index = load(provider/"index.json")
            if index["body"] != cfg["lastBody"]:
                raise ValueError("Startup snapshot mismatch")
            from .package_storage import storage_id
            if index.get("packageStore") != storage_id(base):
                raise ValueError("Package storage changed")
            staged = unpack(index)
            note = blocked + " Startup staged." if blocked_profile else "Startup staged. Launch to use staged packages."
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            if blocked_profile:
                return compare(rows, staged, active), blocked + " Startup missing or invalid. Rebuild startup."
            note = "Startup missing or invalid. Rebuild startup before launch."
    states = compare(rows, staged, active)
    if any("Pending" in s or "Rebuild" in s for s in states.values()):
        note += " Rebuild startup." if blocked_profile else " Close the runner, rebuild startup and restart."
    elif active and not blocked_profile:
        note = "Restart to apply staged changes." if active != staged else "Active Studio session."
    return states, note


def startup_evidence(log, session=None):
    """Report observed events only. Session output cannot authorize a build."""
    import re
    from .library import ordinary_path
    try:
        ordinary_path(log)
        with log.open("rb") as stream:
            # These messages precede the game loop. Never scan an unbounded game log.
            # The runner can still be writing the last message when Studio polls it.
            lines = stream.read(1024 * 1024).rpartition(b"\n")[0].splitlines()
    except (ValueError, OSError):
        return "pending"
    # VISE can acknowledge the call even when the VFS mount returned zero.
    # Check the launch snapshot, never the possibly changed current library.
    if session is not None and not isinstance(session, dict):
        return "invalid session record"
    models = session.get("models") if session is not None else []
    handling = session.get("handling", []) if session is not None else []
    if (not isinstance(models, list) or not isinstance(handling, list)
            or any(not isinstance(s, str) or not s.isascii() for s in models + handling)
            or not set(handling).issubset(models)):
        return "invalid session record"
    required = {(model + suffix).encode("ascii") for model in models
                for suffix in (".zft", "_hi.zft", "_mid.zft", "_vehicleinfostr.zmt")}
    required.update((model + "_handlinginfo.zmt").encode("ascii") for model in handling)
    fragments = set()
    state = mounted = complete = False
    active = owner = coordinator = selected = notified = None
    for i, line in enumerate(lines):
        if line == b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 active":
            if active is not None or owner is not None:
                return "unexpected archive timing"
            active = i
        elif line == b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 selected":
            if active is None or selected is not None:
                return "unexpected archive selection"
            selected = i
        elif match := re.fullmatch(rb"VISE_BRIDGE owner=([1-9]\d*)", line):
            if owner is not None or active is None:
                return "unexpected startup owner"
            owner = match[1]
        elif line.startswith(b"VISE_STATE "):
            state = line == b"VISE_STATE 2 2 -1" and owner is not None
        elif line.startswith(b"VISE_COORDINATOR caller="):
            if not state or coordinator is not None or selected is None:
                return "unexpected coordinator"
            coordinator = i
        elif line.startswith(b"VISE_FRAGMENT "):
            match = re.fullmatch(rb"VISE_FRAGMENT common:/sdk_addons/([^/ ]+) assigned=(\d+) local=\d+ lookup=(\d+)", line)
            if (not match or coordinator is None or complete or mounted or notified is not None
                    or match[2] != match[3] or match[1] in fragments):
                return "vehicle resource registration failed"
            fragments.add(match[1])
        elif line.startswith(b"VISE_EARLY_FRAGMENTS "):
            if (line != b"VISE_EARLY_FRAGMENTS complete=1" or coordinator is None
                    or complete or mounted or notified is not None):
                return "vehicle resource registration failed"
            complete = True
        elif line.startswith(b"VISE_NATIVE_MOUNT "):
            match = re.fullmatch(rb"VISE_NATIVE_MOUNT thread=(\d+) published=1", line)
            if not match or match[1] != owner or coordinator is None or mounted or notified is not None:
                return "private vehicle mount failed"
            mounted = True
        elif line == b"VISE_BRIDGE core unavailable":
            return "VISE core unavailable"
        elif match := re.fullmatch(rb"VISE_BRIDGE thread=(\d+) state=(\d+) status=(\d+)", line):
            if notified is not None or coordinator is None or match.groups() != (owner, b"2", b"4"):
                return "startup notification rejected"
            notified = i
    if notified is None or selected is None:
        return "pending"
    if models and (not mounted or not complete or not required.issubset(fragments)):
        return "missing vehicle registration evidence"
    return "observed"
