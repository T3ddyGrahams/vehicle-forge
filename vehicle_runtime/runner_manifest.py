# SPDX-License-Identifier: GPL-3.0-only
"""Manifest comparisons. Local files can reject an installation, never approve it."""
import json
from pathlib import PurePosixPath
import re

from . import player

NAMES = ("release-manifest.json", "runner-manifest.json")
LIMIT = 4 * 1024**2
_SHA = re.compile(r"[a-fA-F0-9]{64}")


def _unique(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError("Duplicate key in the runner manifest.")
        obj[key] = value
    return obj


def parse(data):
    if len(data) > LIMIT:
        raise ValueError("Oversized runner manifest.")
    try:
        doc = json.loads(data, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Unreadable runner manifest.") from exc
    if not isinstance(doc, dict):
        raise ValueError("Unexpected runner manifest format.")
    version = doc.get("version")
    hint = version.lstrip("v") if isinstance(version, str) and re.fullmatch(
        r"v?\d{1,5}(?:\.\d{1,5}){2,3}", version) else ""
    files = doc.get("files", {})
    # New formats are not a trust signal. Only compare recognized SHA-256 maps.
    if not isinstance(files, dict):
        return hint, {}
    if len(files) > 20000:
        raise ValueError("Oversized runner inventory.")
    records = {}
    for name, item in files.items():
        pin = item.get("sha256") if isinstance(item, dict) else item
        if pin is None:
            continue
        if not isinstance(pin, str) or not _SHA.fullmatch(pin):
            raise ValueError("Invalid SHA-256 in the runner manifest.")
        records[name] = pin.lower()
    return hint, records


def scoped(records, executable):
    """Align a single ordinary nested release with the selected program's directory."""
    if len(records) > 20000:
        raise ValueError("Oversized runner inventory.")
    files = {}
    for name, pin in records.items():
        if (not name or "\\" in name or ":" in name or any(
                p in ("", ".", "..") or p.endswith((" ", ".")) for p in name.split("/"))):
            raise ValueError("Invalid runner manifest path.")
        key = name.casefold()
        if key in files:
            raise ValueError("Ambiguous names in the runner manifest.")
        files[key] = pin
    roots = [p[:-len(executable)] for p in files if PurePosixPath(p).name == executable.casefold()]
    if len(roots) > 1:
        raise ValueError("Multiple installs in the same runner manifest.")
    if not roots:
        return {}
    base, = roots
    return {p[len(base):]: pin for p, pin in files.items() if p.startswith(base)}


def matches(records, hashes, executable, *, published):
    """Require the program and every companion for a positive publisher match."""
    indexed = scoped(records, executable)
    if not indexed:
        return False
    expected = {name.casefold(): pin for name, pin in hashes.items()}
    for key in expected.keys() & indexed.keys():
        if expected[key] != indexed[key]:
            origin = "the official release" if published else "the installation manifest"
            raise ValueError(f"Runner file differs from {origin}: {key}")
    # Missing shaders and other required runtime files matter too. Ignore
    # unrelated release extras such as the updater and its own documentation.
    roots = {k.partition("/")[0] for k in expected}
    if any(name not in expected and name.partition("/")[0] in roots for name in indexed):
        raise ValueError("Incomplete runner installation. Restore the required runtime files.")
    return expected.keys() <= indexed.keys()


def installed(exe, canonical, *, hashes=None):
    """No paths or remote origins from this metadata are ever followed."""
    root = exe.parent
    folders = (root, root.parent) if root.name.casefold() == "bin" else (root,)
    version = ""
    for folder in folders:
        for name in NAMES:
            source = folder / name
            if not source.exists():
                continue
            player.regular(source)
            if not source.is_file() or source.stat().st_size > LIMIT:
                raise ValueError("Unexpected installation manifest.")
            hint, records = parse(source.read_bytes())
            program = canonical or exe.name
            if records:
                own = scoped(records, program)
                if not own:
                    # An adjacent package may describe a different application.
                    continue
                if hashes is not None:
                    matches(records, hashes, program, published=False)
            version = version or hint
    return version
