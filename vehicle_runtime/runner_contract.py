"""Read-only evidence for compatible runner protocols, independent of branding.

This is a structural probe, not proof of authenticity or successful gameplay.
No candidate is loaded or invoked. Only a fixed set of path options is mapped.
"""
import json
import mmap
from pathlib import Path
import re
import struct

from . import player
from .package_storage import ordinary_path, scan

_HELPER = re.compile(
    r"(?:^|[^a-z0-9])(?:launcher|updat(?:er?|ing)|uninst(?:all(?:er)?)?\d*|setup|installer|"
    r"crash(?:pad|report(?:er)?|handler|sender|dump)?|reporter|patcher|bootstrapper|"
    r"configurator|unins\d*|redist|converter|diagnostics|helper|testhost)(?:$|[^a-z0-9])", re.I)


def helper(name):
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return bool(_HELPER.search(words) or re.search(
        r"(?:launcher|updater|uninstaller|crashreporter|crashhandler)(?:\d+)?(?:\.exe)?$", name, re.I))


class _Sections:
    """Search mapped sections only. A launcher may embed a complete runner as a resource."""

    def __init__(self, data, ranges):
        self.data = data
        self.ranges = sorted(ranges)

    def find(self, token, offset=0):
        for start, end in self.ranges:
            if offset < end:
                pos = self.data.find(token, max(start, offset), end)
                if pos != -1:
                    return pos
        return -1


def _image(data):
    """Check that the file is a PE32+ application, not a renamed DLL or truncated image."""
    if len(data) < 64 or data[:2] != b"MZ":
        return None
    offset = struct.unpack_from("<I", data, 60)[0]
    if offset < 64 or offset + 26 > len(data):
        return None
    signature, machine, count, size, flags, magic = struct.unpack_from("<4sHH12xHHH", data, offset)
    start = offset + 24 + size
    if (signature != b"PE\0\0" or machine != 0x8664 or magic != 0x20B or not flags & 2 or flags & 0x2000
            or not 1 <= count <= 96 or size < 112 or start + count * 40 > len(data)
            or struct.unpack_from("<H", data, offset + 24 + 68)[0] not in (2, 3)):
        return None
    ranges = []
    code = False
    for i in range(count):
        section = start + i * 40
        raw, pos, attrs = struct.unpack_from("<II12xI", data, section + 16)
        if not raw:
            continue
        if pos < start + count * 40 or raw + pos > len(data):
            return None
        if data[section:section + 8].startswith((b".rsrc", b".reloc", b".debug")):
            continue
        if attrs & 0x40000000:
            ranges.append((pos, pos + raw))
            code |= bool(attrs & 0x20000000)
    return _Sections(data, ranges) if code else None


def _prefixes(data, key):
    """Bounded names, in image order. Rust may concatenate FOO_HOMEOLDER_FOO_HOME."""
    names = {}
    pos = 0
    for _ in range(64):
        pos = data.find(key, pos)
        if pos < 0:
            break
        start = next(start for start, end in data.ranges if start <= pos < end)
        before = data.data[max(start, pos - 40):pos].rsplit(key, 1)[-1]
        match = re.search(rb"[A-Z][A-Z0-9_]{1,39}$", before)
        pos += len(key)
        if match:
            names[match[0]] = None
    return tuple(names)


def _namespace(data, *, native=False):
    # Require the same prefix at multiple independent option sites.
    keys = (b"_DATA_DIR", b"_CACHE_DIR", b"_NO_MODS")
    fields = [_prefixes(data, k) for k in keys]
    mods = _prefixes(data, b"_MODS_DIR")
    fields.append(mods + _prefixes(data, b"_SHADER_REPLACE"))
    # Select only a prefix observed intact at least once. Never infer a new
    # environment variable from an arbitrary common suffix.
    matches = {name for name in set().union(*fields)
               if all(any(token.endswith(name) for token in field) for field in fields)}
    names = {name for name in matches if not any(other != name and other.endswith(name) for other in matches)}
    if len(names) == 1:
        name = names.pop()
        # A shader path or another namespace's mod option cannot prove a native loader.
        if not native or name in mods or any(t.endswith(k + name) for t in mods for k in keys):
            return name.decode("ascii")
    return ""


def _mod_homes(data, namespace):
    """Recognize the current and legacy home options of one loader, never arbitrary paths."""
    names = _prefixes(data, b"_HOME")
    current = namespace.encode("ascii")
    if current not in names:
        return ()
    return (namespace, *(n.decode("ascii") for n in names if n.endswith(b"_" + current)))


