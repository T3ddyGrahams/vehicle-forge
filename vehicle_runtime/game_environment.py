"""Prepare an independent startup archive; preserve legacy shared title bindings."""
from pathlib import Path
import os
import hashlib
import tempfile
import stat

import workspace_paths
from project import digest
from . import runners, library
from .package_storage import scan, check_folder, copy_verified
from .reference_host import idle
from .platform_support import require_windows_runner
from .startup import original


def source_title(home):
    archive = Path(runners.environment(home)["archive"])
    from reference_data import settings
    from project import load
    title = Path(load(settings(home))["title"]) if settings(home).is_file() else archive.parent/"game_scarlett_master.exe"
    if title.parent.resolve()!=archive.parent.resolve():
        raise ValueError("The prepared title and archive are in different folders. Rescan the original game files.")
    library.ordinary_path(title)
    if digest(title) != runners.TITLE:
        raise ValueError("Select the compatible game installation in Original game files & resources.")
    for name in ("packs.rpf","levels.rpf"):
        library.ordinary_path(title.parent/name)
        if not (title.parent/name).is_file():
            raise ValueError("Missing game resource: "+name)
    return title


def destination_for(home,key,source,*,overlay=False):
    root=workspace_paths.root(home)
    if overlay:
        destination=root/"GameEnvironments"/(key+"-overlay")
    elif root.stat().st_dev==source.stat().st_dev:
        destination=root/"GameEnvironments"/(key+"-shared")
    else:
        # Windows hardlinks require one volume. Keep the private view next to GameData.
        token=hashlib.sha256(str(home).casefold().encode()).hexdigest()[:16]
        destination=source.parent/"VehicleForge-GameEnvironments"/(token+"-"+key)
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Choose a workspace outside the game installation.")
    return destination


def plan(home,key,*,replace=False):
    title=source_title(home)
    runners.directory(key)
    info=runners.inspect(key,display=True)
    overlay=info.get("startup_archive_overlay",False)
    destination=destination_for(home,key,title.parent,overlay=overlay)
    if key==runners.REFERENCE or info["abi"]!=1 or info["pairing_status"]!="verified":
        raise ValueError("Prepare a verified ABI-1 runner and Vise Forge components first.")
    if info["dependency_status"] not in ("available","no-profile"):
        raise ValueError("Restore the runner runtime dependencies first.")
    if (runners.directory(key)/"multi-host.json").exists() and not replace:
        runners.require(key)
        return title,destination,0
    if not overlay:
        from .filesystem import require_shared_game_volume
        require_shared_game_volume(title.parent)
    original({"archive":str(title.parent/"packs.rpf")})
    list(scan(title.parent,Path("."))) # Reject linked directories at the source.
    return title,destination,0 if destination.exists() else (title.parent/"packs.rpf").stat().st_size


def ensure_idle(key):
    for process in ("vodka.exe","larp.exe","game_scarlett_master.exe",runners.executable(key).name):
        idle({"process":process})


def validate_view(source,view):
    """Check all shared files and private archive on every launch."""
    source=Path(source)
    view=Path(view)
    expected=list(scan(source,Path(".")))
    for src,rel,info in expected:
        dst=view/rel
        library.ordinary_path(dst)
        if info is None:
            if not dst.is_dir():
                raise ValueError("Missing game view directory: "+str(rel))
        elif rel==Path("packs.rpf"):
            runners.isolated_archive(dst,src)
        elif not dst.is_file() or not dst.samefile(src):
            raise ValueError("Original game files changed. Restore the modded game environment: "+str(rel))
    known={rel for _,rel,_ in expected}
    for path,rel,info in scan(view,Path(".")):
        if rel not in known and info is not None and path.stat().st_nlink!=1:
            raise ValueError("Unexpected shared file in game view: "+str(rel))
    return [src for src,rel,info in expected if info is not None]


def validate_overlay(source,view):
    """Guard all original inputs and validate the single private startup archive."""
    source,view=Path(source),Path(view)
    library.ordinary_path(view)
    if source.is_relative_to(view) or view.is_relative_to(source):
        raise ValueError("The private startup directory must be outside original GameData")
    runners.isolated_archive(view/"packs.rpf",source/"packs.rpf")
    if any(path.name!="packs.rpf" for path in view.iterdir()):
        raise ValueError("Unexpected files in the private startup directory")
    return [path for path,_,info in scan(source,Path(".")) if info is not None]


def prepare(home,key,progress=lambda message: None, *, replace=False):
    require_windows_runner()
    with library.locked():
        title,destination,required=plan(home,key,replace=replace)
        overlay=runners.inspect(key,display=True).get("startup_archive_overlay",False)
        validate=validate_overlay if overlay else validate_view
        ensure_idle(key)
        config=runners.directory(key)/"multi-host.json"
        if config.exists() and not replace:
            return
        if config.exists() and replace:
            from project import load
            if load(config).get("sharedGameSource") and not (overlay and not load(config).get("archiveOverlay")):
                raise ValueError("This runner already uses the compact modded game environment.")
        library.ordinary_path(destination.parent,missing=True)
        destination.parent.mkdir(exist_ok=True)
        check_folder(destination.parent,write=True,required=required)
        if not destination.exists():
            stage=Path(tempfile.mkdtemp(prefix=".prepare-",dir=destination.parent))
            created=[]
            try:
                inventory=([(title.parent/"packs.rpf",Path("packs.rpf"),True)] if overlay
                           else list(scan(title.parent,Path("."))))
                for src,rel,info in inventory:
                    dst=stage/rel
                    if info is None:
                        if dst!=stage:
                            dst.mkdir()
                            created.append(dst)
                    elif rel==Path("packs.rpf"):
                        progress("Copying and verifying the private startup archive")
                        copy_verified(src,dst)
                        created.append(dst)
                    else:
                        progress("Referencing "+str(rel))
                        os.link(src,dst)
                        created.append(dst)
                validate(title.parent,stage)
                ensure_idle(key)
                stage.rename(destination)
            except BaseException:
                # Do not chmod shared files or recurse through user paths on cleanup.
                for path in reversed(created):
                    try:
                        path.rmdir() if path.is_dir() else path.unlink()
                    except OSError:
                        pass
                try:
                    stage.rmdir()
                except OSError:
                    pass
                raise
        validate(title.parent,destination)
        archive=destination/"packs.rpf"
        original({"archive":str(archive)})
        archive.chmod(archive.stat().st_mode | stat.S_IWRITE)
        with archive.open("r+b"):
            pass
        ensure_idle(key)
        progress("Verifying and binding the private startup archive" if overlay else "Verifying and binding the shared game view")
        previous=None
        session=None
        if config.exists():
            if overlay:
                try:
                    from project import load
                    runners.require(key)
                    session=Path(load(config)["root"])
                except (OSError,ValueError,KeyError):
                    pass  # The old binding cannot prove a reusable session.
            import uuid
            previous=config.with_name("multi-host.before-shared-"+uuid.uuid4().hex+".json")
            config.rename(previous)
        try:
            if overlay:
                runners.configure(key,title,shared_game_source=title.parent,overlay_archive=archive,session=session)
            else:
                runners.configure(key,destination/title.name,shared_game_source=title.parent)
        except BaseException:
            if previous is not None:
                previous.replace(config)
            raise
