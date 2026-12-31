# SPDX-License-Identifier: GPL-3.0-only
"""Read-only release verification. Never run or install a downloaded executable."""
import hashlib
import json
import mmap
from pathlib import Path, PurePosixPath
import re
import ssl
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import compatibility, library, managed_player, player, player_component, runner_checksums
from . import runner_adapters as adapters, stock_player as stock
from .core import save

_DARNER = "https://git.gtahub.st/TrustNo1/Darner"
_LMB = "https://github.com/larp-more-better/larp-more-better"
_CLASSIC = {
    # Release comparison uses a fixed publisher plus one exact asset. The
    # installed README, Zone.Identifier and launcher settings never supply URLs.
    "tequila": ("https://github.com/recompdev/tequila", "tequila-win64.zip"),
    "continued": ("https://git.gtahub.st/ClemEsBot1/vodka-continued", "vodka-continued-win64.zip"),
}
_FEEDS = {
    "tequila": "https://api.github.com/repos/recompdev/tequila/releases?per_page=50",
    "continued": "https://git.gtahub.st/api/v1/repos/ClemEsBot1/vodka-continued/releases?limit=50",
    "darner": "https://git.gtahub.st/api/v1/repos/TrustNo1/Darner/releases?limit=50",
    "lmb": "https://api.github.com/repos/larp-more-better/larp-more-better/releases?per_page=50",
}
_VERSION = r"[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}"
_HEX = r"[0-9a-f]{64}"
_LIMIT = 512 * 1024**2


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Only allow the repository's asset CDN, never a URL from a local file."""
    def __init__(self, cdn):
        self.cdn = cdn

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if (not self.cdn or parsed.scheme != "https" or parsed.fragment
                or not re.fullmatch(self.cdn, parsed.netloc + parsed.path)):
            raise ValueError("Unexpected release download destination.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, cdn=None):
    request = urllib.request.Request(url, headers={"User-Agent": "VehicleForge-ReleaseCheck"})
    try:
        return urllib.request.build_opener(_Redirect(cdn)).open(request, timeout=10)
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 404, 408, 429) and exc.code < 500:
            raise
        raise _NoChecksum("The release service is unavailable.") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLError):
            raise
        raise _NoChecksum("Release metadata is unavailable offline.") from exc
    except (TimeoutError, ConnectionError) as exc:
        raise _NoChecksum("The release service is unreachable.") from exc


def _digest(stream, size, cancelled, output=None):
    value = hashlib.sha256()
    remaining = size
    while remaining:
        managed_player._cancel(cancelled)
        chunk = stream.read(min(1024**2, remaining))
        if not chunk:
            raise ValueError("Incomplete runner release.")
        remaining -= len(chunk)
        value.update(chunk)
        if output is not None:
            output.write(chunk)
    if stream.read(1):
        raise ValueError("Unexpected runner release size.")
    return value.hexdigest()


def _assets(family, version):
    with _open(_FEEDS[family]) as response:
        raw = response.read(4 * 1024**2 + 1)
    if len(raw) > 4 * 1024**2:
        raise ValueError("Oversized release list.")
    releases = json.loads(raw)
    if not isinstance(releases, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("tag_name"), str)
            or not isinstance(row.get("assets"), list)
            or any(not isinstance(a, dict) or not isinstance(a.get("name"), str) for a in row["assets"])
            for row in releases):
        raise ValueError("Invalid upstream release list. Retry or use an independent checksum.")
    # A local version is a search hint only. The official asset must match.
    prefix = r"(?:vodka-continued-|v)?" if family == "continued" else "v?"
    rows = [r for r in releases if isinstance(r, dict) and not r.get("draft") and not r.get("prerelease")
            and isinstance(r.get("tag_name"), str) and re.fullmatch(prefix + _VERSION, r["tag_name"])
            and isinstance(r.get("assets"), list)]
    rows.sort(key=lambda r: r["tag_name"].removeprefix("vodka-continued-").removeprefix("v") != version)
    for row in rows:
        tag = row["tag_name"]
        for asset in row["assets"]:
            if isinstance(asset, dict) and isinstance(asset.get("name"), str):
                yield tag, asset, row["assets"]


