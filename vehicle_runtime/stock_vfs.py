"""Experimental transport for an already verified Vehicle Forge startup snapshot.

The ordinary VISE stream loader is independent from host phase notifications.
Stream indices alone do not prove model registration, lookup, or handling.
This module grants no runner capability and never edits a runner installation.
"""
import hashlib
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

from . import layered_startup
from .core import digest, load, model_hash
from metadata_control import hash32
from .library import ordinary_path
from .package_storage import copy_verified, scan

CHANGESET = "changesets/ccs_core_vehicle_nonrpf.meta"
HANDLING = "sdk_addons/vehiclehandling.zmt"
VFS_OPTIONS = (
    "[vfs]\nenabled=true\nenable_stream_overrides=true\n"
    "log_redirects=true\nlog_first_hits=true\nallow_rpf_overrides=false\n"
)
_MAX_PATH_BYTES = 250  # VISE stream_index, vfs_index and xml_patch_store (UTF-8)
_TYPES = {".zft": 3, ".zmt": 11}


def stream_keys(models, handling):
    """Match the compiler's complete base, high, mid, info and optional handling set."""
    keys = {}
    seen = set()
    for model in models:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", model):
            raise ValueError("Invalid vehicle identifier")
        files = [model + suffix + ".zft" for suffix in ("", "_hi", "_mid")]
        files.append(model + "_vehicleinfostr.zmt")
        if model in handling:
            files.append(model + "_handlinginfo.zmt")
        for filename in files:
            stem, ext = filename.rsplit(".", 1)
            key = model_hash(stem) if ext == "zft" else "%08x" % hash32(stem)
            if filename in keys or not int(key, 16) or key in seen:
                raise ValueError("Duplicate or invalid stream key: " + filename)
            keys[filename] = key
            seen.add(key)
    if set(handling) - set(models):
        raise ValueError("Unknown private handling owner")
    return keys


def _validate_paths(layer, plan, layered, *, native=False):
    """Reject paths VISE would silently skip before replacing any existing layer."""
    paths = [layer / name for name in plan]
    if layered and plan:
        paths.append(layer / ".vise_cache" / _cache_leaf(b""))
        if native:
            from .catalogue import NAME, STREAM_NAME
            # Both adapter layouts must fit the native path budget.
            paths.extend((layer / NAME, layer / STREAM_NAME))
    if any(len(str(path.absolute()).encode("utf-8")) > _MAX_PATH_BYTES for path in paths):
        location = "runner" if native else "workspace"
        raise ValueError(f"VISE cannot load these files here. Choose a shorter {location} path.")


def _mounts(keys, private, layered):
    """Expose the same assets on both paths. Only the startup declaration changes."""
    plan = {"stream/addon/" + name: "sdk_addons/" + name for name in keys}
    if keys:
        if layered:
            plan[layered_startup.PATCH] = layered_startup.PATCH
        else:
            plan["common/" + CHANGESET] = CHANGESET
        for name in keys:
            plan["common/sdk_addons/" + name] = "sdk_addons/" + name
        if private:
            plan["common/" + HANDLING] = HANDLING
            plan["common/" + HANDLING.removesuffix(".zmt")] = HANDLING
    return plan


def _check_patch(path, models, handling, fingerprint):
    ordinary_path(path)
    expected = layered_startup.instructions(models, handling)
    if (not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size != len(expected)
            or hashlib.sha256(expected).hexdigest() != fingerprint or path.read_bytes() != expected):
        raise ValueError("Unexpected VISE startup instructions")
    return expected


def _plan(provider, index, *, direct=False):
    keys = stream_keys(index["models"], index["handling"])
    lines = (provider / "resources.tsv").read_text(encoding="ascii").splitlines()
    if sorted(lines) != sorted(name + "\t" + key for name, key in keys.items()):
        raise ValueError("Startup resource index differs from installed models")
    layered = index.get("layeredVfs") is True
    declaration = layered_startup.PATCH if layered else CHANGESET
    plan = _mounts(keys, index["handling"], layered)
    from engine_audio import NAME, installed
    sound = index.get("nativeAudio", {})
    if not isinstance(sound,dict):
        raise ValueError("Invalid audio selections")
    if sound:
        if (not layered or not set(sound) <= set(index["models"])
                or installed(provider/NAME,index["models"])!=sound):
            raise ValueError("Invalid native engine profiles")
        plan[NAME] = NAME
    if direct:
        from .catalogue import STREAM_NAME
        if not layered:
            raise ValueError("A direct catalogue requires a layered mod session")
        plan[STREAM_NAME] = STREAM_NAME
    expected = set(plan.values()) | {declaration, "resources.tsv", "vehicles.lang"}
    if not direct:
        expected.add("startup.deflate")
    from .session_audio import recipes
    expected.update(recipes(index))
    if expected != set(index["stagedFiles"]):
        raise ValueError("Unexpected startup resource set")
    if layered:
        _check_patch(provider / declaration, index["models"], index["handling"], index["stagedFiles"][declaration])
    else:
        items = ET.parse(provider / CHANGESET).findall("./fileList/Item")
        streams = [x.findtext("filename") for x in items if x.findtext("fileType") == "STREAMING_FILE"]
        if sorted(streams) != sorted("common:/" + name for name in expected if name.endswith(".zft")):
            raise ValueError("Startup fragment declarations differ from the resource index")
        if index["handling"]:
            paths = [x.findtext("filename") for x in items if x.findtext("fileType") == "HANDLING_FILE"]
            if paths != ["common:/" + HANDLING.removesuffix(".zmt")]:
                raise ValueError("Missing private handling declaration")
    if index["handling"] and index["stagedFiles"][HANDLING] != index["handlingDigest"]:
        raise ValueError("Different handling catalog")
    return plan


