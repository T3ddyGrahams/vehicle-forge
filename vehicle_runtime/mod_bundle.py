"""Assemble the direct runner layout in an empty transaction directory.

A launcher's mod loader sees one entry point. The legacy proxy is never placed
on its search path. Both entry paths use the same verified release and VFS plan.
"""
from pathlib import Path
import hashlib
import json
import os
import tempfile

from . import catalogue, player, stock_player, stock_vfs
from .core import load
from .package_storage import copy_verified, ordinary_path, require_space, scan


OWNER = "VehicleForge"
RECEIPT = "installation.json"
PROXY = "xinput1_4.dll"


def components():
    if not player.MOD_PIN:
        raise ValueError("This Studio distribution provides only the managed player.")
    return {player.MOD_ENTRY: player.MOD_PIN, **{
        f"{OWNER}/runtime/{name}": pin
        for name, pin in player.FORGE_0910.items() if name != PROXY}}


def _copy(source, dest, checksum):
    ordinary_path(source)
    if source.stat().st_nlink != 1:
        raise ValueError("Native mod setup requires private files")
    dest.parent.mkdir(parents=True, exist_ok=True)
    copy_verified(source, dest)
    if player.digest(dest) != checksum:
        raise ValueError("Input changed during setup: " + dest.name)


def _runtime(temp, root, progress, cancelled, reuse):
    pins = components()
    notices = (*player.FORGE_NOTICES, *player.MOD_NOTICES)
    if reuse is None:
        source = player.fetch(progress, cancelled, layered=True)
        player.extract(source, temp, layered=True, mod=True)
        for key, pin in pins.items():
            src = temp / key.removeprefix(OWNER + "/runtime/")
            _copy(src, root / key, pin)
        for key in notices:
            _copy(temp / key, root / OWNER / key, player.digest(temp / key))
    else:
        folder, previous = reuse
        for key, pin in pins.items():
            _copy(folder / key, root / key, pin)
        for key in notices:
            rel = OWNER + "/" + key
            _copy(folder / rel, root / rel, previous["files"][rel])
    (root / OWNER / "runtime/vise-vfs.ini").write_bytes(stock_player._vfs_options(True).encode("ascii"))


def check_layout(root, rows):
    """Reject an unusable release path before copying large package files."""
    if rows:
        models = [row["modelId"] for row in rows]
        private = {row["modelId"] for row in rows if row.get("privateHandlingInfo")}
        plan = stock_vfs._mounts(stock_vfs.stream_keys(models, private), private, True)
        stock_vfs._validate_paths(root / OWNER / "runtime/mods", plan, True, native=True)


def _size(path):
    ordinary_path(path)
    return path.stat().st_size


def space_budget(rows, store, *, links):
    """Incremental free-space check. Existing generations already reduce free space."""
    runtime = player.MOD_FOOTPRINT
    catalogue_bytes = catalogue.size(player.STREAM_CATALOGUE) if rows else 0
    streams = 0
    if store is not None:
        for row in rows:
            for name in row.get("files", ()):
                if Path(name).name != name or Path(name).suffix not in (".zft", ".zmt"):
                    raise ValueError("Invalid vehicle stream path")
                streams += _size(store / row["modelId"] / name)
    # While extracting, a second set of verified runtime files can coexist.
    # Preserve the installer floor for staging, receipts and small indexes.
    staging = max(32 * 1024**2, 2 * runtime)
    vehicles = catalogue_bytes + streams * (1 if links else 2)
    return dict(runtime=runtime, catalogue=catalogue_bytes, streams=streams,
                payload=runtime + vehicles, required=staging + vehicles)


def _check_space(root, rows, store):
    links = bool(rows and store is not None and stock_vfs.can_link_aliases(root))
    require_space(root, space_budget(rows, store, links=links)["required"], "mod startup")


def compilation_reserve(out, streams, handling, resources, recipes):
    """Additional peak bytes beyond the compiler's own scratch outputs."""
    # Each stream and the handling catalogue have two names. The first is
    # moved from scratch, while the second may need an independent copy.
    aliases = 0 if stock_vfs.can_link_aliases(out) else streams + len(handling or b"")
    # The compiler writes resources.tsv with native newlines. Both copies
    # coexist until publication, as do the optional engine recipe files.
    listing = sum(len(name) + 1 + len(key) + len(os.linesep) for name, key in resources)
    streamed = (out.parent / player.MOD_ENTRY).is_file() and _entry(out.parent)[2]
    return catalogue.size(streamed) + aliases + 2 * listing + len(recipes or b"")