def _classic_identity(data, matches, product):
    """Distinguish related loaders which include each other's source credits.

    Match only complete contracts. Neither a brand string nor a build stamp
    proves authenticity. Keep the existing priority for older untagged builds.
    """
    if len(matches) > 1:
        def words(value):
            return re.sub("[^a-z0-9]+", " ", value.casefold()).strip()
        names = {family: spec.executable[:-4] for family, spec in matches}
        named = [family for family, stem in names.items()
                 if product and words(product) == words(stem)]
        if len(named) == 1:
            return named[0]
        referenced = [family for family, spec in matches
                      if data.find(spec.executable.encode("ascii")) >= 0]
        if len(referenced) == 1:
            return referenced[0]
        stamped = [family for family, stem in names.items()
                   if data.find(b";" + stem.encode("ascii") + b" build") >= 0]
        if len(stamped) == 1:
            return stamped[0]
    return matches[0][0]


def _inspect(path, *, product="", native=False):
    from . import runner_adapters as adapters
    if (path.suffix.casefold() != ".exe" or path.parent.name.casefold() == "native"
            or helper(path.name) or helper(product) or adapters.generated(path) or adapters.moonshot(path)):
        return "", "", ()
    player.regular(path)
    if not 64 <= path.stat().st_size <= 512 * 1024**2:
        return "", "", ()
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        data = _image(mapped)
        if not data or any(data.find(t) < 0 for t in adapters._COMMON):
            return "", "", ()
        from .runner_identity import pe_metadata
        if helper(pe_metadata(path, roles=True)[0]) or data.find(b"VEHICLE_FORGE_STARTUP_ARCHIVE") >= 0:
            return "", "", ()
        # Retain existing release verification even after an executable is renamed.
        matches = [(family, spec) for family, spec in adapters.ADAPTERS.items()
                   if all(data.find(t) >= 0 for t in spec.markers if t not in adapters._COMMON)]
        if matches:
            return _classic_identity(data, matches, product or pe_metadata(path)[0]), "", ()
        if data.find(b"--execute") < 0:
            return "", "", ()
        namespace = _namespace(data, native=native)
        if not namespace:
            return "", "", ()
        if native:
            options = tuple(name + "_HOME" for name in _mod_homes(data, namespace))
            for suffix in ("CONFIG", "PIPELINE_CACHE_DIR"):
                name = namespace + "_" + suffix
                if data.find(name.encode("ascii")) >= 0:
                    options += (name,)
            return "portable", namespace, options
        return "portable", namespace, ()


def contract(path, *, product=""):
    """Return a known protocol or generic portable protocol and its environment namespace."""
    family, namespace, _ = _inspect(path, product=product)
    return family, namespace


def portable_loader(path):
    """Return extra-directory and home namespaces only for a portable native loader."""
    family, namespace, options = _inspect(path, native=True)
    homes = tuple(key[:-5] for key in options if key.endswith("_HOME"))
    return (namespace, homes) if family == "portable" else None


def manifest_issue(path, fingerprint):
    """A local manifest can contradict an installation but cannot prove a publisher."""
    folder = path.parent
    info = folder / "build-info.json"
    if info.exists():
        ordinary_path(info)
        try:
            if info.stat().st_size > 1024 * 1024:
                raise ValueError
            record = json.loads(info.read_bytes())
            expected = record.get("sha256") if isinstance(record, dict) else None
            if expected is not None and (not isinstance(expected, str) or expected.casefold() != fingerprint):
                return "The selected executable does not match the SHA-256 in build-info.json."
        except (ValueError, RecursionError):
            return "Cannot read the installed runner build information."
    return ""


def layout_issue(path, fingerprint):
    if issue := manifest_issue(path, fingerprint):
        return issue
    folder = path.parent
    shaders = folder / "shader-replace"
    ordinary_path(shaders, missing=True)
    external = shaders.is_dir() and any(info and info[0] for _, _, info in scan(shaders, Path(shaders.name)))
    from . import graphics_runtime as dx
    bundled = True
    for rel in ("SDL3.dll", "D3D12/D3D12Core.dll"):
        item = folder / rel
        if not item.exists():
            if rel.endswith(dx.CORE) and (item.parent.exists() or (bundled and not external)):
                try:
                    if dx.exports(path):
                        dx.inspect(path)
                        continue
                except (OSError, ValueError) as exc:
                    return str(exc)
                if item.parent.exists():
                    return "Incomplete Direct3D installation. Restore the original runner files."
            bundled = False
            continue
        ordinary_path(item)
        if not item.is_file() or player.executable_architecture(item) != "x64":
            if rel.endswith(dx.CORE) and item.is_file() and dx.owned(path, item.parent):
                try:
                    if repair := dx.inspect(path):
                        if repair.replace and repair.folder == item.parent:
                            continue
                except (OSError, ValueError) as exc:
                    return str(exc)
            return f"Incompatible or damaged runner file: {rel}. Restore the x64 release."
    if not external and not bundled:
        return "Incomplete runner installation. Select the complete shader or bundled graphics runtime."
    return ""


