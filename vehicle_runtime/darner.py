"""Darner's public launch contract. Discovery neither trusts nor starts a program."""
from contextlib import ExitStack
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile

from .package_storage import copy_verified, ordinary_path, scan
from .platform_support import local_app_data

GAME = "game_scarlett_master.exe"
TITLE_ID = "7952987A"


def _local(value, base):
    """Treat portable paths as relative to the selected launcher. Never probe shares."""
    value = str(value).strip().strip('"').strip()
    if not value or "\0" in value or "\ufffd" in value:
        return None
    windows = PureWindowsPath(value)
    if (windows.drive.startswith("\\\\") or windows.drive and not windows.root
            or any(":" in part for part in windows.parts if part != windows.anchor)):
        return None
    path = Path(value)
    if path.anchor and not path.is_absolute():
        return None
    return Path(os.path.abspath(base / path))


def _read(path):
    """Bound F1 metadata reads. A new installation may have no files at all."""
    try:
        ordinary_path(path)
    except FileNotFoundError:
        return b""
    if not path.is_file() or path.stat().st_size > 4 * 1024**2:
        raise ValueError(f"Check the Darner configuration file {path.name}.")
    return path.read_bytes()


def _values(path, *, settings=False):
    """Darner uses last-key-wins, with sections and inline comments only in settings.ini."""
    raw = _read(path)
    utf16 = settings and raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = raw.decode("utf-16" if utf16 else "utf-8-sig", "replace")
    entries = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key or key.startswith(("#", ";", "[")):
            continue
        if settings:
            value = value.partition(";")[0].partition("#")[0]
        entries[key] = value.strip()
    return entries


def paths(exe, env=None):
    """Discover the outer launcher's game, F1 settings and caches, without migrating them."""
    env = {k.upper(): v for k, v in (os.environ if env is None else env).items()}
    base = _local(Path(exe).absolute().parent, Path.cwd())
    if base is None:
        raise ValueError("Select a local Darner installation.")
    game = None
    for folder in (base, _local(env.get("DARNER_GAME_DIR", ""), base)):
        if folder is not None:
            candidate = folder / GAME
            try:
                ordinary_path(candidate)
            except FileNotFoundError:
                continue
            if candidate.is_file():
                game = candidate
                break

    local = _local(env.get("LOCALAPPDATA") or local_app_data(), base)
    if local is None:
        raise ValueError("Check Darner's local application data directory.")
    default = local / "darner"
    picks = _values(default / "folders.txt")

    def external(key):
        # A restarted Darner can inherit settings marked as its own F1 picks.
        if env.get(key + "_PICKED") != "1":
            return _local(env.get(key, ""), base)
        return None

    home = external("DARNER_HOME") or _local(picks.get("DARNER_HOME", ""), base) or default
    data = external("DARNER_DATA_DIR") or home / "data"
    cache = (external("DARNER_CACHE_DIR") or _local(picks.get("DARNER_CACHE_DIR", ""), base)
             or home / "cache-next")
    settings = data / TITLE_ID / "settings.ini"
    pipelines = _local(env.get("DARNER_PIPELINE_CACHE_DIR", ""), base)
    if not pipelines:
        value = _values(settings, settings=True).get("pipeline_cache_dir", "")
        if value.strip('"').strip().casefold() != "default":
            pipelines = _local(value, base)
    return dict(game=game, settings=settings, data=data, cache=cache,
                pipelines=pipelines or cache / "pipelines")


def arguments(title):
    """The bare-start contract lets Darner honor the saved console selection."""
    title = Path(title)
    if not title.is_absolute() or title.name.casefold() != GAME or _local(title, title.parent) != title:
        raise ValueError("Check the absolute path to the private Darner game executable.")
    return ["run", str(title), "--execute"]


