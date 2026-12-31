"""Content-addressed, verified Studio builds. No cache entry grants runtime trust."""
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sys
import tempfile

from vehicle_runtime import package_storage

MIB = 1024**2


def _stamp(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _versions():
    yield sys.version
    for name in ("numpy", "Pillow", "mmh3", "zstandard"):
        try:
            yield version(name)
        except PackageNotFoundError:
            yield None


def inputs(p, paths):
    import project
    from reference_data import settings
    from tools.setup_sources import encoder_path

    source = Path(p["source"]).resolve(strict=True)
    assets = set(project.assets(source))
    reference = Path(paths["catalog"]).parent
    index = settings(project.HOME)
    files = {"archive": Path(paths["archive"]), "encoder": encoder_path()}
    files.update({"asset/" + file.relative_to(source.parent).as_posix(): file for file in assets})
    files.update({"reference/" + x.name: x for x in reference.iterdir() if x.is_file()})
    from donor_profiles import PINS
    donor=p.get("template","phoenix")
    if donor not in PINS:
        from donor_workspace import folder, files as donor_files
        bundle=folder(donor)
        files.update({"donor/"+name:bundle/name for name in donor_files(donor)})
    for name in ("compiler", "research", "studio", "vehicle_runtime", "tools"):
        files.update({path.relative_to(project.ROOT).as_posix(): path
                      for path in (project.ROOT/name).glob("*")
                      if path.suffix in (".py", ".json") and not path.name.startswith("test_") and path.is_file()})
    if p.get("config", {}).get("engine_sound_mode") == "synthesized":
        for name in ("settings.py", "design.py"):
            files["engine_sound/" + name] = project.ROOT / "engine_sound" / name
    stamps = {path: _stamp(path) for path in [*files.values(), index]}
    # Content and logical names survive a workspace move. Paths alone do not
    # attest to the inputs. In particular, verify even the large stock archive.
    hashes = {name: project.digest(path) for name, path in files.items()}
    reference_index = project.load(index)
    reference_index.pop("source", None)  # verified reference directory above
    payload = json.dumps([1, dict(p, source=source.name), list(_versions()), hashes, reference_index],
                         sort_keys=True, allow_nan=False)
    return (hashlib.sha256(payload.encode()).hexdigest(), stamps,
            sum(stamps[path][2] for path in assets))


def unchanged(stamps):
    if any(_stamp(path) != value for path, value in stamps.items()):
        raise ValueError("Build inputs changed during compilation. Retry with the updated files.")


def _receipt(folder, key):
    import project
    files = {}
    for path, rel, info in package_storage.scan(folder, Path(".")):
        if info and rel != Path("build-inputs.json"):
            files[rel.as_posix()] = project.digest(path)
    return {"schema": 1, "key": key, "outputs": files}


def reusable(folder, key, model, wheel_source):
    import project
    from native_preflight import check_package
    from vehicle_runtime import library

    try:
        record = folder/"build-inputs.json"
        package_storage.ordinary_path(record)
        if record.stat().st_size > 64*1024 or project.load(record) != _receipt(folder, key):
            return False
        package = folder/"native"
        meta = library.check_build(package)
        library.package_inventory(package, meta)
        if meta["modelId"] != model:
            return False
        check_package(package, model, wheel_source=wheel_source)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def compile_once(p, paths, build, *, scratch=None):
    import project

    root = package_storage.builds(project.HOME, write=True)
    key, stamps, size = inputs(p, paths)
    model = p["model"]
    wheel_source = p["config"].get("wheel_source")
    # Keep corrupt, unrecognized or legacy folders intact. Use a fresh slot for a repair.
    stem = model + "-" + key[:20]
    slot = 0
    while True:
        target = root/(stem if not slot else f"{stem}-{slot}")
        package_storage.ordinary_path(target, missing=True)
        if not target.exists():
            break
        if reusable(target, key, model, wheel_source):
            unchanged(stamps)
            print("Reusing verified native build. No source or compiler inputs changed.", flush=True)
            return target/"native"
        slot += 1

    # Geometry, decoded images, encoder scratch and the final LODs coexist briefly.
    package_storage.require_space(root, 128*MIB + 3*size, "vehicle compilation (estimated)")
    with tempfile.TemporaryDirectory(dir=scratch or root, prefix=".vf-build-") as work:
        result = Path(work)/"result"
        result.mkdir()
        build(p, paths, result, Path(work)/"resources")
        unchanged(stamps)
        project.save(result/"build-inputs.json", _receipt(result, key))
        try:
            result.rename(target)
        except OSError:
            # A concurrent worker may have finished the exact same input first.
            if not reusable(target, key, model, wheel_source):
                raise
    return target/"native"


def keep_latest_log(work, action):
    """Bound successful console logs. Leave failures and unfamiliar files in place."""
    import project
    from vehicle_runtime import library

    if action not in ("compile", "install", "requirements", "validate", "remove", "copy", "restore", "stage"):
        return work/"build.log"
    log = work/"build.log"
    previous = work.parent/(".vf-last-" + action + ".log")
    signature = previous.with_suffix(".sha256")
    with library.locked():
        package_storage.ordinary_path(work)
        for file in work.iterdir():
            package_storage.ordinary_path(file)
            if (file.name not in {"job.json", "build.log", "preflight.json", "commit"}
                    or not file.is_file() or file.stat().st_nlink != 1):
                return log
        if project.load(work/"job.json").get("action") != action:
            return log
        for path in (previous, signature):
            package_storage.ordinary_path(path, missing=True)
            if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
                return log
        if previous.exists() or signature.exists():
            if (not previous.is_file() or not signature.is_file() or signature.stat().st_size != 64
                    or signature.read_bytes() != project.digest(previous).encode()):
                return log
        with tempfile.TemporaryDirectory(dir=work.parent) as temp:
            receipt = Path(temp)/"sha256"
            receipt.write_bytes(project.digest(log).encode())
            log.replace(previous)
            receipt.replace(signature)
        for name in ("job.json", "preflight.json", "commit"):
            (work/name).unlink(missing_ok=True)
        work.rmdir()
    return previous