def _check_archive(archive, hashes, cancelled, *, family="lmb"):
    """Compare every staged file and its exact relative name, without extraction."""
    items = {}
    seen = set()
    for entry in archive.infolist():
        name = entry.orig_filename
        key = name.rstrip("/").casefold()
        if (len(seen) >= 20000 or key in seen or name != entry.filename or "\\" in name
                or ":" in name or any(part in ("", ".", "..") or part.endswith((" ", "."))
                                      for part in name.rstrip("/").split("/"))
                or stat.S_ISLNK(entry.external_attr >> 16) or entry.external_attr & 0x400
                or entry.flag_bits & 1):
            raise ValueError("Unsafe or duplicate path in the runner release.")
        seen.add(key)
        if not entry.is_dir():
            items[PurePosixPath(name)] = entry
    executable = adapters.ADAPTERS[family].executable
    roots = [p.parent for p in items if p.name == executable]
    if len(roots) != 1:
        raise ValueError(f"Expected one standard {executable} in the release.")
    required = {executable, "shader-replace"}
    if family == "lmb":
        required.update((*stock._LMB_DIRS, *stock._LMB_FILES))
    root = roots[0]
    compared = {}
    for path, entry in items.items():
        if not path.is_relative_to(root):
            continue
        rel = path.relative_to(root)
        if rel.name.casefold() in ("larp_hal.dll", "larp_runtime.dll"):
            raise ValueError("This release requires the separate Moonshot runtime.")
        if rel.parts[0] in required:
            compared[rel.as_posix()] = entry
    if executable in compared and executable in hashes:
        host = compared[executable]
        if host.file_size > _LIMIT:
            raise ValueError("Invalid program size in the runner release.")
        with archive.open(host) as stream:
            if _digest(stream, host.file_size, cancelled) != hashes[executable]:
                raise _OtherRevision("The selected program differs from the published release.")
    if set(compared) != set(hashes) or sum(e.file_size for e in compared.values()) > 2 * 1024**3:
        raise ValueError(f"Select the complete {adapters.ADAPTERS[family].label} release with the matching runtime files.")
    for name in sorted(hashes.keys() - {executable}):
        entry = compared[name]
        with archive.open(entry) as stream:
            if _digest(stream, entry.file_size, cancelled) != hashes[name]:
                raise ValueError("Runner file differs from the release: " + name)


def _asset_location(family, tag, asset):
    """The payload and its checksum files must come from the same official release."""
    publisher = _CLASSIC[family][0] if family in _CLASSIC else (_DARNER if family == "darner" else _LMB)
    name = asset["name"]
    url = f"{publisher}/releases/download/{tag}/{name}"
    if asset.get("browser_download_url") != url:
        raise ValueError("Unexpected official release URL.")
    needs_id = family in ("continued", "darner")
    if (needs_id or "id" in asset) and (type(asset.get("id")) is not int or asset["id"] < 1):
        raise ValueError("Invalid official release asset identifier.")
    if needs_id:
        project = publisher.removeprefix("https://git.gtahub.st/")
        cdn = re.escape(f"lucia.st/git/{project}/{tag}/{asset['id']}/{name}")
    else:
        project = {"tequila": "1493139740", "lmb": "1491927313"}[family]
        cdn = rf"release-assets\.githubusercontent\.com/github-production-release-asset/{project}/[0-9a-f-]{{36}}"
    return url, cdn


class _OtherRevision(ValueError):
    """The authenticated program belongs to another release, not to this installation."""


def _read_sidecar(family, tag, entry, cancelled, limit):
    managed_player._cancel(cancelled)
    size = entry.get("size")
    if type(size) is not int or not 0 < size <= limit:
        raise ValueError("Invalid publisher inventory size.")
    url, cdn = _asset_location(family, tag, entry)
    with _open(url, cdn) as stream:
        data = stream.read(size + 1)
    managed_player._cancel(cancelled)
    pin = runner_checksums.metadata(entry)
    if len(data) != size or (pin and hashlib.sha256(data).hexdigest() != pin):
        raise ValueError("The published checksum file failed verification.")
    return data


