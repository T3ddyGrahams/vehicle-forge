"""Review-pinned, compiler-free player preparation for a selected stock folder.

Trust lives in this module, never in the selected runner, a download or a user's
cache. Acquiring a component does not grant permission to execute it.
"""
from dataclasses import dataclass
from pathlib import Path
import shutil
import stat
import json
import tempfile
from urllib.parse import urlsplit
import zipfile

from . import player, source_player as source
from .runner_dependencies import MANIFEST, runtime_errors, shader_valid

NOTICES = ("licenses/COPYING.txt", "licenses/THIRD-PARTY.txt", "licenses/SOURCE.txt")


@dataclass(frozen=True)
class Pin:
    recipe: str
    host: str
    manifest: str
    archive: str
    size: int
    notices: bool = False
    url: str = ""
    corresponding_source: str = ""


# A public entry requires separately reviewed binary and corresponding-source
# locations. Private review candidates are available only when present locally.
CATALOG = {
    "lmb-0.8.1": Pin(
        "6c1d7f64a5c717a530ac07ef68dffd75d142a64734119c5638ddb3eaae5dae42",
        "f5c0e3845a76a7f4f67a41315f33f8f7ed6bdf1ee42ebd7bf343098baaf1c921",
        "7a159d2d44d1f5cc98dc714b59b3184670c1fd819b9ec8b8acd5c45bf89dc93f",
        "d72292cc2b254d4b9ec051729d2ed0aef336352feef22f51bc7f2b6247889c29",
        13816780),
    "vodka-0.9.0": Pin(
        "33fe39e540ff0e1c68d447a7fa270618527c3ed476bb571b4c2970d46b7b14d2",
        "92b7036fe912bf43bff8e324735328929f0033b0955b97ea158429fac26fdb1c",
        "77c9762024c725893987e8045751697788ced0ef69b5b991929ae057270bb10b",
        "30fa9edb8c6a91715e3b08dc2bc3ee4ae3c2ce60ff4e604e705825823f3d4b62",
        17990778),
}


def filename(target):
    return f"VehicleForge-{target}-{source.recipe(target)}.zip"


def review(target):
    pin = CATALOG.get(target)
    if pin is None or pin.recipe != source.recipe(target):
        return None
    if pin.url and (not pin.notices or any(
            urlsplit(s).scheme != "https" or not urlsplit(s).hostname or urlsplit(s).username is not None
            for s in (pin.url, pin.corresponding_source))):
        return None
    return pin


def available(target):
    pin = review(target)
    if pin and (pin.url or (player.OFFLINE / filename(target)).is_file()):
        return pin
    return None


def package_names(target):
    # The Microsoft runtime is acquired separately from its original provider.
    return [n for n in source.runtime_names(target) if not n.startswith("D3D12/")]


def _graphics(stock, result, spec, progress, stop, *, relative="D3D12"):
    """Reuse the exact DLL *and* both license files, even across runner versions."""
    files = spec["agilityFiles"]
    if not files:
        return
    folder = result / relative
    if not folder.is_relative_to(result) or ".." in folder.parts:
        raise ValueError("Invalid managed Direct3D path.")
    folder.parent.mkdir(parents=True, exist_ok=True)
    candidates = [stock.parent / relative]
    candidates += [source._cache(t) / "D3D12" for t in source.RECIPES]
    for candidate in candidates:
        source._cancel(stop)
        if candidate.is_dir() and all(player.exact(candidate / name, sha) for name, sha in files.items()):
            progress("Reusing verified Direct3D files…")
            folder.mkdir(exist_ok=True)
            for name in files:
                if (folder / name).exists():
                    raise ValueError("Graphics file overlaps an existing player dependency.")
                shutil.copyfile(candidate / name, folder / name)
            return
    source._obtain(source.AGILITY_PACKAGE, source.AGILITY,
                   lambda z: source._agility(z, folder, spec), progress, stop)