def _scratch_destination(provider, destination):
    """Only Vehicle Forge's own unpublished, single-use generation qualifies."""
    owner = Path("VehicleForge/runtime/mods")
    transaction = provider.parent
    if (provider.name != ".compiled" or transaction.name != "next" or
            not re.fullmatch(r"\.vf-install-[a-f0-9]{32}", transaction.parent.name) or
            destination != transaction / owner):
        raise ValueError("Expected disposable resources in the current mod transaction")
    ordinary_path(provider)
    return transaction.parent.parent / owner


def finish_scratch(provider, destination, index, fingerprint):
    """Retire only recorded remainders after the self-contained copy succeeds."""
    from .session_audio import recipes
    _scratch_destination(provider, destination)
    ordinary_path(destination)
    from .catalogue import STREAM_NAME
    expected = {key: index["stagedFiles"][key] for key in
                ("resources.tsv", "vehicles.lang", *recipes(index))}
    if STREAM_NAME not in index["stagedFiles"]:
        expected["startup.deflate"] = index["stagedFiles"]["startup.deflate"]
    expected["index.json"] = fingerprint
    folders = {parent for key in expected.keys() | index["stagedFiles"].keys()
               for parent in Path(key).parents}
    entries = list(scan(provider, Path(".")))
    for path, rel, info in entries:
        if info is None:
            if rel not in folders:
                raise ValueError("Unknown compiler scratch directory. Keep it for recovery.")
            continue
        if path.stat().st_nlink != 1 or expected.pop(rel.as_posix(), None) != digest(path):
            raise ValueError("Compiler scratch files changed. Keep them for recovery.")
    if expected:
        raise ValueError("Incomplete compiler scratch data. Keep it for recovery.")
    for path, _, info in reversed(entries):
        ordinary_path(path)
        if info is None:
            path.rmdir()
        else:
            now = path.stat()
            if now.st_nlink != 1 or (now.st_size, now.st_mtime_ns) != info:
                raise ValueError("Compiler scratch file changed during retirement.")
            path.unlink()


def can_link_aliases(folder):
    """Check the target directory itself. A volume may support links but deny their creation."""
    from .filesystem import HARD_LINKS, volume_info
    if not volume_info(folder)[1] & HARD_LINKS:
        return False
    with tempfile.TemporaryDirectory(dir=folder, prefix=".vf-links-") as tmp:
        first = Path(tmp) / "first"
        first.touch()
        try:
            (Path(tmp) / "second").hardlink_to(first)
        except OSError:
            return False
    return True