def validate_paths(root, files):
    """Check the final runner path after every relocation and before reuse."""
    layer = Path(OWNER) / "runtime/mods"
    names = [Path(name).relative_to(layer) for name in files if Path(name).is_relative_to(layer)]
    stock_vfs._validate_paths(root / layer, names, True, native=True)


def _session(folder, host, archive, provider, rows, *, scratch=False, mounted=False, streamed=False):
    from .library import index_contents
    from .package_status import revision
    from .session_audio import recipes
    session = folder / "session"
    session.mkdir()
    resources = session / "resources.tsv"
    revisions = {row["modelId"]: revision(row) for row in rows}
    if len(revisions) != len(rows):
        raise ValueError("Duplicate model ID in session")
    _, menu = index_contents(sorted(rows, key=lambda row: row["modelId"]))
    (folder / "addons.tsv").write_bytes(menu.encode("utf-8"))
    engines = metadata = "-"
    if revisions:
        fingerprint = player.digest(provider / "index.json")
        index = load(provider / "index.json")
        if index.get("layeredVfs") is not True:
            raise ValueError("Rebuild the Vise Forge startup snapshot.")
        body = index["body"]
        engine_files = recipes(index)
        files = index["stagedFiles"]
        direct = catalogue.STREAM_NAME in files
        reserve = sum(_size(provider / name) for name in ("resources.tsv", *engine_files))
        if direct:
            if not (streamed and scratch):
                raise ValueError("A direct catalogue requires a verified stream adapter and private scratch")
            # Bind the temporary output to the same original game selected for publication.
            catalogue.verified_original(archive)
        else:
            reserve += catalogue.size(streamed)
        stock_vfs.stage_layer(provider, folder / "runtime/mods", body=body, revisions=revisions,
                              private_aliases=True, consume_scratch=scratch, reserve=reserve, direct=direct)
        _copy(provider / "resources.tsv", resources, files["resources.tsv"])
        for name in engine_files:
            engines = files[name]
            _copy(provider / name, session / name, engines)
        # A readable virtual file must live under the index's scan root.
        # Keep older adapters on their original, separately pinned layout.
        catalog_root = folder / "runtime/mods" if mounted or streamed else session
        if direct:
            metadata = catalogue.verify(catalog_root / catalogue.STREAM_NAME, body)
            if metadata != files[catalogue.STREAM_NAME]:
                raise ValueError("Startup changed during mod installation")
        else:
            packed = (provider / "startup.deflate").read_bytes()
            if hashlib.sha256(packed).hexdigest() != files["startup.deflate"]:
                raise ValueError("Startup changed during mod installation")
            if streamed:
                metadata = catalogue.create(archive, catalog_root, packed, body, streamed=True)
            else:
                metadata = catalogue.create(archive, catalog_root, packed, body)
        if scratch:
            stock_vfs.finish_scratch(provider, folder / "runtime/mods", index, fingerprint)
    else:
        body = None
        (folder / "runtime/mods").mkdir()
        resources.write_bytes(b"")
    fields = host, player.digest(resources), engines, metadata
    policy = {k: index[k] for k in ("platePolicy", "attachmentPolicy", "importedMounts", "nativeAudio",
                                     "packageStore")} if revisions else {}
    return revisions, body, policy, fields


def _session_fingerprint(files):
    """Match the native reader's ordered static paths, including both names of each alias."""
    if OWNER + "/addons.tsv" not in files:
        raise ValueError("Missing vehicle menu for this session.")
    digest = hashlib.sha256()
    for path, checksum in sorted(files.items()):
        if not path.startswith(OWNER + "/"):
            continue
        name = path[len(OWNER) + 1:]
        if name == "addons.tsv" or (name.startswith("runtime/mods/")
                                    and not name.startswith("runtime/mods/.vise_cache/")):
            digest.update(f"{name}\t{checksum}\n".encode("ascii"))
    return digest.hexdigest()


def _entry(root):
    """Read capabilities only from the verified x64 adapter."""
    from .runtime_capability import exported_function
    component = (root / player.MOD_ENTRY).read_bytes()
    if hashlib.sha256(component).hexdigest() != player.MOD_PIN:
        raise ValueError("The native mod entry changed during preparation.")
    v2 = exported_function(component, "VehicleForgeSession2")
    mounted = exported_function(component, "VehicleForgeMountedCatalogue1")
    streamed = exported_function(component, "VehicleForgeStreamCatalogue1")
    if player.STREAM_CATALOGUE and not streamed:
        raise ValueError("The installed adapter does not provide single-resource streaming.")
    if (mounted or streamed) and not v2:
        raise ValueError("This adapter cannot verify an in-root vehicle catalogue.")
    return v2, mounted, streamed