def _publisher_inventory(family, assets, hashes, read, *, program=None):
    """Match the whole installation without a ZIP when the publisher supports it."""
    from . import runner_manifest
    program = program or adapters.ADAPTERS[family].executable
    matched = False
    seen = set()
    for entry in assets:
        name = entry["name"]
        manifest = name.casefold() in runner_manifest.NAMES
        if not (manifest or runner_checksums.is_list(name)):
            continue
        if name.casefold() in seen or len(seen) >= 4:
            raise ValueError("Ambiguous publisher file lists.")
        seen.add(name.casefold())
        if manifest:
            _, records = runner_manifest.parse(read(entry, runner_manifest.LIMIT))
        else:
            records = runner_checksums.file_list(read(entry, runner_checksums.MAX_BYTES))
        if not records:
            continue
        inventory = runner_manifest.scoped(records, program)
        if inventory and inventory[program.casefold()] != hashes[program]:
            raise _OtherRevision("The selected program differs from the published release.")
        if runner_manifest.matches(records, hashes, program, published=True):
            matched = True
    return matched


def _release_reader(family, tag, cancelled):
    cache = {}

    def read(entry, limit=runner_checksums.MAX_BYTES):
        key = entry["name"]
        if key not in cache:
            cache[key] = _read_sidecar(family, tag, entry, cancelled, limit)
        return cache[key]
    return read


def _scratch(required):
    """Use an unnamed temporary file on the selected workspace drive."""
    from compiler.workspace_paths import cache_root
    from .core import HOME
    from .package_storage import require_space
    folder = cache_root(HOME)
    player.regular(folder)
    folder.mkdir(parents=True, exist_ok=True)
    require_space(folder, required, "temporary runner verification")
    return folder


def _compare_zip(stream, hashes, family, cancelled):
    try:
        with zipfile.ZipFile(stream) as archive:
            _check_archive(archive, hashes, cancelled, family=family)
    except (OSError, EOFError, zipfile.BadZipFile, NotImplementedError) as exc:
        raise ValueError("Invalid runner release archive.") from exc


def _local_zip(path, size, expected, hashes, family, cancelled):
    """Check immutable bytes, then compare every required file without extracting."""
    if path.suffix.casefold() != ".zip" or not path.is_file():
        return False
    player.regular(path)
    if path.stat().st_size != size or not (0 < size <= _LIMIT):
        return False
    # Bound the snapshot even if a concurrent updater replaces the local ZIP.
    with path.open("rb") as stream, tempfile.SpooledTemporaryFile(
            max_size=32 * 1024**2, dir=_scratch(size)) as copy:
        if _digest(stream, size, cancelled, copy) != expected:
            return False
        _compare_zip(copy, hashes, family, cancelled)
    return True


def _adjacent_release(executable, family, name, size, pin, hashes, cancelled):
    """A ZIP is optional evidence. A ZIP digest never authenticates an EXE on its own."""
    folder = executable.parent
    if folder.name.casefold() == "bin":
        folder = folder.parent
    for local in dict.fromkeys((folder.parent / name, folder.parent / (folder.name + ".zip"))):
        if not local.is_file() or local.stat().st_size != size:
            continue
        if _local_zip(local, size, pin, hashes, family, cancelled):
            return True
        raise ValueError("The adjacent runner archive failed SHA-256 verification.")
    return False


class _NoChecksum(ValueError):
    """No publisher evidence for these bytes. Integrity failures never take this route."""


