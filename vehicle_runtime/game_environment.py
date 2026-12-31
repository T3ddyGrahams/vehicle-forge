"""Prepare an independent startup archive; preserve legacy shared title bindings."""
from pathlib import Path
import os
import hashlib
import tempfile
import stat
from contextlib import contextmanager

from .core import digest
import workspace_paths
from . import runners, library
from .package_storage import scan, check_folder
from . import archive_stage
from .archive_stage import copy_verified
from .reference_host import idle
from .platform_support import require_windows_runner
from .startup import original


def source_title(home, *, layered=False):
    inputs = runners.environment(home, layered=True) if layered else runners.environment(home)
    archive = Path(inputs["archive"])
    from reference_data import settings
    from .core import load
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


def _empty_session_directory(path):
    # Only an unbound, ordinary, completely empty directory can be reused.
    library.ordinary_path(path)
    return path.is_dir() and not any(path.iterdir())


def plan(home,key,*,replace=False):
    runners.directory(key)
    info=runners.inspect(key,display=True)
    if info.get("native_mod") or info.get("native_bound") or info.get("native_offer"):
        raise ValueError("Use the mods-folder connection or explicitly select a separate player profile.")
    title=source_title(home, layered=True) if info.get("layered_vfs") else source_title(home)
    if info.get("private_player"):
        from .managed_player import check_workspace
        check_workspace(Path(info["original_path"]), workspace_paths.root(home))
    overlay=info.get("startup_archive_overlay",False)
    destination=destination_for(home,key,title.parent,overlay=overlay)
    if key==runners.REFERENCE or not runners.supports_startup(info) or info["pairing_status"]!="verified":
        raise ValueError("Select a supported runner and complete VISE setup first.")
    if info["dependency_status"] not in ("available","no-profile"):
        raise ValueError("Select a complete installation from your runner provider.")
    if (runners.directory(key)/"multi-host.json").exists() and not replace:
        runners.require(key)
        return title,destination,0
    if not overlay:
        from .filesystem import require_shared_game_volume
        require_shared_game_volume(title.parent)
    original({"archive":str(title.parent/"packs.rpf")})
    entries = list(scan(title.parent, Path(".")))  # Reject linked source directories.
    if info.get("original_vfs"):
        check_link_inputs(entries)
        if destination.exists():
            if not (destination/"packs.rpf").exists():
                if not (runners.directory(key)/"multi-host.json").exists() and _empty_session_directory(destination):
                    return title,destination,archive_stage.remaining(title.parent/"packs.rpf", destination)
                raise ValueError("The managed game folder is incomplete. Check the existing profile and its files before retrying.")
            validate_session(title.parent, destination)
    if not destination.exists() and (overlay or info.get("original_vfs")):
        return title,destination,archive_stage.remaining(title.parent/"packs.rpf", destination)
    return title,destination,0 if destination.exists() else (title.parent/"packs.rpf").stat().st_size


def ensure_idle(key):
    for process in ("vodka.exe","larp.exe","darner.exe","game_scarlett_master.exe",runners.executable(key).name):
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


def check_link_inputs(entries):
    # Unlinking a Windows read-only file can require changing attributes
    # shared by all its names. Never clear a source attribute for cleanup.
    for src, rel, info in entries:
        if info and rel != Path("packs.rpf") and not src.stat().st_mode & stat.S_IWRITE:
            raise ValueError(f"{rel} is read-only. Choose a compatible game folder that supports temporary links.")


def validate_session(source, view):
    """Idle profiles need only a private archive. Also accept verified links from an older session."""
    source, view = Path(source), Path(view)
    library.ordinary_path(view)
    if view.is_relative_to(source) or source.is_relative_to(view):
        raise ValueError("The private startup directory must be outside original GameData")
    runners.isolated_archive(view/"packs.rpf", source/"packs.rpf")
    entries = list(scan(source, Path(".")))
    check_link_inputs(entries)
    inventory = {rel: (src, info) for src, rel, info in entries}
    for path, rel, info in scan(view, Path(".")):
        if rel == Path("packs.rpf"):
            continue
        if rel not in inventory:
            raise ValueError(f"Unexpected game view entry {rel}. Keep personal files outside the managed profile.")
        src, original_info = inventory[rel]
        if (info is None) != (original_info is None) or (info is not None and not path.samefile(src)):
            raise ValueError(f"Game view entry changed. Check the original game folder and profile for {rel}.")
    return [src for src, _, info in entries if info is not None]


