"""Identify repeat startup snapshots without ever sharing writable files."""
import hashlib
from pathlib import Path
import re
import tempfile

from .package_storage import ordinary_path, require_space, scan
from .core import digest, load


def _inventory(folder):
    from .layered_startup import PATCH
    from .stock_vfs import CHANGESET
    index = load(folder/"index.json")
    layered = index.get("layeredVfs") is True
    directories = (Path("patches"), Path(PATCH).parent) if layered else (Path("changesets"),)
    allowed = {"startup.deflate", "vehicles.lang", "resources.tsv", PATCH if layered else CHANGESET}
    expected = index["stagedFiles"]
    from .session_audio import recipes
    allowed.update(recipes(index))
    voices = index.get("nativeAudio", {})
    if not isinstance(voices, dict):
        raise ValueError("Invalid native engine choices")
    if voices:
        from engine_audio import NAME
        if not layered or NAME not in expected or not set(voices) <= set(index["models"]):
            raise ValueError("Unrecognized native audio snapshot")
        # Only the exact declared, digest-checked engine bank is eligible.
        # Neither loose audio files nor a new mutable cache are provider data.
        allowed.add(NAME)
        directories = (*directories, *Path(NAME).parents)
    files = {}
    for path, rel, info in scan(folder, Path(".")):
        if info is not None:
            if path.stat().st_nlink != 1:
                raise ValueError("Shared restore file")
            files[rel.as_posix()] = digest(path)
        elif rel not in (Path("."), Path("sdk_addons"), *directories):
            raise ValueError("Unexpected provider folder")
    if (files != {**expected, "index.json": files["index.json"]} or
            not all(name in allowed or
                    re.fullmatch(r"sdk_addons/[a-z0-9_]+\.(?:zft|zmt)", name) for name in expected)):
        raise ValueError("Unrecognized startup resources")
    return files


def equivalent(first, second):
    try:
        return _inventory(first) == _inventory(second)
    except (OSError, KeyError, TypeError, ValueError):
        return False


def reserve(root, target, previous, profile, cross_volume):
    """Reuse only a complete identical backup. Never overwrite another revision."""
    index = target/"index.json"
    if not target.exists() or index.is_file():
        ordinary_path(index if target.exists() else target, missing=True)
        suffix = digest(index) if target.exists() else "empty"
        key = hashlib.sha256(previous + profile + suffix.encode()).hexdigest()[:32]
        candidate = root/("restore-" + key)
        ordinary_path(candidate, missing=True)
        if candidate.is_dir():
            try:
                for name in ("previous.deflate", "profile.json"):
                    ordinary_path(candidate/name)
                if ((candidate/"previous.deflate").read_bytes() == previous
                        and (candidate/"profile.json").read_bytes() == profile
                        and (equivalent(target, candidate/"provider") if target.exists()
                             else not (candidate/"provider").exists())):
                    return candidate, True
            except OSError:
                pass
    else:
        candidate = None

    size = len(previous) + len(profile) + 1024**2
    if cross_volume:
        size += sum(info[0] for _, _, info in scan(target, Path(".")) if info)
    require_space(root, size, "startup rollback")
    if candidate is not None and not candidate.exists():
        candidate.mkdir()
        return candidate, False
    return Path(tempfile.mkdtemp(dir=root, prefix="restore-")), False
