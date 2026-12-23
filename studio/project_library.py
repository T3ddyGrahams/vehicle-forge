"""Persist the source library separately from native resources and installations."""
from pathlib import Path
import hashlib
import shutil
import tempfile
import stat

from vehicle_runtime import platform_support


def thumbnail_name(file):
    """Keep existing Windows thumbnail keys, preserving case on POSIX."""
    path = str(file.absolute())
    if platform_support.IS_WINDOWS:
        path = path.casefold()
    return hashlib.sha256(path.encode()).hexdigest() + ".png"


def location(home):
    from project import load
    import workspace_paths
    root = workspace_paths.root(home)
    if root != home:
        return root/"Projects"
    settings = home/"project-library.json"
    return Path(load(settings)["directory"]) if settings.exists() else home/"Projects"


def validate(path, home):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Select an absolute local library directory.")
    path = path.resolve(strict=True)
    if not path.is_dir() or str(path).startswith("\\\\"):
        raise ValueError("Choose an accessible local directory.")
    for name in ("Installed","Runners","References","Builds","Recovery","GameData","Compression","LocalRunnerApprovals","Thumbnails"):
        reserved = (home/name).resolve()
        if path.is_relative_to(reserved) or reserved.is_relative_to(path) and path == home:
            raise ValueError("Choose a separate project directory outside native resources.")
    from vehicle_runtime import package_storage
    packages = package_storage.location(home)
    if path.is_relative_to(packages) or packages.is_relative_to(path):
        raise ValueError("Keep projects and compiled packages in separate directories.")
    with tempfile.NamedTemporaryFile(dir=path):
        pass
    if shutil.disk_usage(path).free <= 0:
        raise ValueError("The project drive has no free space.")
    return path


def require(home):
    try:
        path=location(home)
        if path==home/"Projects" and not path.exists():
            from vehicle_runtime.library import ordinary_path
            ordinary_path(path,missing=True)
            path.mkdir()
        return validate(path,home)
    except (OSError,ValueError,KeyError) as exc:
        raise ValueError(f"Project library unavailable: {exc}. Reconnect the drive or change Settings > Workspace.") from exc


def fingerprint(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def migrate(old, new, home):
    """Copy the entire library, verify bytes, then update copied project paths.
    Originals and already existing destination files are never modified.
    """
    from project import load, save
    original_old, original_new = old.absolute(), new.absolute()
    old, new = old.resolve(strict=True), validate(new,home)
    if old == Path(old.anchor) or home.resolve().is_relative_to(old):
        raise ValueError("Choose a dedicated source library for automatic migration.")
    if old == new or old.is_relative_to(new) or new.is_relative_to(old):
        raise ValueError("Migration requires separate, non-overlapping directories.")
    entries = list(old.iterdir())
    if any((new/p.name).exists() for p in entries):
        raise ValueError("Destination contains conflicting names. Select an empty directory.")
    files = []
    for path in old.rglob("*"):
        if path.is_symlink() or getattr(path.lstat(),"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked library entries require manual copying.")
        if path.is_file():
            files.append(path)
    if sum(p.stat().st_size for p in files) > shutil.disk_usage(new).free:
        raise ValueError("Insufficient free space to copy the library.")
    with tempfile.TemporaryDirectory(dir=new,prefix=".migration-") as work:
        staging = Path(work)
        for path in entries:
            target = staging/path.name
            if path.is_dir():
                shutil.copytree(path,target)
            else:
                shutil.copy2(path,target)
        for path in files:
            if fingerprint(path)!=fingerprint(staging/path.relative_to(old)):
                raise IOError("Library copy verification failed: "+path.name)
        for path in files:
            if path.suffix.lower()!=".vehicle" and path.name!="vehicle.json":
                continue
            relative = path.relative_to(old)
            project = load(staging/relative)
            source = Path(project["source"])
            if source.is_absolute():
                source = source.resolve()
                if source.is_relative_to(old):
                    project["source"] = str(new/source.relative_to(old))
                    save(staging/relative,project)
            def thumbnail(file):
                return home/"Thumbnails"/thumbnail_name(file)
            # Windows may expose the same directory through an 8.3 alias.
            # Preserve cached thumbnails keyed by either spelling.
            candidates = (thumbnail(path), thumbnail(original_old/relative))
            before = next((candidate for candidate in candidates if candidate.is_file()),None)
            if before is not None:
                for after in {thumbnail(new/relative), thumbnail(original_new/relative)}:
                    if not after.exists():
                        with after.open("xb") as out, before.open("rb") as inp:
                            shutil.copyfileobj(inp,out)
        for path in staging.iterdir():
            path.rename(new/path.name)


def configure(home, path):
    from project import save
    path = validate(path,home)
    save(home/"project-library.json",{"directory":str(path)})
    return path