def _official(path, family, sha, version, hashes, cancelled):
    """Fetch small metadata only. Never fetch a runner program or a distribution ZIP."""
    if family not in _FEEDS:
        raise _NoChecksum("No automatic checksum source is available.")
    seen = set()
    for tag, _, assets in _assets(family, version):
        managed_player._cancel(cancelled)
        if tag in seen:
            continue
        seen.add(tag)
        release = tag.removeprefix("vodka-continued-").removeprefix("v")
        # Never compare a different known revision or download a series of
        # sidecars to guess a version when an updater leaves no version info.
        if version != "unknown" and release != version and family != "darner":
            continue
        if version == "unknown" and len(seen) > 3:
            break
        read = _release_reader(family, tag, cancelled)
        try:
            if _publisher_inventory(family, assets, hashes, read):
                return release
        except _OtherRevision:
            if version == release:
                raise
            continue
        for asset in assets:
            name, size = asset["name"], asset.get("size")
            if family in _CLASSIC:
                if name != _CLASSIC[family][1]:
                    continue
            elif family == "darner":
                if name != "darner.exe":
                    continue
            elif not re.fullmatch(r"LarpMoreBetter-" + re.escape(release) + r"(?:-windows-x64)?\.zip", name, re.I):
                continue
            if type(size) is not int or not 0 < size <= _LIMIT:
                raise ValueError("Invalid official runner release size.")
            _asset_location(family, tag, asset)
            pin = runner_checksums.resolve(asset, assets, read)
            if family == "darner":
                if size == path.stat().st_size and pin == sha:
                    return release
                if release == version and (size != path.stat().st_size or pin):
                    raise ValueError("The selected program differs from the official release.")
            elif pin:
                try:
                    if _adjacent_release(path, family, name, size, pin, hashes, cancelled):
                        return release
                except _OtherRevision:
                    if version == release:
                        raise
    raise _NoChecksum("No publisher checksum matched the installation directly.")


def _inputs(path, family, sha):
    problem = adapters.probe(path, family)
    if problem:
        raise ValueError(problem)
    if not player.exact(path, sha):
        raise ValueError("The selected executable changed. Scan the installation again.")
    if not adapters.portable(family):
        from .runner_contract import manifest_issue
        if issue := manifest_issue(path, sha):
            raise ValueError(issue)
    if (sha in compatibility.HOSTS or sha in player.HOSTS or sha == compatibility.VODKA_NATIVE_HOST
            or sha in adapters.DARNER.values() or any(sha == pin.host for pin in player_component.CATALOG.values())
            or player.approval(path, sha)):
        raise ValueError("Use the existing profile for this known or adapted runner.")
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data.find(b"VEHICLE_FORGE_STARTUP_ARCHIVE") >= 0:
            raise ValueError("Use a separate profile for an adapted runner.")
    if player.conflicts(path.parent) or any((path.parent / name).exists() for name in (
            "vise.ini", "vise-vfs.ini", "xinput1_4.dll", "winmm.dll", "vise_core.dll", "runner-runtime.json")):
        raise ValueError("Select an original installation without injected runner components.")
    managed_player.check_location(path)