def environment(original, title, env):
    """Translate the verified shared session paths before Studio assigns LOCALAPPDATA."""
    arguments(title)
    game = Path(title).parent
    source = Path(original).absolute().parent
    if game.is_relative_to(source) or source.is_relative_to(game):
        raise ValueError("Launch Darner only with the private game directory.")
    data, cache = (Path(env[key]) for key in ("LARP_DATA_DIR", "LARP_CACHE_DIR"))
    home = data.parent / "darner"
    pipelines = cache / "pipelines"
    for folder in (home, data, cache, pipelines):
        if (not folder.is_absolute() or _local(folder, source) != folder
                or any(folder.is_relative_to(root) or root.is_relative_to(folder)
                       for root in (source, game))):
            raise ValueError("Keep the private Darner session outside the original runner and game.")
        try:
            ordinary_path(folder)
        except FileNotFoundError:
            continue
        if not folder.is_dir():
            raise ValueError("Check the private Darner session folders.")
    if data.is_relative_to(cache) or cache.is_relative_to(data):
        raise ValueError("Keep Darner save data separate from its shader cache.")

    # Optional SDKs placed here would be auto-loaded even without an explicit
    # DLL path. Studio only approves files in the separate player inventory.
    if home.is_dir():
        for path, _, info in scan(home, Path()):
            if info and path.suffix.casefold() in {".dll", ".exe", ".asi"}:
                raise ValueError(f"Unexpected program in the private Darner home: {path.name}")

    # Only an explicit console choice is a trusted inherited setting. The menu
    # supplies the rest. In particular never forward DLL paths, restart commands,
    # custom mods folders, output files or the *_PICKED flags that enable moves.
    console = env.get("DARNER_CONSOLE", "").strip().casefold()
    for key in list(env):
        if key.upper().startswith("DARNER_"):
            del env[key]
    if console in ("series-s", "series-x"):
        env["DARNER_CONSOLE"] = console
    # Native VISE is next to the generated child, independent of the ambient
    # DLL/ASI search in Darner's mods folders. No shell or host file edits.
    env.update(DARNER_ENGINE="native", DARNER_GAME_DIR=str(game),
               DARNER_HOME=str(home), DARNER_DATA_DIR=str(data), DARNER_CACHE_DIR=str(cache),
               DARNER_PIPELINE_CACHE_DIR=str(pipelines), DARNER_NO_MODS="1",
               DARNER_UPDATE_CHECK="0", DARNER_MFG_UNLOCKER="0",
               DARNER_FORCE_MFG_RTX40="0", DARNER_DLSS5_DIRECT="0")


def _graphics(source, target, stage):
    """Import scalar F1 settings only. Omit menu environment overrides and cache paths."""
    from .launch_preferences import sync_settings

    rows = []
    for key, value in _values(source, settings=True).items():
        if (key != "pipeline_cache_dir" and not key.startswith(("darner_", "move_", "vise_"))
                and re.fullmatch(r"[a-z][a-z0-9_]*", key)
                and re.fullmatch(r"[a-zA-Z0-9_%+. -]+|[0-9]+[/:][0-9]+|[0-9.]+\u00b0", value)):
            rows.append(f"{key} = {value}\n")
    if rows:
        cleaned = stage / "settings.ini"
        cleaned.write_text("".join(rows), encoding="utf-8")
        sync_settings(cleaned, target / "settings.ini")


def _contents(root, *, source):
    """Hash regular profile data, pruning the provider before walking its resources."""
    from .core import digest

    files = {}

    def visit(path):
        ordinary_path(path)
        rel = path.relative_to(root)
        if path.is_dir():
            files[rel] = None
            for child in path.iterdir():
                if child.name.casefold() != "vise_addons":
                    visit(child)
            return
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Check Darner's save files for links or unusual entries.")
        if source:
            # Darner stores numbered blobs and extensionless manifests. Allow
            # data formats only, never programs masquerading as a save blob.
            if path.suffix.casefold() not in ("", ".sav", ".dat", ".bin", ".xml", ".txt", ".json"):
                return
            with path.open("rb") as stream:
                if stream.read(4).startswith((b"MZ", b"\x7fELF", b"#!")):
                    return
        files[rel] = digest(path)

    for name in ("storage", "saves"):
        path = root / name
        ordinary_path(path, missing=True)
        if path.is_dir():
            visit(path)
        elif path.exists():
            raise ValueError("Check Darner's saves and storage folders.")
    return files


