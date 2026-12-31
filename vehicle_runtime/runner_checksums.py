# SPDX-License-Identifier: GPL-3.0-only
"""Resolve SHA-256 for one exact asset. Only the release client supplies bytes."""
import re

_HEX = r"[A-Fa-f0-9]{64}"
_LIST = re.compile(r"(?:sha256[-_.]?sums?|sha256|checksums?)(?:\.sha256)?(?:\.txt)?", re.I)
MAX_BYTES = 256 * 1024


def _unique(values):
    if len(values) > 1:
        raise ValueError("The publisher lists conflicting SHA-256 values for the same file.")
    return next(iter(values), None)


def metadata(asset):
    """GitHub digest, or a forge's separate sha256 field."""
    values = set()
    for field in ("digest", "sha256"):
        raw = asset.get(field)
        if raw is None or raw == "":
            continue
        if not isinstance(raw, str) or not re.fullmatch(r"(?:sha256:)?" + _HEX, raw, re.I):
            raise ValueError("Invalid SHA-256 metadata on the official release.")
        values.add(raw.rsplit(":", 1)[-1].lower())
    return _unique(values)


def _records(data, filename, *, single):
    # A bare digest has meaning only for <payload>.sha256, never for a list.
    text = data.decode("utf-8-sig")
    values = set()
    found_record = False
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if single and re.fullmatch(_HEX, line):
            values.add(line.lower())
            continue
        gnu = re.fullmatch(r"(" + _HEX + r")[ \t]+\*?(?:\./)?(.+)", line)
        bsd = re.fullmatch(r"(?i:SHA-?256)\s*\((?:\./)?(.+)\)\s*=\s*(" + _HEX + r")", line)
        if gnu:
            digest, name = gnu.groups()
        elif bsd:
            name, digest = bsd.groups()
        elif single or filename in line:
            raise ValueError("Cannot read the published SHA-256 for the runner.")
        else:
            continue
        found_record = True
        if name == filename:
            values.add(digest.lower())
        elif single:
            raise ValueError("Published SHA-256 names a different file.")
    if not values and (single or not found_record):
        raise ValueError("Malformed SHA-256 file on the official release.")
    return _unique(values)



def file_list(data):
    """Unambiguous per-file records from a publisher's checksum list."""
    if len(data) > MAX_BYTES:
        raise ValueError("Oversized release checksums.")
    groups = {}
    for line in data.decode("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        item = re.fullmatch(r"(" + _HEX + r")[ \t]+\*?(?:\./)?(.+)", line)
        bsd = re.fullmatch(r"(?i:SHA-?256)\s*\((?:\./)?(.+)\)\s*=\s*(" + _HEX + r")", line)
        if item:
            digest, name = item.groups()
        elif bsd:
            name, digest = bsd.groups()
        else:
            raise ValueError("Malformed publisher file list.")
        groups.setdefault(name, set()).add(digest.lower())
    return {name: _unique(values) for name, values in groups.items()}


def is_list(name):
    return bool(_LIST.fullmatch(name))

def resolve(payload, assets, read):
    """Try API metadata first. Never infer availability from an untrusted local file."""
    direct = metadata(payload)
    if direct:
        return direct
    name = payload["name"]
    checksum_file = re.compile(re.escape(name) + r"\.sha256(?:sum)?(?:\.txt)?", re.I)
    candidates = []
    for entry in assets:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        single = bool(checksum_file.fullmatch(entry["name"]))
        if single or _LIST.fullmatch(entry["name"]):
            if type(entry.get("size")) is not int or not 0 < entry["size"] <= MAX_BYTES or len(candidates) >= 4:
                raise ValueError("Unexpected checksum file count or size on the official release.")
            candidates.append((entry, single))
    return _unique({value for entry, single in candidates
                    if (value := _records(read(entry), name, single=single))})