def _receipt(root, files, fields, v2, *, direct=False):
    if v2:
        lines = ("VFSESSION3-DIRECT" if direct else "VFSESSION2", *fields, _session_fingerprint(files))
    else:
        lines = ("VFSESSION1", *fields)
    name = OWNER + "/session/ready.txt"
    data = ("\n".join(lines) + "\n").encode("ascii")
    with (root / name).open("xb") as target:
        target.write(data)
    files[name] = hashlib.sha256(data).hexdigest()


def inventory(root, *, allow_missing_entry=False):
    """Only permit the two native aliases of a resource *within this generation*."""
    files, aliases = {}, {}
    for item in (root / player.MOD_ENTRY, root / OWNER):
        if allow_missing_entry and item == root / player.MOD_ENTRY and not item.exists():
            continue
        for path, rel, info in scan(item, Path(item.name)):
            if not info:
                continue
            stat = path.stat()
            if stat.st_nlink != 1:
                if stat.st_nlink != 2 or not stat.st_ino:
                    raise ValueError("Unexpected shared file in Vehicle Forge mod")
                pair = aliases.setdefault((stat.st_dev, stat.st_ino), [])
                pair.append(rel)
                if len(pair) == 2:
                    files[rel.as_posix()] = files[pair[0].as_posix()]
                    continue
            files[rel.as_posix()] = player.digest(path)
    for paths in aliases.values():
        first = paths[0].name
        layer = Path(OWNER) / "runtime/mods"
        expected = {layer / "common/sdk_addons" / first, layer / "stream/addon" / first}
        if first in ("vehiclehandling", "vehiclehandling.zmt"):
            expected = {layer / "common" / stock_vfs.HANDLING,
                        layer / "common" / stock_vfs.HANDLING.removesuffix(".zmt")}
        elif Path(first).suffix not in (".zft", ".zmt"):
            raise ValueError("Unexpected linked resource type")
        if set(paths) != expected or len({files[p.as_posix()] for p in paths}) != 1:
            raise ValueError("Hard link leaves its Vehicle Forge resource pair")
    return files


def prepare(root, pair, archive, provider, rows, progress, cancelled, *, reuse=None, store=None):
    """Build a complete private generation. The parent owns cleanup and promotion."""
    ordinary_path(root)
    if any(root.iterdir()):
        raise ValueError("Use an empty mod staging directory.")
    if pair["components"] != components():
        raise ValueError("The approved runtime set changed.")
    check_layout(Path(pair["mods"]), rows)
    if cancelled():
        raise InterruptedError("Cancelled before mod preparation.")
    _check_space(root, rows, store)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        _runtime(Path(tmp), root, progress, cancelled, reuse)
    if cancelled():
        raise InterruptedError("Cancelled before mod installation.")
    generated = callable(provider) and bool(rows)
    if generated:
        provider = provider(root / OWNER / "runtime")
    v2, mounted, streamed = _entry(root)
    revisions, body, policy, fields = _session(
        root / OWNER, pair["hostSha256"], archive, provider, rows,
        scratch=generated, mounted=mounted, streamed=streamed)
    files = inventory(root)
    validate_paths(Path(pair["mods"]), files)
    if any(files.get(k) != pin for k, pin in components().items()):
        raise ValueError("The staged runtime failed verification.")
    from .runner_adapters import direct_title
    direct = direct_title(pair.get("runner"))
    if direct:
        from .runtime_capability import exported_function
        if not (v2 and streamed and
                exported_function((root / player.MOD_ENTRY).read_bytes(), "VehicleForgeDirectTitle1")):
            raise ValueError("This Vise Forge version does not support verified direct titles.")
    _receipt(root, files, fields, v2, direct=direct)
    manifest = dict(schema=1, owner=OWNER, version=player.FORGE_VERSION,
                    pairing=pair, revisions=revisions, body=body, files=files, policy=policy,
                    sizes={name: (root / name).stat().st_size for name in files})
    marker = root / OWNER / RECEIPT
    with marker.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(manifest, out, sort_keys=True, indent=2)
        out.write("\n")
    return manifest
