"""Verified Vise Forge and official VISE packages. Never fetch, clone, repair or change a host or launcher."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import ssl
import subprocess
import urllib.error
import tempfile
import urllib.request
import zipfile

from .local_pairing import UPSTREAM_097, RUNNER_PROFILES, approval_path, approval
from .compatibility import BUILD
from .runner_selection import executable_architecture
from .runner_dependencies import runtime_errors, requirements

HOSTS = {
    "1a0d45645bcffb4610007be22a5a5d79a42a5b0d586fbc87959fd375cb75668e": "vodka-0.9.0",
    "001607591f83436dbbb497c1831f48f20efdc9ea455e2f2ddeb1182777dfe581": "lmb-0.8.1",
}
ASSET = "VISE-Runner-Bundle-0.9.7-windows-x64.zip"
URL = "https://github.com/letilav0/VISE/releases/download/v0.9.7/" + ASSET
# Matches both the release API asset digest and upstream SHA256SUMS.txt.
PIN = "22a939caae53e8982e54e299b98d354dc501dd2632234c28a84c3f2228f204e8"
SIZE = 16076139
# The acquisition pin is separate from the path-bound approval for each player.
FORGE_VERSION = "0.9.10-forge.19"
FORGE_SOURCE = "e095cdb15b4b722cb01e1b9a16bc6605bcbdaf64"
FORGE_UPSTREAM = "331c34c436040ece900668ce9da5e3d89cd6210f"
LAYERED_ASSET = f"Vise-Forge-{FORGE_VERSION}-windows-x64.zip"
LAYERED_URL = f"https://github.com/zexrox/vise-forge/releases/download/v{FORGE_VERSION}/{LAYERED_ASSET}"
LAYERED_PIN = "1aaffabb8506d8ac8dfda07679a91ff20fd149f358d4b8d99f424e8a1cf94d53"
LAYERED_SIZE = 5005867
FORGE_0910 = {
    "plugins/vise-menu.asi": "a7b4e3a13ef0ae66e60c43583a33f573d21ec4133405f2af3a06e8bcb989b637",
    "plugins/vise-vfs.asi": "242d255a561c0464370ac98ce4cb62472aec5bc4989ed0327c51fb1bacb54c4b",
    "profiles/1.0.2.1.json": "4716aff968e8541f5920d983673c901961a6a1db96353110e928ff70d6bdfa22",
    "profiles/natives.1.0.2.1.json": "2ae5631f14f1c71ba3309ec6371226841128af288c10c6068c3819b2e24e15fd",
    "vise_core.dll": "4672ac5f4eb7b75fe6f3160d9f5684c7c0cd93121b3376c3667a95c9a6ff1138",
    "xinput1_4.dll": "94741491330f40cf3fd035e3d76cec038fa3417f1bc52d656bbc56308391d204"
}
# Separate entry point for distributions that provide a normal mods folder.
# The managed fallback never loads the mod entry point beside its input proxy.
MOD_ENTRY = "VehicleForge.dll"
MOD_PIN = "1faa8f17a122e181d7e2ef2c46ba864bb79ea80affdcfe8d528bc2aec21adaec"
# A packaging declaration for the pinned single-resource adapter.
# No host names, versions or release lists are part of this capability.
STREAM_CATALOGUE = True
# Verified uncompressed payloads for a bundled build. A downloaded
# distribution measures its own archive once available.
LAYERED_FOOTPRINT = 12928360
MOD_FOOTPRINT = 13088104
MOD_NOTICES = ("licenses/VehicleForge.txt", "licenses/EngineModel.txt")
FORGE_NOTICES = ("licenses/VISE.txt", "licenses/vicehook.txt", "licenses/Kerosene.txt",
                 "licenses/ViseForge.txt", "licenses/DearImGui.txt", "licenses/NativePreview.txt",
                 "licenses/OpenRage.txt", "licenses/ProggyClean.txt", "licenses/Runtime.txt",
                 "licenses/MicrosoftSTL.txt")
NOTICES = ("licenses/VISE.txt", "licenses/vicehook.txt", "licenses/Kerosene.txt", "licenses/Luau.txt")
SCOPE = "upstream-097-player"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def regular(path):
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise ValueError("Select an ordinary local folder without links.")
    if path.exists() and not path.is_dir() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("A linked or special file cannot be used.")


def exact(path, expected):
    regular(path)
    return (path.is_file() and digest(path) == expected
            and (path.suffix.lower() not in (".dll", ".asi", ".exe")
                 or executable_architecture(path) == "x64"))


def reserved(part):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def check_entries(z, *, root=ASSET[:-4]):
    seen = set()
    for entry in z.infolist():
        name = entry.orig_filename
        parts = name.rstrip("/").split("/")
        if (name != entry.filename or "\\" in name or ":" in name or
                parts[0] != root or any(p in ("", ".", "..") or
                p.endswith((" ", ".")) or reserved(p) for p in parts)
                or PurePosixPath(name).is_absolute() or name.casefold().rstrip("/") in seen
                or stat.S_ISLNK(entry.external_attr >> 16) or entry.external_attr & 0x400
                or entry.flag_bits & 1):
            raise ValueError("Unsafe or duplicate path in VISE archive.")
        seen.add(name.casefold().rstrip("/"))


OFFLINE = Path(__file__).resolve().parents[1] / "Offline"


def cache_base(*, layered=False):
    from compiler.workspace_paths import cache_root
    return cache_root(Path(os.environ["LOCALAPPDATA"]) / "VehicleForge") / "VISE" / (LAYERED_PIN if layered else PIN)


def _save_response(response, file, cancelled, limit=None):
    if limit is None:
        limit = SIZE
    with file.open("xb") as out:
        while chunk := response.read(256 * 1024):
            if cancelled():
                raise InterruptedError("Setup cancelled. Your profile is unchanged.")
            if out.tell() + len(chunk) > limit:
                raise ValueError("Unexpected download size.")
            out.write(chunk)


def _windows_download(file, cancelled, *, url=None, limit=None):
    """Use Windows certificate chain discovery when embedded Python lacks an issuer."""
    import ctypes
    if limit is None:
        limit = SIZE
    if url is None:
        url = URL
    folder = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder))
    if not 0 < length < len(folder):
        raise ValueError("Could not locate the Windows download tool.")
    exe = Path(folder.value) / "curl.exe"
    if not exe.is_file():
        raise ValueError("Windows could not verify the download. See Quick Start for offline setup.")
    if cancelled():
        raise InterruptedError("Setup cancelled. Your profile is unchanged.")
    # Disable curl configuration. Only the fixed upstream URL and HTTPS redirects
    # are permitted. fetch() enforces the same length and SHA-256 on either path.
    args = [str(exe), "-q", "--proto", "=https", "--proto-redir", "=https",
            "--location", "--max-redirs", "5", "--fail", "--silent",
            "--connect-timeout", "15", "--max-time", "90", "--max-filesize", str(limit), url]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            _save_response(proc.stdout, file, cancelled, limit)
            if proc.wait(timeout=10):
                raise ValueError("Windows could not download " + file.name + " securely. Check the connection, "
                                 "date and Windows updates, then retry or use the verified offline ZIP.")
        finally:
            if proc.poll() is None:
                proc.kill()


def _bundle(layered):
    if not isinstance(layered, bool):
        raise ValueError("Invalid VISE selection.")
    if layered:
        return FORGE_VERSION, LAYERED_ASSET, LAYERED_URL, LAYERED_PIN, LAYERED_SIZE, FORGE_0910
    return "0.9.7", ASSET, URL, PIN, SIZE, UPSTREAM_097


def fetch(progress, cancelled, *, layered=False):
    version, asset, url, pin, size, _ = _bundle(layered)
    if layered and not url:
        if cancelled():
            raise InterruptedError("Setup cancelled. Your profile is unchanged.")
        progress(f"Checking bundled Vise Forge {version}…")
        local = OFFLINE / asset
        if local.is_file() and local.stat().st_size == size and exact(local, pin):
            return local
        cached = cache_base(layered=True) / asset
        if exact(cached, pin):
            return cached
        raise ValueError("Restore the verified runtime from this Studio build and retry.")
    cache = cache_base(layered=True) if layered else cache_base()
    regular(cache)
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / asset
    if cancelled():
        raise InterruptedError("Setup cancelled. Your profile is unchanged.")
    if exact(target, pin):
        return target
    runtime = "Vise Forge" if layered else "VISE"
    local = OFFLINE / asset
    if local.is_file() and local.stat().st_size == size and exact(local, pin):
        progress(f"Verifying the local {runtime} {version} archive…")
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            file = Path(tmp) / asset
            shutil.copyfile(local, file)
            if cancelled():
                raise InterruptedError("Setup cancelled. Your profile is unchanged.")
            if not exact(file, pin):
                raise ValueError("The VISE archive changed. Check the original ZIP and retry.")
            os.replace(file, target)
        return target
    progress(f"Downloading {runtime} {version} from GitHub ({size / 1024**2:.1f} MiB)…")
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        file = Path(tmp) / asset
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                if not response.url.startswith("https://"):
                    raise ValueError("Secure download unavailable.")
                _save_response(response, file, cancelled, size)
        except urllib.error.URLError as exc:
            if os.name != "nt" or not isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise
            progress("Checking the GitHub certificate with Windows…")
            if layered:
                _windows_download(file, cancelled, url=url, limit=size)
            else:
                _windows_download(file, cancelled)
        if cancelled():
            raise InterruptedError("Setup cancelled. Your profile is unchanged.")
        if file.stat().st_size != size or not exact(file, pin):
            raise ValueError("The VISE download failed verification. Retry download.")
        os.replace(file, target)
    return target


def extract(source, stage, *, layered=False, mod=False):
    _, asset, _, pin, _, components = _bundle(layered)
    if mod and not (layered and MOD_PIN):
        raise ValueError("This distribution does not include the native mod adapter.")
    if not exact(source, pin):
        raise ValueError("The cached VISE archive failed verification.")
    with zipfile.ZipFile(source) as z:
        check_entries(z, root=asset[:-4])
        notices = FORGE_NOTICES if layered else NOTICES
        archive_components = components
        if layered and MOD_PIN:
            notices = (*notices, *MOD_NOTICES)
            archive_components = {**components, MOD_ENTRY: MOD_PIN}
        if layered:
            prefix = asset[:-4] + "/"
            expected = {prefix + name for name in (*archive_components, *notices, "manifest.json")}
            if set(z.namelist()) != expected:
                raise ValueError("Unexpected Vise Forge archive contents.")
            manifest = z.getinfo(prefix + "manifest.json")
            if manifest.file_size > 32768 or json.loads(z.read(manifest)) != dict(
                    schema=1, version=FORGE_VERSION, source=FORGE_SOURCE,
                    upstream=FORGE_UPSTREAM, components=archive_components):
                raise ValueError("The Vise Forge manifest is incompatible. Download the matching runtime again.")
        for key in (*archive_components, *notices):
            if key == MOD_ENTRY and not mod or key == "xinput1_4.dll" and mod:
                continue
            item = z.getinfo(asset[:-4] + "/" + key)
            if item.file_size > 16 * 1024 * 1024:
                raise ValueError("Unexpected component size.")
            dest = stage / key
            dest.parent.mkdir(exist_ok=True, parents=True)
            with z.open(item) as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            if key in archive_components and not exact(dest, archive_components[key]):
                raise ValueError("The VISE file set is incompatible.")


def conflicts(root):
    """The proxy uses the host directory. Never share it with another provider."""
    for name in ("plugins", "profiles"):
        folder = root / name
        regular(folder)
        if folder.exists():
            for child in folder.rglob("*"):
                regular(child)
                if child.is_file() and child.suffix.casefold() in (".asi", ".dll", ".luau", ".lua"):
                    if child.relative_to(root).as_posix() not in UPSTREAM_097:
                        return True
    return any(p.suffix.casefold() == ".asi" for p in root.iterdir())


def inspect_host(exe, fingerprint, *, built=None):
    regular(exe)
    target = HOSTS.get(fingerprint)
    if built:
        from .source_player import matches
        if not matches(exe, fingerprint, built):
            raise ValueError("The reviewed local build changed. Prepare it again.")
        target = built
    if not target or not exact(exe, fingerprint):
        raise ValueError("Choose a supported, already adapted runner.")
    revision, binary, _ = RUNNER_PROFILES[target]
    if exe.name.lower() != binary + ".exe":
        raise ValueError("Keep the original runner filename.")
    if runtime_errors(exe.parent, requirements(target, revision), revision):
        raise ValueError("This runner is incomplete. Select a complete local installation.")
    if conflicts(exe.parent):
        raise ValueError("This folder contains other plugins. Choose a separate adapted installation.")
    return target, revision


def activate(exe, fingerprint, *, consent, progress, cancelled, source=None, built=None):
    """Publish missing files only, then bind user approval last. No in-place upgrades."""
    from .reference_host import idle
    from .library import locked
    if not consent:
        raise PermissionError("Confirm this specific runner and VISE pairing first.")
    target, revision = inspect_host(exe, fingerprint, built=built)
    extra = {}
    if built:
        from .source_player import recipe
        from .managed_player import folder_for
        if exe.parent != folder_for(exe.parent.parent.parent.name):
            raise ValueError("Use the managed player folder for a local build.")
        extra["sourceRecipe"] = recipe(built)
    policy = approval_path(exe)
    regular(policy)
    if policy.exists() and (approval(exe, fingerprint) or {}).get("scope") != SCOPE:
        raise ValueError("This installation already belongs to another profile. Select a separate folder.")
    root = exe.parent
    needed = []
    for key, expected in UPSTREAM_097.items():
        dest = root / key
        if not exact(dest, expected):
            if dest.exists():
                raise ValueError("A different VISE file is already present. Select a separate folder.")
            needed.append(key)
    progress("Checking original VISE files…")
    reuse = bool(needed and source and all(exact(source / k, v) for k, v in UPSTREAM_097.items()))
    archive = fetch(progress, cancelled) if needed and not reuse else None
    with locked(), tempfile.TemporaryDirectory(dir=root, prefix=".vf-player-") as tmp:
        stage = Path(tmp)
        if reuse:
            progress("Reusing verified VISE files from the original folder…")
            for key in needed:
                if cancelled():
                    raise InterruptedError("Setup cancelled.")
                dest = stage / key
                dest.parent.mkdir(exist_ok=True, parents=True)
                regular(source / key)
                with (source / key).open("rb") as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
                if not exact(dest, UPSTREAM_097[key]):
                    raise ValueError("The VISE files changed during setup. Check the original installation.")
        if archive:
            progress("Checking VISE files and game profiles…")
            extract(archive, stage)
        created = []
        folders = []
        try:
            idle({"process": exe.name})
            inspect_host(exe, fingerprint, built=built)
            # The proxy loads the other modules, so make it visible last.
            for key in sorted(needed, key=lambda n:n=="xinput1_4.dll"):
                if cancelled():
                    raise InterruptedError("Setup cancelled.")
                dest = root / key
                regular(dest)
                if not dest.parent.exists():
                    dest.parent.mkdir()
                    folders.append(dest.parent)
                if dest.exists():
                    raise ValueError("Folder changed during setup.")
                # Windows rename fails when another process created the destination.
                (stage / key).rename(dest)
                created.append((dest, UPSTREAM_097[key]))
            idle({"process": exe.name})
            if not all(exact(root / k, v) for k, v in UPSTREAM_097.items()):
                raise ValueError("The installed VISE set changed during verification.")
            inspect_host(exe, fingerprint, built=built)
            if cancelled():
                raise InterruptedError("Setup cancelled.")
            if not policy.exists():
                policy.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=policy.parent) as temp:
                    record = Path(temp) / "approval.json"
                    record.write_text(json.dumps(dict(schema=1, scope=SCOPE, titleBuild=BUILD,
                        runner=target, startupAbi=1, upstreamRevision=revision,
                        hostSha256=fingerprint, componentSha256=UPSTREAM_097,
                        startupArchiveOverlay=1, **extra)), encoding="utf-8")
                    created_policy = digest(record)
                    record.rename(policy)
                    created.append((policy, created_policy))
            if (approval(exe, fingerprint) or {}).get("scope") != SCOPE:
                raise ValueError("The local pairing was not accepted.")
        except BaseException:
            for dest, expected in reversed(created):
                if exact(dest, expected):
                    dest.unlink()
            for folder in reversed(folders):
                if not any(folder.iterdir()):
                    folder.rmdir()
            raise
