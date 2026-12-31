"""Runner choices and hints. Only runners.inspect controls compatibility."""
import json
import os
import re
from pathlib import Path

from .local_pairing import RUNNER_PROFILES


def versions():
    def order(key):
        version = RUNNER_PROFILES[key][2]
        return (key.startswith("vodka-"), tuple(map(int, version.split("."))))
    return sorted((k for k, (_, exe, _) in RUNNER_PROFILES.items() if k != "larp-city"),
                  key=order, reverse=True) + ["larp-city"]


def description(key):
    from . import runner_adapters as adapters
    if adapters.is_darner(key) or adapters.dynamic(key):
        return f"{adapters.label(key)} {adapters.version(key)} · Original installation"
    if key == "larp-city":
        return "LARP City · Experimental"
    family = "LARP More Better" if key.startswith("lmb-") else "PascalVODKA" if key.startswith("pascal") else "VODKA"
    version = RUNNER_PROFILES[key][2]
    evidence = {"lmb-0.8.1": "Spawning confirmed on the adapted player profile",
                "vodka-0.9.0": "Gameplay tested with diagnostics",
                "vodka-072": "Gameplay validated", "vodka-0.8.1": "Gameplay validated",
                "vodka-0.7.7": "Registration validated", "vodka-0.8.0": "Registration validated"}
    return f"{family} {version} · {evidence.get(key, 'Experimental')}"


def preferred(rows):
    from .runners import supports_startup
    # A configured game is more useful than an unbound but complete pair.
    ranks = {k: i for i, k in enumerate(versions()) if k.startswith("vodka-")}
    candidates = [(bool(s["error"]), ranks[s["profile_id"]], key)
                  for key, s in rows.items() if s.get("profile_id") in ranks
                  and supports_startup(s) and s["pairing_status"] == "verified"
                  and s["dependency_status"] == "available"
                  and (not s["error"] or s["game"] == "unconfigured")]
    return min(candidates)[2] if candidates else None


def executable_architecture(path):
    """Read the PE machine ID without loading the executable."""
    try:
        import struct
        with Path(path).open("rb") as stream:
            header=stream.read(64)
            if len(header)!=64 or header[:2]!=b"MZ":
                return None
            stream.seek(struct.unpack_from("<I",header,60)[0])
            pe=stream.read(6)
            if len(pe)!=6 or pe[:4]!=b"PE\0\0":
                return None
            return {0x8664:"x64",0x14c:"x86",0xaa64:"ARM64"}.get(struct.unpack_from("<H",pe,4)[0])
    except (OSError,ValueError):
        return None


