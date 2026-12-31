"""Optional photographic light probes. All presets and thumbnails are local by default.

No network request on load, switch, startup or restore. The user must choose
a download in the panel. Metadata, credits and digests are part of the build.
"""
import hashlib
from pathlib import Path
import tempfile
from typing import NamedTuple
from urllib import request
from urllib.error import URLError


class Probe(NamedTuple):
    key: str
    author: str
    length: int
    sha: str
    settings: tuple
    rotation: float = 0.

    @property
    def filename(self):
        return self.key + "_2k.hdr"

    @property
    def url(self):
        return "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/2k/" + self.filename

    @property
    def title(self):
        return self.key.replace("_", " ").title()

    def matches(self, path):
        if not path.is_file() or path.stat().st_size != self.length:
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == self.sha


# Sources https://polyhaven.com/a/<key> · CC0 https://polyhaven.com/license
PHOTOS = {
    "Sunny avenue": Probe("wide_street_02", "Sergej Majboroda", 6171515,
        "d4b865960adb835f7eed17cf47faaa33aa026fc7854bab3f27897bd9f628ad55",
        (1,36,20,2.4,5750,.78,1.,-.35), 152.),
    "Urban street": Probe("urban_street_02", "Andreas Mischok", 6905905,
        "cc3a48a0e2819786a133ccee33a81dfcf9692f6a7dbc3abeaebea43077892838",
        (1,18,37,.28,6800,.91,.94,-.15), 119.),
    "Canal sunset": Probe("venice_sunset", "Greg Zaal", 5723224,
        "cbfac020ee17ab36016ccc7fbe9020b828587b9864af6ecda0a93089914889a6",
        (3,36,4,1.9,3450,.77,.82,-.26), 77.),
    "Blue hour": Probe("modern_evening_street", "Grzegorz Wronkowski", 6418864,
        "bf137341121135c18be55d1aa905e938946b40b97b5877b5b388de56ba282e3e",
        (1,97,26,.36,4600,.65,.85,-.54), -134.),
    "Night city": Probe("modern_buildings_night", "Greg Zaal", 6485327,
        "631e7179f5719100336770a13c5f1398d3bdf43b9c6d96ee3970737568b4ddcd",
        (2,-120,18,.24,4200,.66,.29,-.65), -112.),
}


def location(home, item):
    from workspace_paths import cache_root
    from vehicle_runtime.package_storage import ordinary_path
    path = cache_root(home) / "Studio" / "Environments" / item.filename
    for node in (path.parent.parent.parent, path.parent.parent, path.parent, path):
        if node.exists() or node.is_symlink():
            ordinary_path(node)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Choose a workspace with a regular local Studio environment cache.")
    return path


def cached(home, item):
    path = location(home, item)
    if path.exists():
        if not item.matches(path):
            raise ValueError(f"{item.filename} has changed. Move it out of the workspace environment cache to download again.")
        return path


class DirectOnly(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Expected the original Poly Haven download.")


def fetch(home, item, *, progress, cancelled):
    from concurrent.futures import CancelledError
    from vehicle_runtime.package_storage import require_space
    if item not in PHOTOS.values():
        raise ValueError("Unknown environment.")
    target = cached(home, item)
    if target:
        return target
    if cancelled():
        raise CancelledError()
    target = location(home, item)
    target.parent.mkdir(parents=True, exist_ok=True)
    require_space(target.parent, item.length, "environment download")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        path = Path(temp) / item.filename
        try:
            opener = request.build_opener(DirectOnly)
            with opener.open(item.url, timeout=16) as response, path.open("xb") as f:
                if response.url != item.url:
                    raise ValueError("The environment source changed.")
                while chunk := response.read(128*1024):
                    if cancelled():
                        raise CancelledError()
                    if f.tell() + len(chunk) > item.length:
                        raise ValueError("The environment size did not match.")
                    f.write(chunk)
                    progress("Receiving " + item.title, f.tell()//1024, item.length//1024)
        except URLError as exc:
            raise OSError("Poly Haven is unavailable. Use a built-in studio or a local panorama.") from exc
        if not item.matches(path):
            raise ValueError("The environment did not match its expected SHA-256 digest.")
        if cancelled():
            raise CancelledError()
        if target != location(home, item) or target.exists():
            raise ValueError("The workspace changed during download. Select the environment again.")
        path.replace(target)
    return target