def launch_paths(exe, env):
    """Translate the prepared session at the process boundary, never outside the child environment."""
    family, namespace = contract(exe)
    if family != "portable" or not namespace:
        raise ValueError("Runner capabilities changed. Select the original installation again.")
    if namespace == "LARP":
        return
    prefix = namespace + "_"
    if any(k.upper() == prefix + "NO_MODS" and v not in ("0", "") for k, v in env.items()):
        raise ValueError("Turn off Clean Launch to play with add-ons.")
    keys = ("DATA_DIR", "CACHE_DIR", "DLSS_PATH", "FSR_PATH", "XESS_PATH",
            "STREAMLINE_DIR", "SDL_PATH", "SHADER_REPLACE")
    reserved = set(keys) | {"GAME_DIR", "CONFIG", "MODS_DIR", "PIPELINE_CACHE_DIR", "PLUGIN_HOST"}
    for key in list(env):
        if key.upper().startswith(prefix) and key.upper()[len(prefix):] in reserved:
            del env[key]
    for suffix in keys:
        if "LARP_" + suffix in env:
            env[prefix + suffix] = env.pop("LARP_" + suffix)


def _session_file(path):
    ordinary_path(path, missing=True)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Restore the private runner settings as ordinary, unlinked files.")
    return str(path)


def direct_paths(pair, root, env, options):
    """Bind writable locations last, after importing launcher preferences into the child."""
    from . import runner_adapters as adapters
    from .launcher_link import checked_options

    target = pair["runner"]
    spec = adapters.adapter(target)
    lmb = spec is adapters.ADAPTERS["lmb"] or adapters.direct_title(target)
    if adapters.portable(target):
        family, namespace, supported = _inspect(Path(pair["path"]), native=True)
        if family != "portable":
            raise ValueError("Runner capabilities changed. Select the original installation again.")
    elif lmb:
        namespace, supported = "LARP", ("LARP_CONFIG", "LARP_PIPELINE_CACHE_DIR")
    elif spec and not spec.components and b"LARP_MODS_DIR" in spec.markers:
        namespace, supported = "LARP", ()
    else:
        raise ValueError("This runner needs the separate managed player.")

    prefix = namespace + "_"
    # Do not let an inherited option, an old home alias or a matching launcher's
    # external cache redirect this direct session. Keep graphics and input choices.
    reserved = {prefix + suffix for suffix in (
        "DATA_DIR", "CACHE_DIR", "PIPELINE_CACHE_DIR", "CONFIG", "GAME_DIR", "HOME",
        "MODS_DIR", "PLUGIN_HOST", "PROGRESS_FILE", "CONTROLS_INI", "BINDINGS_INI")}
    for key in list(env):
        if key.upper() in reserved or key.upper() in supported:
            del env[key]
    env[prefix + "DATA_DIR"] = str(root / "data")
    env[prefix + "CACHE_DIR"] = str(root / "cache")
    if not lmb:
        # LMB discovers its own mods beside the launcher and has no override.
        env[prefix + "MODS_DIR"] = pair["mods"]
    if prefix + "HOME" in supported:
        # A home override adds another search location. Do not silently activate
        # anything outside the locations already checked by the mod transaction.
        extra = root / "mods"
        ordinary_path(extra, missing=True)
        if extra.exists() and (not extra.is_dir() or any(extra.iterdir())):
            raise ValueError("Keep the private runner session's mods folder empty.")
        env[prefix + "HOME"] = str(root)
    if prefix + "PIPELINE_CACHE_DIR" in supported:
        pipelines = root / "cache" / "pipelines"
        ordinary_path(pipelines, missing=True)
        if pipelines.exists() and not pipelines.is_dir():
            raise ValueError("Restore the private pipeline cache directory.")
        env[prefix + "PIPELINE_CACHE_DIR"] = str(pipelines)
    if prefix + "CONFIG" in supported:
        config = root / ("lmb.toml" if lmb else "runner.toml")
        env[prefix + "CONFIG"] = _session_file(config)

    # CLI options take priority over environment variables. A launcher may have
    # supplied its own writable TOML and progress file before handing Play to us.
    args = list(options)
    if lmb:
        for i, flag in enumerate(args[:-1]):
            if flag == "--config":
                args[i + 1] = env["LARP_CONFIG"]
            elif flag == "--progress-file":
                args[i + 1] = _session_file(root / "logs/prewarm-progress.json")
    return checked_options(args, root if lmb else None)
