"""Vehicle Forge release identity, GitHub discovery and authenticated package format.

The public key is provisioned out of band. Neither an archive nor an API
response can supply a replacement key. No project or runner data is sent.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import zipfile

VERSION = "v0.1.0-alpha.1"
ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/zexrox/vehicle-forge"
API = "https://api.github.com/repos/zexrox/vehicle-forge/releases"
PUBLIC = "BgIAAACkAABSU0ExAAwAAAEAAQA115csD2HjLjeKHY6PVMnsGKBQv9JNt87pF/w+DjDU9F3K9lm45DOOCdjuaBedotw0Z8v0xCmpiMJvjebApnJ7P3Tjn7/S4tQKuvE4IWe1y0R1swiTPWEA67kQ1YHuEhqYHoR7VSM2qurfswlBwTFWXB2PqUo3ghfTeqwaWQ4U/9KM9aaIj/q8VGeGOKpFapXzUNANhrx0Sst6SNy0e8LNlY27LdeUQQ5TK/M1/mga75fOfUYdlY2iTXJBi1G/MT6EGmr1CCzNnGoSyekg4MZMwFyyFuQBkF9QwJkRKLKS5OyWcT11dKr35Ta3LNupOBA3IlzEZVuiu940n1dgs205bDBrdnEDz5c38Dje+cdLxRyr2QSnPGOuFyqyQ9Kp6NHZt4kTv/3apUVxLXFdHV/LUS3XLgbhMeVNBwxIFoVHsfWYT2YDBr6/42R5IKlnIuZI0GOZMGNIq1B+05TDVKrymtKSjKcBWZasGtJsaUg/D7cZ/P4/qmI0EO4/srdYPNU="
INDEX = "VehicleForge.files.json"
MAX_ZIP = 1024**3
MAX_FILES = 12000
MAX_TOTAL = 3 * MAX_ZIP
REQUIRED = {"VehicleForge.exe", "Start Vehicle Forge.cmd", "studio/main.py",
            "vehicle_runtime/app_release.py", "vehicle_runtime/app_update.py",
            "studio/support_report.py", "studio/application_panel.py",
            "vehicle_runtime/maintenance.py", "vehicle_runtime/player.py", "tools/bootstrap.py"}
CHANNELS = ("Stable", "Preview")
SECRETLESS = {"User-Agent": "Vehicle-Forge-Studio", "Accept": "application/vnd.github+json"}
_ID = r"[0-9A-Za-z-]+"
_SEMVER = re.compile(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                     rf"(?:-({_ID}(?:\.{_ID})*))?(?:\+{_ID}(?:\.{_ID})*)?")


def require(ok, message="The release manifest is incomplete or incompatible."):
    if not ok:
        raise ValueError(message)


def version(value):
    match = isinstance(value, str) and len(value) < 128 and _SEMVER.fullmatch(value)
    require(match, "Unknown version format.")
    a, b, c, pre = match.groups()
    parts = []
    for item in pre.split(".") if pre else ():
        require(not (item.isdigit() and item.startswith("0") and len(item) > 1))
        parts.append((0, int(item)) if item.isdigit() else (1, item))
    return int(a), int(b), int(c), not pre, tuple(parts)


def default_channel(value=VERSION):
    return "Stable" if version(value)[3] else "Preview"


def filename(tag):
    version(tag)
    return f"Vehicle-Forge-{tag}-Windows-x64.zip"


def selected(rows, channel):
    require(channel in CHANNELS)
    choices = []
    for row in rows:
        try:
            if row["draft"] is not False:
                continue
            tag = row["tag_name"]
            key = version(tag)
            if channel == "Stable" and (row["prerelease"] or not key[3]):
                continue
            name = filename(tag)
            wanted = (name, name+".manifest.json", name+".manifest.json.sig")
            sizes = {}
            for a in row["assets"]:
                if a["name"] in wanted:
                    expected = f"{REPO}/releases/download/{tag}/{a['name']}"
                    require(a["browser_download_url"].replace("%2B", "+") == expected)
                    require(a.get("state") == "uploaded" and a["name"] not in sizes)
                    sizes[a["name"]] = a["size"]
            require(len(sizes) == 3 and 0 < sizes[name] <= MAX_ZIP)
            require(sizes[wanted[1]] <= 16384 and sizes[wanted[2]] == 384)
            choices.append((key, dict(tag=tag, size=sizes[name], date=str(row["published_at"])[:10],
                                      notes=str(row.get("body") or "")[:6000])))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return max(choices, key=lambda x: x[0])[1] if choices else None


class Delivery(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        require(not req.full_url.startswith(API) and dest.scheme == "https"
                and dest.netloc in ("release-assets.githubusercontent.com", "objects.githubusercontent.com",
                                    "github-releases.githubusercontent.com"),
                "Unexpected download redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def stream(url, limit, sink, notify=lambda n: None):
    require(url.startswith((API+"?", REPO+"/releases/download/")))
    request = urllib.request.Request(url, headers=SECRETLESS)
    total = 0
    try:
        with urllib.request.build_opener(Delivery).open(request, timeout=25) as response:
            require(response.status == 200 and int(response.headers.get("Content-Length", 0)) <= limit)
            while chunk := response.read(256 * 1024):
                total += len(chunk)
                require(total <= limit, "Unexpected download size.")
                sink(chunk)
                notify(total)
            require(total == int(response.headers.get("Content-Length", total)), "Download interrupted.")
    except urllib.error.HTTPError as error:
        if error.code in (403, 429):
            raise ValueError("GitHub request limit reached. Try again later.") from error
        raise


def read_url(url, limit):
    body = bytearray()
    stream(url, limit, body.extend)
    return bytes(body)


def discover(channel, fetch=read_url):
    rows = []
    for page in range(1, 101):
        batch = json.loads(fetch(f"{API}?per_page=100&page={page}", 12*1024**2))
        require(isinstance(batch, list))
        rows.extend(batch)
        if len(batch) < 100:
            return selected(rows, channel)
    raise ValueError("The release listing was incomplete.")


def regular(path):
    info = path.lstat()
    return (stat.S_ISREG(info.st_mode) and not reparse(info) and info.st_nlink == 1)


def reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0)
                                              & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe(path):
    require(path.is_absolute() and ".." not in path.parts)
    for part in (path, *path.parents):
        try:
            require(not reparse(part.lstat()), "Linked folders are not supported here.")
        except FileNotFoundError:
            pass
    return path


def checksum(path):
    require(regular(safe(path)), "File replaced or linked.")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(path, data):
    safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def atomic(path, obj):
    safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as file:
            json.dump(obj, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def state():
    return safe(Path(os.environ["LOCALAPPDATA"]) / "VehicleForge" / "Updates")


def check(channel, automatic=False):
    require(channel in CHANNELS)
    if not automatic:
        result = discover(channel)
    else:
        cache = state() / (channel + ".json")
        try:
            then, record, result = json.loads(cache.read_bytes())
            if 0 <= time.time()-then < (21600 if record else 3600):
                return result
        except (OSError, ValueError, TypeError):
            pass
        atomic(cache, [time.time(), False, None])
        result = discover(channel)
    atomic(state() / (channel + ".json"), [time.time(), True, result])
    return result


def authenticate(data, signature):
    require(sys.platform == "win32" and len(signature) == 384, "Unsupported package signature.")
    # Windows CryptoAPI, PKCS#1 v1.5 / SHA-256. Only fixed-size base64 inputs.
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    ps = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    code = ("$ErrorActionPreference='Stop';"
            "$k=[Security.Cryptography.RSACryptoServiceProvider]::new();$k.PersistKeyInCsp=$false;"
            f"$k.ImportCspBlob([Convert]::FromBase64String('{PUBLIC}'));"
            f"if(!$k.VerifyHash([Convert]::FromBase64String('{b64(hashlib.sha256(data).digest())}'),"
            f"'SHA256',[Convert]::FromBase64String('{b64(signature)}'))){{exit 1}};exit 0")
    status = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", code],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=25)
    require(status.returncode == 0, "Invalid release signature. Nothing was installed.")


def validate_names(names):
    seen = set()
    for name in names:
        require(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9._+ @()/~-]{1,220}", name)
                and name.casefold() not in seen, "Unexpected or duplicate archive path.")
        seen.add(name.casefold())
        for part in name.split("/"):
            require(part and not part.endswith((".", " ")) and not part.startswith(" ")
                    and part.casefold() != ".git" and not re.fullmatch(
                        r"(?i)(nul|aux|con|prn|com[0-9]|lpt[0-9])", part.split(".")[0].rstrip()),
                    "Unsafe archive path.")


def manifest(data, sig, tag, *, inventory=False, kinds=("release",)):
    authenticate(data, sig)
    doc = json.loads(data)
    require(doc["schema"] == 1 and doc["platform"] == "Windows-x64" and doc["version"] == tag
            and doc["kind"] in kinds and doc["package"] == filename(tag)
            and re.fullmatch("[0-9a-f]{12,64}", doc["revision"]))
    if inventory:
        files = doc["files"]
        require(REQUIRED <= files.keys() and len(files) <= MAX_FILES)
        validate_names([*files, INDEX, INDEX+".sig"])
        require(all(re.fullmatch("[0-9a-f]{64}", s) for s in files.values()))
        require(files.get("Offline/Vise-Forge-"+doc["runtime"]+"-windows-x64.zip") == doc["runtimeSha256"])
    else:
        require(0 < doc["size"] <= MAX_ZIP and re.fullmatch("[0-9a-f]{64}", doc["sha256"]))
    return doc


def inspect(root, tag=VERSION, *, kinds=("release",), full=True):
    path = safe(root/INDEX)
    sig = safe(root/(INDEX+".sig"))
    require(regular(path) and regular(sig) and path.stat().st_size < 4*1024**2 and sig.stat().st_size == 384)
    doc = manifest(path.read_bytes(), sig.read_bytes(), tag, inventory=True, kinds=kinds)
    if full:
        from .runner_selection import executable_architecture
        require(executable_architecture(safe(root/"VehicleForge.exe")) == "x64",
                "The Windows starter is not an x64 executable.")
        for name, value in doc["files"].items():
            require(checksum(root/name) == value, "An application file is missing or modified.")
    return doc


def unpack(archive, dest, tag, *, kinds=("release",)):
    require(not safe(dest).exists())
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        require(len(entries) <= MAX_FILES+2)
        validate_names(i.filename for i in entries)
        for i in entries:
            require(i.filename == i.orig_filename and not i.flag_bits & 1 and
                    stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG)
                    and not i.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        total = sum(i.file_size for i in entries)
        require(total <= MAX_TOTAL and shutil.disk_usage(dest.parent).free > total+64*1024**2,
                "Not enough space to stage this update.")
        require(z.getinfo(INDEX).file_size < 4*1024**2 and z.getinfo(INDEX+".sig").file_size == 384)
        doc = manifest(z.read(INDEX), z.read(INDEX+".sig"), tag, inventory=True, kinds=kinds)
        require(set(z.namelist()) == set(doc["files"]) | {INDEX, INDEX+".sig"})
        dest.mkdir()
        # Persist the signed ownership map before the first payload byte.
        for i in sorted(entries, key=lambda x: (not x.filename.startswith(INDEX), x.filename)):
            target = safe(dest/i.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as source, target.open("xb") as dest_file:
                shutil.copyfileobj(source, dest_file)
    return inspect(dest, tag, kinds=kinds)