def folder_candidates(folder, *, diagnostics=False):
    """Keep local observations separate from exact setup eligibility."""
    from . import runners, library
    from .player import HOSTS as PLAYERS
    from .runner_identity import NAMES, FAMILIES, identify
    from .managed_player import prefer_standard
    from .runner_adapters import generated, match, moonshot
    from .runner_contract import helper
    folder = Path(folder).absolute()
    library.ordinary_path(folder)
    explicit = folder if folder.is_file() else None
    if explicit:
        folder = explicit.parent
    found, hints, issues, launchers = [], [], [], []
    direct = {folder, folder / "bin"}
    direct_names = set()
    def error(exc):
        issues.append("Cannot read part of this installation. Check access and reconnect the drive.")
    for base, dirs, files in os.walk(folder, followlinks=False, onerror=error):
        root = Path(base)
        if explicit:
            dirs.clear()
        dirs[:] = [d for d in dirs if d.casefold() not in (".git", "deps", "incremental", "cache", "node_modules", ".venv")
                   and not (root/d).is_symlink() and not (root/d).is_junction()]
        names = {name.casefold() for name in files}
        if root in direct:
            direct_names.update(name for name in names if name.endswith(".exe"))
        moon_root = root.parent if root.name.casefold() in ("bin", "tools") else root
        if ((moon_root / "larp-launcher.exe").is_file() and (moon_root / "tools/larp_runtime.dll").is_file()
                and (moon_root / "tools/larp-convert.exe").is_file() and
                not all((moon_root / name).is_file() for name in ("larp.exe", "larp-manifest.json", "release-manifest.json"))):
            from .moonshot import INCOMPLETE
            issues.append(INCOMPLETE)
            # Never mistake a converted game executable for the standard runner.
            dirs[:] = []
            continue
        classic = names & {"tequila.exe", "tequila-launcher.exe", "vodka-continued.exe",
                           "vodka-continued-launcher.exe"}
        if "darner.exe" in names or classic:
            dirs[:] = [d for d in dirs if d.casefold() != "native"]
        if classic and "vodka.exe" in names:
            issues.append("This updated installation also contains vodka.exe. Select the intended Classic "
                          "program or use a separate original installation.")
        for file in files:
            path, name = root/file, file.casefold()
            if explicit and path != explicit:
                continue
            if not explicit and name == "vodka.exe" and classic:
                # The Classic updater can leave its predecessor in place.
                # Never silently activate that file instead of the selected fork.
                continue
            if path.suffix.casefold() != ".exe":
                continue
            if helper(file) or any(name in rule.launchers for rule in FAMILIES.values()):
                launchers.append(file)
                continue
            try:
                library.ordinary_path(path)
                architecture = executable_architecture(path)
                if architecture != "x64":
                    if name in NAMES or explicit or architecture:
                        issues.append(f"{file} · Incompatible architecture ({architecture}). Select an x64 installation."
                                      if architecture else f"{file} · Invalid Windows executable. Check the original installation.")
                    continue
                if generated(path) or path.stat().st_size > 512 * 1024**2:
                    continue
                if moonshot(path):
                    from .moonshot import inspect
                    try:
                        inspect(path)
                    except (ValueError, OSError) as exc:
                        issues.append(f"LMB Moonshot · {exc}")
                        continue
                fingerprint = runners.digest(path)
                if match(path, fingerprint):
                    found.append(path)
                elif fingerprint in runners.HOSTS or fingerprint in PLAYERS or runners.approval(path, fingerprint):
                    entry = runners.HOSTS.get(fingerprint)
                    manifest = runners.PROFILES.get(entry[0]) if entry else None
                    if manifest and manifest.profile_id in ("vodka-0.9.0", "lmb-0.8.1"):
                        from .managed_player import identify as stock_target
                        if not stock_target(path, fingerprint):
                            issues.append(f"{entry[0]} · Unexpected executable name. Select the original installation.")
                            continue
                    found.append(path)
                else:
                    if "target" in path.parts:
                        approved = runners.staged_match(path, fingerprint, None)
                        if approved:
                            library.ordinary_path(approved)
                            found.append(approved)
                            continue
                    hint = identify(path, fingerprint)
                    if hint.family and not hint.problem:
                        hints.append(path)
                    elif hint.problem or name in NAMES or explicit:
                        issues.append(hint.message)
            except (OSError, ValueError, KeyError) as exc:
                if name in NAMES or explicit:
                    error(exc)
    # An updater may leave a working but stale executable in a backup subdirectory.
    # Never choose it instead of the installation the user explicitly selected.
    found = list(dict.fromkeys(found))
    # Do not silently drop independent nested releases just because a program
    # also exists in the root. Explicit file selection can still check a backup.
    active_names = {p.name.casefold() for p in (*found, *hints) if p.parent in direct}

    def current(path):
        if path.parent in direct:
            return True
        if path.name.casefold() in direct_names - active_names:
            return False
        parts = path.parent.relative_to(folder).parts
        if direct_names and any(re.fullmatch(r"(?:backup|old|previous|rollback)(?:[_. -].*)?", p, re.I)
                                for p in parts):
            return False
        return True

    found = [p for p in found if current(p)]
    hints = [p for p in hints if current(p)]
    if not found and not hints and not issues and launchers:
        issues.append("Incomplete installation. Only a launcher was found. Select the folder containing the runner executable.")
    result = (prefer_standard(found), sorted(hints, key=lambda p: (len(p.parts), p.name.casefold() != "vodka.exe", str(p))))
    return (*result, list(dict.fromkeys(issues))) if diagnostics else result


def preferred_in_folder(rows, manual=None):
    """Prefer a verified family/version, preserving explicit target intent."""
    order={key:i for i,key in enumerate(versions())}
    from .runners import supports_startup
    def rank(item):
        key,row=item
        profile=row.get("profile_id")
        return (bool(manual and profile!=manual),
                not (supports_startup(row) and row.get("pairing_status")=="verified"
                     and row.get("dependency_status") in ("available","no-profile")),
                order.get(profile,len(order)),bool(row.get("error")),key)
    return min(rows.items(),key=rank)[0] if rows else None


def version_hint(path, fingerprint):
    """Read only, never execute a binary to discover its version."""
    path = Path(path)
    try:
        report = path.parent.parent / "pairing-report.json"
        if report.is_file() and report.stat().st_size <= 65536:
            data = json.loads(report.read_text(encoding="utf-8"))
            key = data["runner"]
            if (data["hostSha256"] == fingerprint and key in RUNNER_PROFILES and
                    data["upstreamRevision"] == RUNNER_PROFILES[key][0]):
                return f"Unverified build report · {key}"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    from .runner_identity import pe_metadata
    version = pe_metadata(path)[1]
    if version:
        return f"Unverified file version · {version}"
    return "Executable version unverified · choose a build target above"