def verify(path, family, sha, *, consent, independent="", archive=None, version="unknown", cancelled=lambda: False):
    """Record the exact inventory and its origin status. Pairing is separate."""
    if consent is not True:
        raise PermissionError("Select an installation before checking its files.")
    if (not isinstance(family, str) or not adapters.adapter(family) or "-" in family
            or not isinstance(sha, str) or not re.fullmatch(_HEX, sha)):
        raise ValueError("Select a recognized runner and scan the exact executable.")
    managed_player._cancel(cancelled)
    path = Path(path)
    _inputs(path, family, sha)
    target = family + "-stock-" + sha
    if not isinstance(version, str) or not re.fullmatch(_VERSION, version):
        version = "unknown"
    if not isinstance(independent, str) or (archive is None and independent and independent.strip().lower() != sha):
        raise ValueError("The independent SHA-256 does not match the selected executable.")
    # Freeze one inventory before I/O. Compare the release bytes and the final
    # local recheck against that same inventory, even if the updater is running.
    hashes = {}
    for name, file in stock._runtime(path, target).items():
        managed_player._cancel(cancelled)
        player.regular(file)
        hashes[name] = sha if file == path else player.digest(file)
    hashes = stock.inventory_names(hashes, path, target)
    if adapters.adapter(family).graphics and not any(k.startswith("shader-replace/") for k in hashes):
        raise ValueError("The runner shader files are missing. Select a complete installation.")
    from .runner_manifest import installed
    canonical = adapters.adapter(family).executable or "runner.exe"
    originals = hashes
    if adapters.portable(family):
        canonical = path.name
        originals = dict(hashes)
        originals[path.name] = originals.pop("runner.exe")
    hint = installed(path, canonical, hashes=originals)
    if version == "unknown" and hint:
        version = hint
    runtime = stock._inventory_hash(hashes)
    if archive is not None:
        source = "independent SHA-256"
        code = independent.strip().lower()
        if (family not in (*_CLASSIC, "lmb", "vodka") or not re.fullmatch(_HEX, code)
                or code == sha):
            raise ValueError("Use the independently published SHA-256 of the entire runner ZIP.")
        local = Path(archive)
        if not local.is_absolute() or not _local_zip(local, local.stat().st_size, code, hashes, family, cancelled):
            raise ValueError("The selected release ZIP does not match the published SHA-256.")
    elif independent:
        source = "independent SHA-256"
        graphics = adapters.adapter(family).graphics
        if graphics:
            old_sha, expected = stock.PINS[graphics]
            companions = {k: v for k, v in hashes.items() if k != adapters.adapter(family).executable}
            canonical = adapters.ADAPTERS[graphics.partition("-")[0]].executable
            if stock._inventory_hash(companions | {canonical: old_sha}) != expected:
                raise ValueError("This runtime differs from the reviewed companion files. Verify a complete official release.")
        elif set(hashes) != {adapters.adapter(family).executable}:
            raise ValueError("An independent checksum verifies only a single-file release.")
    else:
        source = "official release"
        try:
            version = _official(path, family, sha, version, hashes, cancelled)
        except _NoChecksum:
            # This is an integrity baseline, not a publisher signature or an installation approval.
            source = adapters.UNVERIFIED
    return _record(path, target, version, runtime, source, cancelled, code if archive is not None else None)


def inspect_selected(path, *, cancelled, expected_family=None):
    """Fingerprint one selected outer runner. Never run a candidate to detect its family."""
    from .runner_identity import identify
    managed_player._cancel(cancelled)
    path = Path(path)
    player.regular(path)
    sha = player.digest(path)
    target = managed_player.identify(path, sha)
    if not target:
        evidence = identify(path, sha)
        if evidence.problem or not adapters.adapter(evidence.family):
            raise ValueError(evidence.message)
        if expected_family and evidence.family != expected_family:
            raise ValueError("This update uses a different runner family. Select it as a new installation.")
        target = verify(path, evidence.family, sha, consent=True, version=evidence.version, cancelled=cancelled)
    managed_player._cancel(cancelled)
    if expected_family and target.partition("-")[0] != expected_family:
        raise ValueError("The new runner is incompatible with the current profile.")
    if managed_player.check_source(path, sha) != target:
        raise ValueError("Runner files changed during setup. Select the original folder again.")
    if issue := stock.installation_issue(path, target):
        raise ValueError(issue)
    return target, sha


def _record(path, target, version, runtime, source, cancelled, archive_sha=None):
    family, sha = target.split("-stock-")
    managed_player._cancel(cancelled)
    with library.locked():
        _inputs(path, family, sha)
        if stock._fingerprint(stock.inventory_names(stock._runtime(path, target), path, target)) != runtime:
            raise ValueError("The installation changed during verification. Scan the original folder again.")
        receipt = adapters._receipt(sha)
        player.regular(receipt)
        managed_player._cancel(cancelled)
        if receipt.exists():
            prior = adapters.release(target)
            if not prior or prior["runtime"] != runtime:
                raise ValueError("This executable was previously verified with a different runtime.")
            if prior["source"] != adapters.UNVERIFIED or source == adapters.UNVERIFIED:
                return target
        receipt.parent.mkdir(parents=True, exist_ok=True)
        evidence = dict(schema=1, target=target, version=version, runtime=runtime, source=source)
        if adapters.portable(target):
            from .runner_identity import pe_metadata
            evidence["needsGraphics"] = not (path.parent / "D3D12" / "D3D12Core.dll").is_file()
            product = pe_metadata(path)[0]
            if re.fullmatch(r"[\w .+()-]{1,64}", product):
                evidence["product"] = product.title()
        if archive_sha is not None:
            evidence["archiveSha256"] = archive_sha
        save(receipt, evidence)
    return target