def stage_layer(provider: Path, destination: Path, *, body, revisions, private_aliases=False,
                consume_scratch=False, reserve=0, direct=False):
    """Stage only under a new private destination, after startup verification.

    The caller holds the package lock and supplies the expected body and revisions
    from the existing verified compiler/installer. Never adopt or merge mods.
    """
    ordinary_path(destination, missing=True)
    if destination.exists() or destination.resolve().is_relative_to(provider.resolve()):
        raise ValueError("Choose a fresh isolated VFS directory")
    actual = {}
    shared = False
    for path, relative, info in scan(provider, Path(".")):
        if info is not None:
            shared |= path.stat().st_nlink != 1
            actual[relative.as_posix()] = digest(path)
    index = load(provider / "index.json")
    if index.get("layeredVfs") is True and shared:
        raise ValueError("Shared startup resource")
    if (index["body"] != body or index["models"] != sorted(revisions)
            or index["revisions"] != revisions or actual.pop("index.json") != digest(provider / "index.json")
            or actual != index["stagedFiles"]):
        raise ValueError("Stale or changed startup snapshot")
    if direct and not (consume_scratch and private_aliases):
        raise ValueError("A direct catalogue requires a private mod transaction")
    plan = _plan(provider, index, direct=direct)
    # A self-contained generation can share identical stream/common names.
    # This never links into the source, another generation, or a cache.
    # Managed players continue to use independent copies.
    if private_aliases and not index.get("layeredVfs"):
        raise ValueError("Shared aliases require the self-contained mod layout")
    if consume_scratch:
        # The native loader only sees the published paths. Never charge the
        # transaction's UUID or the local scratch prefix to its byte budget.
        if not private_aliases:
            raise ValueError("Expected disposable resources in the current mod transaction")
        live = _scratch_destination(provider, destination)
        _validate_paths(live, plan, True, native=True)
    else:
        _validate_paths(destination, plan, index.get("layeredVfs") is True, native=private_aliases)
    from .package_storage import require_space
    sizes = {src: (provider / src).stat().st_size for src in set(plan.values())}
    unique = sum(sizes.values())
    aliases = sum(sizes[src] for src in plan.values()) - unique
    links = private_aliases and aliases and can_link_aliases(destination.parent)
    remaining = reserve + 1024**2 + (0 if consume_scratch else unique)
    if not links:
        remaining += aliases
    require_space(destination.parent, remaining, "private VFS preparation")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".vfs-") as tmp:
        layer = Path(tmp) / "mods"
        layer.mkdir()
        written = {}
        for relative, source in sorted(plan.items()):
            target = layer / relative
            target.parent.mkdir(exist_ok=True, parents=True)
            existing = written.get(source)
            if private_aliases and existing is not None:
                if links:
                    try:
                        target.hardlink_to(existing)
                    except OSError:
                        # If permissions change, reserve every remaining alias
                        # plus the catalogue before falling back to copies.
                        links = False
                        remaining += aliases
                if not links:
                    require_space(layer, remaining, "additional VFS paths")
                    copy_verified(existing, target)
                    remaining -= sizes[source]
                aliases -= sizes[source]
            else:
                if consume_scratch:
                    (provider / source).rename(target)
                else:
                    copy_verified(provider / source, target)
                    remaining -= sizes[source]
                written[source] = target
            if digest(target) != actual[source]:
                raise ValueError("Changed during VFS preparation: " + source)
        layer.rename(destination)
    return {name: actual[src] for name, src in plan.items()}


_EVENT = re.compile(
    r"\[stream:(bound|registered_addon)\] (.+) "
    r"\((?:registered add-on: )?rawIdx=(\d+) typeId=(\d+) (rsc|strIdx)=(\d+)\)$"
)


def observed_slots(lines, folder: Path, expected):
    """Require one matched bind and registration per file in one fresh log."""
    bound, slots = {}, {}
    raw_ids, stream_ids = set(), set()
    for line in lines:
        if "[stream:bound]" not in line and "[stream:registered_addon]" not in line:
            continue
        event = _EVENT.search(line.rstrip())
        if not event:
            raise ValueError("Unrecognized VISE registration record")
        action, file, raw, kind, field, value = event.groups()
        path = Path(file)
        name = path.name
        if path.parent != folder or name not in expected or _TYPES.get(path.suffix) != int(kind):
            raise ValueError("Unexpected stream or resource type: " + name)
        raw, value = int(raw), int(value)
        if action == "bound":
            if field != "rsc" or value != 1 or name in bound or raw in raw_ids:
                raise ValueError("Ambiguous VISE binding: " + name)
            raw_ids.add(raw)
            bound[name] = raw
        else:
            if (field != "strIdx" or value in {0, 0xFFFFFFFF} or bound.get(name) != raw
                    or name in slots or value in stream_ids):
                raise ValueError("Ambiguous VISE slot: " + name)
            stream_ids.add(value)
            slots[name] = value
    if set(slots) != set(expected):
        raise ValueError("Incomplete VISE stream registrations")
    return slots