@contextmanager
def session_links(source, view):
    """Only call with all source handles locked. Never recurse or change attributes on cleanup."""
    source, view = Path(source), Path(view)
    links = []
    directories = []
    validate_session(source, view)
    try:
        for src, rel, info in scan(source, Path(".")):
            if rel in (Path("."), Path("packs.rpf")):
                continue
            dst = view/rel
            library.ordinary_path(dst, missing=True)
            if info is None:
                dst.mkdir(exist_ok=True)
                directories.append(dst)
            else:
                if not dst.exists():
                    os.link(src, dst)
                elif not dst.samefile(src):
                    raise ValueError(f"Unexpected file in game view {rel}")
                links.append((dst, src))
        validate_view(source, view)
        yield
    finally:
        problems = []
        for dst, src in reversed(links):
            try:
                library.ordinary_path(dst)
                if dst.samefile(src) and not src.is_relative_to(view):
                    dst.unlink()
                else:
                    problems.append(dst)
            except (OSError, ValueError):
                problems.append(dst)
        for directory in reversed(directories):
            try:
                library.ordinary_path(directory)
                directory.rmdir()
            except (OSError, ValueError):
                problems.append(directory)
        if problems:
            raise ValueError(f"Close the game and check the managed view. Could not detach {problems[0]}.")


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
        profile = runners.inspect(key, display=True)
        overlay = profile.get("startup_archive_overlay", False)
        direct = profile.get("original_vfs", False)
        validate = validate_overlay if overlay else validate_session if direct else validate_view
        ensure_idle(key)
        config=runners.directory(key)/"multi-host.json"
        if config.exists() and not replace:
            return
        if config.exists() and replace:
            from .core import load
            if load(config).get("sharedGameSource") and not (overlay and not load(config).get("archiveOverlay")):
                raise ValueError("This runner already uses the compact modded game environment.")
        library.ordinary_path(destination.parent,missing=True)
        destination.parent.mkdir(exist_ok=True)
        check_folder(destination.parent,write=True,required=required)
        fill_empty = bool(direct and destination.exists() and not config.exists()
                          and not (destination/"packs.rpf").exists())
        if fill_empty or not destination.exists():
            compact = overlay or direct
            resumed = False
            if compact:
                stage = archive_stage.folder(destination)
                resumed = stage.exists()
                if resumed:
                    archive_stage.remaining(title.parent/"packs.rpf", destination)
                    progress("Checking interrupted private archive before resuming")
                else:
                    stage.mkdir()
            else:
                stage=Path(tempfile.mkdtemp(prefix=".prepare-",dir=destination.parent))
            created=[]
            try:
                inventory=([(title.parent/"packs.rpf",Path("packs.rpf"),True)] if overlay or direct
                           else list(scan(title.parent,Path("."))))
                for src,rel,info in inventory:
                    dst=stage/rel
                    if info is None:
                        if dst!=stage:
                            dst.mkdir()
                            created.append(dst)
                    elif rel==Path("packs.rpf"):
                        progress("Copying and verifying the private startup archive")
                        # The stage is newly created. Include even an interrupted partial copy in rollback.
                        created.append(dst)
                        copy_verified(src,dst)
                    else:
                        progress("Referencing "+str(rel))
                        os.link(src,dst)
                        created.append(dst)
                validate(title.parent,stage)
                ensure_idle(key)
                if fill_empty:
                    # Recheck after the copy. Windows rename refuses to replace a file
                    # that appears between this check and the move.
                    if config.exists() or not _empty_session_directory(destination):
                        raise ValueError("The managed game folder changed during preparation. Check its contents and retry.")
                    (stage/"packs.rpf").rename(destination/"packs.rpf")
                    stage.rmdir()
                else:
                    stage.rename(destination)
            except BaseException:
                if resumed:
                    # Never discard a recovered file if its provenance or bytes changed.
                    raise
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
            finally:
                if compact and not stage.exists():
                    archive_stage.marker(stage).unlink(missing_ok=True)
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
                    from .core import load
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
            elif direct:
                runners.configure(key, title, shared_game_source=title.parent, session_view=destination)
            else:
                runners.configure(key,destination/title.name,shared_game_source=title.parent)
        except BaseException:
            if previous is not None:
                previous.replace(config)
            raise
