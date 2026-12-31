"""Read capability markers in pinned runtime components without loading code."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import struct


def _pe_value(image, name, kind):
    """Query one x64 PE directory without loading code or following forwarders."""
    def u32(pos):
        return struct.unpack_from("<I", image, pos)[0]

    def u16(pos):
        return struct.unpack_from("<H", image, pos)[0]

    try:
        if image[:2] != b"MZ":
            return False
        pe = u32(60)
        if image[pe:pe+6] != b"PE\0\0\x64\x86":
            return False
        count, optional, header = u16(pe+6), u16(pe+20), pe+24
        if not (1 <= count <= 96 and optional >= 120 and u16(header) == 0x20b and u32(header+108)):
            return False
        sections = []
        for i in range(count):
            at = header + optional + i*40
            sections.append((u32(at+12), u32(at+16), u32(at+20), u32(at+36)))

        def offset(rva, size, code=False):
            for start, length, file_at, flags in sections:
                relative = rva - start
                if 0 <= relative and relative + size <= length and file_at + relative + size <= len(image):
                    if code and not (flags & 0x20000000):
                        raise ValueError("Non-executable export")
                    return file_at + relative
            raise ValueError("Invalid runtime section")

        if kind == "imports":
            if optional < 128 or u32(header+108) < 2:
                return ()
            address, size = u32(header+120), u32(header+124)
            if not address:
                return ()
            names = []
            for index in range(min(size // 20, 1024)):
                entry = offset(address + index*20, 20)
                rva = u32(entry+12)
                if not rva:
                    return tuple(names)
                pos = offset(rva, 1)
                raw, end, _ = image[pos:pos+260].partition(b"\0")
                if not end:
                    raise ValueError("Invalid import")
                offset(rva, len(raw)+1)
                names.append(raw.decode("ascii").casefold())
            return ()
        address, size = u32(header+112), u32(header+116)
        if not address or size < 40:
            return False
        directory = offset(address, 40)
        functions, names = u32(directory+20), u32(directory+24)
        if not (1 <= names <= 65536 and 1 <= functions <= 65536):
            return False
        table = offset(u32(directory+28), functions*4)
        pointers = offset(u32(directory+32), names*4)
        ordinals = offset(u32(directory+36), names*2)
        symbol = name.encode("ascii") + b"\0"
        for i in range(names):
            pos = offset(u32(pointers+i*4), 1)
            if image[pos:pos+len(symbol)] == symbol:
                ordinal = u16(ordinals+i*2)
                if ordinal >= functions:
                    return False
                target = u32(table+ordinal*4)
                if not target or address <= target < address + size:
                    return False
                if kind == "uint":
                    return u32(offset(target, 4))
                if kind == "pointer":
                    address = struct.unpack_from("<Q", image, offset(target, 8))[0]
                    base = struct.unpack_from("<Q", image, header+24)[0]
                    relative = address - base
                    start = offset(relative, 1)
                    value, end, _ = image[start:start+260].partition(b"\0")
                    if not end:
                        raise ValueError("Unterminated export")
                    offset(relative, len(value)+1)
                    return value
                offset(target, 1, code=True)
                return True
    except (ValueError, struct.error):
        return False
    return False


def imported_libraries(image):
    """Normal imports only. Optional delay-loaded features are not prerequisites."""
    return _pe_value(image, "", "imports") or ()


def exported_function(image, name):
    """Recognize a non-forwarded x64 function, never permission to execute it."""
    return _pe_value(image, name, "function") is True


def sdk_exports(image, *, core=False):
    """The version is an exported UINT. The relative SDK path is an exported LPCSTR."""
    version = _pe_value(image, "D3D12SDKVersion", "uint")
    if core:
        return version if type(version) is int else None
    path = _pe_value(image, "D3D12SDKPath", "pointer")
    if version is False and path is False:
        return None
    if type(version) is not int or not version or not isinstance(path, bytes):
        raise ValueError("Invalid Direct3D SDK declaration. Restore the complete x64 runner.")
    return version, path


_pending = ContextVar("assembling_native_mod", default=None)


@contextmanager
def assembling(base, pair, runtime):
    """Allow the current compilation to inspect its exact staged runtime."""
    token = _pending.set((base, pair, runtime))
    try:
        yield
    finally:
        _pending.reset(token)


def pending_runtime(base, pair):
    """Only the current transaction's exact profile and approved pairing can see its runtime."""
    staged = _pending.get()
    return staged[2] if staged and staged[:2] == (base, pair) else None


def _path(base, record, component):
    from . import managed_player, mod_target, runner_adapters, stock_player
    host = Path(record["executable"])
    if record.get("nativeMod") is True:
        target = record["runner"]
        current = mod_target.pairing(host, target)
        if not mod_target.approved(current):
            raise ValueError("Check this runner's mod approval.")
        runtime = pending_runtime(base, current) or Path(current["mods"]) / "VehicleForge/runtime"
        return runtime / component
    target = managed_player.check_binding(base, record)
    if not stock_player.approved(host, target, layered=True):
        raise ValueError("Check this runner's pairing.")
    return runner_adapters.component_root(host.parent, target) / component


def trusted_export(base: Path, component: str, marker: str) -> bool:
    """Check this installation's exact approved, digest-pinned Forge pairing."""
    import hashlib
    from . import player
    from .core import load
    try:
        record = load(base/"runner.json")
        if record.get("layeredVfs") is not True:
            return False
        if component not in player.FORGE_0910:
            return False
        path = _path(base, record, component)
        player.regular(path)
        if not 0 < path.stat().st_size <= 64 * 1024**2:
            return False
        image = path.read_bytes()
        return (hashlib.sha256(image).hexdigest() == player.FORGE_0910[component] and
                exported_function(image, marker))
    except (ValueError, OSError, KeyError, TypeError):
        return False