def _cache_leaf(raw_patch):
    # VISE 0.9.10 xml_patch_store.hpp, cache_hash and cache_file_name.
    # This is a filename, never proof that the cached XML is valid.
    value = 14695981039346656037
    for byte in layered_startup.TARGET.encode("ascii") + raw_patch + b"\n":
        value = ((value ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"{value:016x}.meta"


def _inventory(layer, *, layered=False):
    from engine_audio import NAME, installed
    files, directories, cache = {}, set(), set()
    for path, relative, info in scan(layer, Path(".")):
        name = relative.as_posix()
        if info is None:
            directories.add(name)
        elif path.stat().st_nlink != 1:
            raise ValueError("Shared file in private VFS layer")
        elif layered and relative.parent == Path(".vise_cache"):
            cache.add(path.name)
        else:
            if path.suffix not in (".meta", ".zft", ".zmt", "") and not (layered and name in (layered_startup.PATCH, NAME)):
                raise ValueError("Unexpected file in private VFS layer")
            files[name] = digest(path)
    if layered:
        # Derive ownership from the *previous* layer, even during uninstall.
        # A receipt alone must never authorize deleting arbitrary paths.
        def owners(suffix):
            return sorted(Path(name).name.removesuffix(suffix) for name in files
                          if name.startswith("stream/addon/") and name.endswith(suffix))

        models, handling = owners("_vehicleinfostr.zmt"), owners("_handlinginfo.zmt")
        plan = _mounts(stream_keys(models, handling), handling, True)
        if NAME in files:
            installed(layer/NAME,models)
            plan[NAME] = NAME
        if set(files) != set(plan):
            raise ValueError("Unexpected files in the private VFS layer")
        allowed = {"."} | {parent.as_posix() for name in plan for parent in Path(name).parents}
        if models:
            patch = layered_startup.PATCH
            raw = _check_patch(layer / patch, models, handling, files[patch])
            allowed.add(".vise_cache")
            leaf = _cache_leaf(raw)
            if cache - {leaf, leaf + ".tmp"}:
                raise ValueError("Unexpected file in the VISE cache")
        if directories - allowed:
            raise ValueError("Unexpected directory in private VFS layer")
    return files


def _check_receipt(receipt, files):
    ordinary_path(receipt)
    if not receipt.is_file() or receipt.stat().st_nlink != 1 or receipt.stat().st_size > 1024 * 1024:
        raise ValueError("Invalid VFS inventory")
    if load(receipt) != files:
        raise ValueError("The private mods folder changed. Preserve other mods separately.")


def _discard_cache(layer, index):
    # Detach atomically, then recheck before cleanup in case a file was added
    # after the inventory check. VISE creates its own directory on first use.
    from contextlib import ExitStack
    cache = layer / ".vise_cache"
    raw = layered_startup.instructions(index["models"], index["handling"])
    leaf = _cache_leaf(raw)
    with tempfile.TemporaryDirectory(dir=layer.parent, prefix=".exchange-") as tmp, ExitStack() as transaction:
        old = Path(tmp) / "old-cache"
        cache.rename(old)
        transaction.callback(old.rename, cache)
        for path, relative, info in scan(old, Path(".")):
            if info is None and relative == Path("."):
                continue
            if info is None or path.stat().st_nlink != 1 or relative.as_posix() not in {leaf, leaf + ".tmp"}:
                raise ValueError("The private VISE cache changed during preparation")
        transaction.pop_all()


def prepare_launch(folder, provider, index):
    """Reuse or exchange a complete owned layer while the caller holds the lock."""
    from contextlib import ExitStack
    from .core import save
    layer = folder / "mods"
    receipt = folder / "forge-layer.json"
    ordinary_path(layer, missing=True)
    ordinary_path(receipt, missing=True)
    if layer.exists() != receipt.exists():
        raise ValueError("Incomplete or unmanaged mods folder. Restore the private runner profile.")
    plan = _plan(provider, index)
    layered = index.get("layeredVfs") is True
    _validate_paths(layer, plan, layered)
    expected = {name: index["stagedFiles"][src] for name, src in plan.items()}
    replacing = receipt.exists()
    if replacing:
        current = _inventory(layer, layered=layered)
        _check_receipt(receipt, current)
        if current == expected:
            if layered and (layer / ".vise_cache").exists():
                _discard_cache(layer, index)
            return False
    with tempfile.TemporaryDirectory(dir=folder, prefix=".exchange-") as tmp:
        pending, previous = Path(tmp) / "new", Path(tmp) / "old"
        actual = stage_layer(provider, pending, body=index["body"], revisions=index["revisions"])
        if actual != expected:
            raise ValueError("Startup inputs changed during preparation")
        with ExitStack() as transaction:
            if replacing:
                layer.rename(previous)
                transaction.callback(previous.rename, layer)
                if layered:
                    # Staging large assets takes time. Revalidate the detached
                    # tree before retiring it, preserving late user changes.
                    _check_receipt(receipt, current)
                    if _inventory(previous, layered=True) != current:
                        raise ValueError("The private mods folder changed during preparation")
            elif layered:
                ordinary_path(receipt, missing=True)
                if receipt.exists():
                    raise ValueError("Unexpected VFS inventory")
            pending.rename(layer)
            transaction.callback(layer.rename, pending)
            save(receipt, expected)
            transaction.pop_all()
    return True