def _seed_pair(source, target, stage):
    """Commit saves last. A partial storage copy can resume only if still identical."""
    ordinary_path(target / "saves", missing=True)
    if (target / "saves").exists():
        return False
    wanted = _contents(source, source=True)
    for name in ("saves", "storage"):
        if not any(path.parts[0] == name and sha for path, sha in wanted.items()):
            return False
    present = _contents(target, source=False)
    if any(wanted.get(rel) != sha for rel, sha in present.items()):
        return False
    for rel, sha in wanted.items():
        if sha is None:
            (stage / rel).mkdir()
        else:
            copy_verified(source / rel, stage / rel)
    if (_contents(stage, source=False) != wanted or _contents(source, source=True) != wanted
            or _contents(target, source=False) != present):
        raise ValueError("Darner save files changed during preparation. Close the game and retry.")

    # Studio already owns storage/settings/vise_addons. Keep that tree in
    # place, publish only missing data, and undo those additions on failure.
    with ExitStack() as transaction:
        for rel, sha in wanted.items():
            if rel.parts[0] != "storage" or rel in present:
                continue
            dst = target / rel
            ordinary_path(dst, missing=True)
            if dst.exists():
                raise ValueError("Darner storage changed during preparation. Retry Play.")
            if sha is None:
                dst.mkdir()
                transaction.callback(dst.rmdir)
            else:
                (stage / rel).rename(dst)
                transaction.callback(dst.rename, stage / rel)
        # Recheck the merged storage, including any pre-existing files, before
        # committing the complete save directory. A concurrent change aborts.
        storage = {rel: sha for rel, sha in wanted.items() if rel.parts[0] == "storage"}
        if _contents(target, source=False) != present | storage:
            raise ValueError("Darner storage changed during preparation. Retry Play.")
        (stage / "saves").rename(target / "saves")
        transaction.pop_all()
    return True


def reusable_files(folder):
    """Move intact cache pairs only. Darner checks the driver and format version at startup."""
    import re
    from .runner_adapters import _TITLE
    from .player import regular
    for name in ("render.pack", "render.raw.pack", "render.more.pack", "render.pipelines"):
        data, note = folder / name, folder / (name + ".from")
        regular(data)
        regular(note)
        if (not data.is_file() or not note.is_file() or (folder / (name + ".damaged")).exists()
                or note.stat().st_size > 256 or not data.stat().st_size):
            continue
        stamp = note.read_bytes().strip()
        if name == "render.pipelines":
            valid = re.fullmatch(rb"[0-9]+ [0-9a-f]{64}", stamp)
        else:
            valid = re.fullmatch(_TITLE + rb" [a-zA-Z0-9_-]+ [0-9]+ " + str(data.stat().st_size).encode(), stamp)
        if valid:
            yield data.name
            yield note.name


def seed_profile(original, env):
    """Seed the main Darner player only. Extra players and queued imports stay with Darner."""
    inputs = paths(original)  # Read the user's environment, not the private child's.
    source = inputs["data"] / TITLE_ID
    private = Path(env["LARP_DATA_DIR"])
    target = private / TITLE_ID
    protected = [Path(original).absolute().parent, inputs["data"], inputs["cache"], inputs["pipelines"]]
    if inputs["game"]:
        protected.append(inputs["game"].parent)
    for folder in (private, private.parent / "darner", Path(env["LARP_CACHE_DIR"])):
        if (not folder.is_absolute() or _local(folder, target) != folder
                or any(folder.is_relative_to(root) or root.is_relative_to(folder) for root in protected)):
            raise ValueError("Keep the private Darner session separate from original data and caches.")
    try:
        ordinary_path(source)
    except FileNotFoundError:
        return False
    for directory in reversed((target, *target.parents)):
        ordinary_path(directory, missing=True)
        if not directory.exists():
            directory.mkdir()
    with tempfile.TemporaryDirectory(dir=private, prefix=".darner-") as work:
        stage = Path(work)
        seeded = _seed_pair(source, target, stage)
        _graphics(inputs["settings"], target, stage)
    return seeded
