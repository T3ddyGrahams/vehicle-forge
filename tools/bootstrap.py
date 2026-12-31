"""Source ZIP entry point. Use the hashed wheel locks without pip or Git."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from urllib.parse import urlparse
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if os.name == "nt":
    CACHE = Path(os.environ["LOCALAPPDATA"]) / "VehicleForge" / "Studio"
else:
    from vehicle_runtime.platform_support import local_app_data
    CACHE = local_app_data() / "VehicleForge" / "Studio"
LOCK = ROOT / f"studio/windows-runtime-py3{sys.version_info.minor}.lock"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pins():
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            spec, pin = line.split(" --hash=sha256:")
            yield *spec.split("=="), pin


def wheel(name, version, expected, *, offline=False):
    # Bootstrap runs under -I before the editor or its packages are importable.
    # Only the installed editor needs to remain available with a disconnected drive.
    sys.path.insert(0, str(ROOT))
    try:
        from compiler.workspace_paths import cache_root
        folder = cache_root(CACHE.parent) / CACHE.name / "wheels"
    finally:
        sys.path.pop(0)
    if folder.resolve() != folder:
        raise ValueError("Choose a local cache without links.")
    folder.mkdir(exist_ok=True, parents=True)
    for path in folder.glob("*.whl"):
        if (path.is_file() and path.resolve() == path and
                path.name.casefold().startswith(name.replace("-", "_").casefold()+"-") and sha(path) == expected):
            return path
    # Optional recovery from the user's own downloads. Never load code in place.
    sources = [ROOT / "Offline"]
    if folder != CACHE / "wheels":
        sources.insert(0, CACHE / "wheels")  # Verified pre-migration cache, read only.
    for path in (p for local in sources for p in local.glob("*.whl")):
        if (not path.name.casefold().startswith(name.replace("-", "_").casefold()+"-")
                or not path.is_file() or path.resolve()!=path or path.stat().st_size > 200_000_000):
            continue
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            checked = Path(temp)/path.name
            shutil.copyfile(path, checked)
            if sha(checked) == expected:
                print(f"Verified {name} {version} from Offline.", flush=True)
                return checked.replace(folder/path.name)
    if offline:
        raise ValueError(f"{name} {version} is missing from the offline cache or failed verification.")
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urlopen(url, timeout=25) as r:
        if not r.url.startswith("https://pypi.org/"):
            raise ValueError("Unexpected package source")
        choices = json.loads(r.read(4_000_000))["urls"]
    item = next((p for p in choices if p["digests"]["sha256"] == expected), None)
    if not item or not item["url"].startswith("https://files.pythonhosted.org/"):
        raise ValueError(f"No reviewed wheel available for {name}.")
    filename = item["filename"]
    if Path(filename).name != filename or ":" in filename or not filename.endswith(".whl"):
        raise ValueError("Unsafe wheel filename")
    print(f"Downloading {name} {version} from PyPI ({item['size']/2**20:.1f} MiB)…", flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        dest = Path(temp) / filename
        with urlopen(item["url"], timeout=60) as r, dest.open("xb") as f:
            if urlparse(r.url).netloc != "files.pythonhosted.org" or not r.url.startswith("https://"):
                raise ValueError("Untrusted package source")
            while chunk := r.read(256 * 1024):
                if f.tell() + len(chunk) > min(item["size"], 200_000_000):
                    raise ValueError("Unexpected package size")
                f.write(chunk)
        if sha(dest) != expected:
            raise ValueError(f"{name} download did not match the reviewed checksum.")
        return dest.replace(folder / filename)


def install(archive, target):
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            parts = PurePosixPath(info.filename).parts
            if (not parts or ".." in parts or "\\" in info.filename or ":" in info.filename or
                    stat.S_ISLNK(info.external_attr >> 16) or info.filename.startswith("/")):
                raise ValueError("Unsafe wheel entry")
            if info.is_dir():
                continue
            if parts[0].endswith(".data"):
                if parts[1] not in ("purelib", "platlib"):
                    continue
                parts = parts[2:]
            p = target.joinpath(*parts)
            if not p.resolve().is_relative_to(target.resolve()):
                raise ValueError("Package path escapes the environment")
            p.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as r, p.open("xb") as out:
                shutil.copyfileobj(r, out)


def files(folder):
    return {p.relative_to(folder).as_posix():sha(p) for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p != folder / ".verified"}


def healthy(folder):
    if folder:
        try:
            if folder.resolve() != folder or json.loads((folder / ".verified").read_text()) != files(folder):
                return False
        except (OSError, ValueError):
            return False
    return probe(folder)


def probe(folder):
    # Always import the real native modules in a clean child before switching.
    code = ("import sys,runpy; p=sys.argv.pop(1); sys.path[:0]=[p] if p else [];"
            "runpy.run_path(sys.argv.pop(1),run_name='__main__')")
    return subprocess.run([sys.executable, "-I", "-B", "-c", code, str(folder or ""),
                           str(ROOT/"tools/check_studio_env.py"), str(LOCK)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60).returncode == 0


def prepare(*, offline=False):
    # -I excludes user-site imports. Reuse an exact, usable installation without changing it.
    print("Checking the editor libraries. This may take a minute…", flush=True)
    if healthy(None):
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    prefix = "studio-" + sha(LOCK)[:24]
    for target in sorted(CACHE.glob(prefix+"-*"), reverse=True):
        if healthy(target):
            return target
    print("Preparing the editor. Studio will open automatically.", flush=True)
    print("The Python 3.12 editor libraries need about 102 MiB of downloads. "
          "Other versions may differ. Reusing verified files.", flush=True)
    # Windows may still hold handles to a just-probed DLL or its parent.
    # A unique directory becomes eligible only once its receipt is complete.
    stage = Path(tempfile.mkdtemp(dir=CACHE, prefix=prefix+"-"))
    try:
        for item in pins():
            try:
                archive = wheel(*item, offline=offline)
            except OSError as exc:
                raise ValueError("Download interrupted. Check your connection and free space, "
                                 "then retry or use the verified offline cache.") from exc
            print(f"Preparing {item[0]}…", flush=True)
            install(archive, stage)
        print("Checking the editor libraries. This may take a minute…", flush=True)
        inventory = files(stage)
        if not probe(stage):
            raise ValueError("The editor could not load its libraries. Check the x64 Visual C++ runtime and retry.")
        if inventory != files(stage):
            raise ValueError("Editor files changed during setup. Close other setup windows and retry.")
        with (stage/".verified").open("x", encoding="ascii") as receipt:
            json.dump(inventory, receipt)
        return stage
    except BaseException:
        if stage.parent == CACHE and stage.resolve() == stage:
            shutil.rmtree(stage, ignore_errors=True)
        raise


def prepare_vehicle_compiler():
    # The private Python runtime uses isolated mode. The verified program is
    # staged outside the source tree, before opening the editor or its children.
    sys.path.insert(0, str(ROOT))
    try:
        from tools.setup_sources import prepare_included
        print("Checking the vehicle compiler…", flush=True)
        prepare_included()
    except (OSError, ValueError) as exc:
        print("Vehicle compiler unavailable.", exc, "You can keep editing. See System.", flush=True)
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    if len(sys.argv) == 1 and os.name == "nt":
        sys.path.insert(0, str(ROOT))
        try:
            from vehicle_runtime.app_update import redirect
            if redirect():
                raise SystemExit(0)
        except ImportError:
            pass  # A partial installation must still reach local recovery.
        finally:
            sys.path.pop(0)
    try:
        site = prepare(offline=sys.argv[1:] == ["--verify-offline"])
        # Only the editor dependencies are needed to display the first-launch agreement.
        # Preparing the encoder runs its binary probe, even on a cache hit.
        if sys.argv[1:] == ["--repair"]:
            if os.name == "nt":
                if site:
                    sys.path.insert(0, str(site))
                sys.path[:0] = [str(ROOT / "studio"), str(ROOT)]
                from runtime_terms import require_accepted
                require_accepted()
            prepare_vehicle_compiler()
            print("Studio dependencies verified. Reopen Studio to use them.")
        else:
            command = [sys.executable, "-I", "-B", "-X", "utf8", str(ROOT/"studio/main.py")]
            if site:
                command.extend(["--studio-site", str(site)])
            if sys.argv[1:] == ["--verify-offline"]:
                raise SystemExit(subprocess.call([*command, "--verify-offline"]))
            child = subprocess.Popen(command, cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                if child.wait(timeout=2):
                    raise RuntimeError("The editor could not open. Check the setup details and try again.")
            except subprocess.TimeoutExpired:
                pass
    except Exception as exc:
        print("Studio setup could not finish.", exc)
        raise SystemExit(1)