def extract(target, pin, path, dest, stop):
    """Require the exact recipe, a complete bounded inventory and independent file pins."""
    player.regular(path)
    if (pin.recipe != source.recipe(target) or not 0 < pin.size <= source.LIMIT
            or path.stat().st_size != pin.size or player.digest(path) != pin.archive):
        raise ValueError("Player package verification failed. Restore the matching package and retry.")
    names = set(package_names(target))
    if pin.notices:
        names.update(NOTICES)
    dest.mkdir()
    with zipfile.ZipFile(path) as z:
        if (len(z.infolist()) != len(names) or set(z.namelist()) != names
                or sum(e.file_size for e in z.infolist()) > 96 * 1024**2
                or z.getinfo(MANIFEST).file_size > 256 * 1024):
            raise ValueError("Unexpected player package contents.")
        for entry in z.infolist():
            source._cancel(stop)
            if (entry.orig_filename != entry.filename or entry.flag_bits & 1
                    or stat.S_ISLNK(entry.external_attr >> 16) or entry.external_attr & 0x400
                    or entry.file_size == 0):
                raise ValueError("Unsafe player package entry.")
            file = dest / entry.filename
            file.parent.mkdir(exist_ok=True, parents=True)
            with z.open(entry) as src, file.open("xb") as out:
                while chunk := src.read(1024**2):
                    source._cancel(stop)
                    out.write(chunk)
    revision, binary, _ = source.RUNNER_PROFILES[target]
    exe = dest / (binary + ".exe")
    if not player.exact(exe, pin.host) or not player.exact(dest / MANIFEST, pin.manifest):
        raise ValueError("Player files do not match the reviewed version.")
    spec = source.requirements(target, revision)
    manifest = json.loads((dest / MANIFEST).read_bytes())
    shaders = manifest.get("shaderSha256")
    if (manifest.get("schema") != 1 or manifest.get("revision") != revision
            or manifest.get("agilityPackage") != spec["agilityPackage"]
            or not isinstance(shaders, dict) or set(shaders) != set(spec["shaderFiles"])):
        raise ValueError("The shader inventory belongs to another player.")
    for name, sha in shaders.items():
        shader = dest / "shader-replace" / name
        if not shader_valid(shader) or not player.exact(shader, sha):
            raise ValueError("A required graphics file failed verification.")
    data = exe.read_bytes()
    if not all(marker in data for marker in source.MARKERS):
        raise ValueError("This player lacks required startup support.")


def prepare(stock, fingerprint, expected, *, consent, progress, cancelled):
    """The reviewed choice must remain the same through consent, download and staging."""
    from .platform_support import require_windows_runner
    require_windows_runner()
    from . import managed_player, runners
    import workspace_paths
    if not consent:
        raise PermissionError("Confirm the private player and VISE pairing first.")
    target = managed_player.check_source(stock, fingerprint)
    managed_player.check_workspace(stock, workspace_paths.root(runners.HOME))
    source._cancel(cancelled)
    pin = review(target)
    if not pin or pin.archive != expected:
        raise ValueError("The player version changed. Select the original installation again.")
    if source.pointer(target).is_file():
        return source.cached(target, pin.host)
    scratch = source.workspace()
    scratch.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(scratch).free < pin.size + 96 * 1024**2:
        raise ValueError("Free some space on the local drive and retry player setup.")
    with tempfile.TemporaryDirectory(dir=scratch, prefix="component-") as tmp:
        root = Path(tmp)
        path = player.OFFLINE / filename(target)
        player.regular(path)
        if not path.is_file():
            if not pin.url:
                raise ValueError("The local player package is missing. Restore it and retry.")
            progress("Downloading the verified player for " + target + "…")
            path = root / filename(target)
            player._windows_download(path, cancelled, url=pin.url, limit=pin.size)
        source._cancel(cancelled)
        progress("Verifying the player, graphics libraries and shaders…")
        try:
            extract(target, pin, path, root / "Player", cancelled)
        except zipfile.BadZipFile as exc:
            raise ValueError("Damaged player package. Restore its original files and retry.") from exc
        revision = source.RUNNER_PROFILES[target][0]
        spec = source.requirements(target, revision)
        _graphics(stock, root / "Player", spec, progress, cancelled)
        if runtime_errors(root / "Player", spec, revision):
            raise ValueError("The graphics files could not be verified. Restore the matching package.")
        record = dict(schema=1, target=target, recipe=pin.recipe, host=pin.host,
                      manifest=pin.manifest, component=pin.archive)
        return source.install_cache(stock, fingerprint, root, record, cancelled)
