"""Read local mod containers. Never extract archive paths to the filesystem."""
from pathlib import Path, PurePosixPath
import os
import struct
import subprocess
import tempfile
import zipfile
import zlib

from gta5_stream import (MEMBER, TOTAL, META, MIB, read_stream, check_size, tick, inflate,
                         BufferReader, sub_buffer)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KINDS = {".rpf", ".yft", ".ytd", ".meta", ".rar", ".zip", ".7z"}


def safe(name):
    name = name.replace("\\", "/")
    if name.startswith(("/", "-")) or ":" in name or ".." in name.split("/") or "\0" in name:
        raise ValueError(f"Unsafe archive path: {name!r}")
    return str(PurePosixPath(name))


def rar(path, name=None, *, ceiling=MEMBER):
    unavailable = "Archive support unavailable. Extract the mod and select its folder."
    if os.name == "nt":
        import ctypes
        directory = ctypes.create_unicode_buffer(32768)
        if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory)) < len(directory):
            raise ValueError(unavailable)
        tar = Path(directory.value)/"tar.exe"
    else:
        tar = Path("/usr/bin/tar")
    if not tar.is_absolute() or not tar.is_file():
        raise ValueError(unavailable)
    # Windows tar can lose Unicode paths in argv. Pass the file handle and
    # keep the child in its system directory, never in the mod workspace.
    cmd = [str(tar), "-tf" if name is None else "-xOf", "-"]
    if name is not None:
        if any(c in name for c in "*?"):
            raise ValueError("Wildcard in RAR member name")
        # bsdtar matches glob patterns even with shell=False. Match
        # brackets literally in author names and edition labels.
        cmd += ["--", name.replace("[","[[]")]
    with path.open("rb") as archive, subprocess.Popen(
            cmd, cwd=tar.parent, stdin=archive, stdout=subprocess.PIPE, creationflags=FLAGS) as proc:
        try:
            data = read_stream(proc.stdout, None, "Extracting vehicle archive",
                               ceiling=ceiling if name else 4*MIB)
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
        if proc.wait():
            raise ValueError("Cannot read this archive. Extract the mod locally and select its folder.")
        return data


def rpf(data, *, budget=lambda: MEMBER):
    if len(data)<16:
        raise ValueError("Incomplete RPF header. Select the complete mod archive.")
    magic, count, size, mode = struct.unpack_from("<4sII4s", data)
    if magic != b"7FPR" or mode not in (b"OPEN", bytes(4)):
        raise ValueError("Expected a readable OPEN GTA V RPF7 mod archive")
    start = 16 + 16 * count
    if count > 100000 or size > META or start + size > len(data):
        raise ValueError("Invalid RPF directory")
    names = bytes(data[start:start+size])
    seen = set()

    def visit(i, prefix):
        if i >= count or i in seen or prefix.count("/") > 64:
            raise ValueError("Invalid RPF tree")
        seen.add(i)
        at = 16 + i * 16
        offset, flags, a, b = struct.unpack_from("<4I", data, at)
        name_at = offset & 65535
        end_name = names.find(b"\0", name_at)
        if end_name < 0:
            raise ValueError("Invalid RPF member name. Check the directory table.")
        name = safe(names[name_at:end_name].decode("utf8"))
        path = prefix + name
        if flags == 0x7fffff00:
            for j in range(a, a+b):
                yield from visit(j, path + "/" if i else "")
            return
        if Path(path).suffix.lower() not in KINDS:
            return
        length = int.from_bytes(data[at+2:at+5], "little")
        pos = ((flags >> 8) & 0x7fffff) * 512
        resource = flags >> 31
        if resource and pos+16 > len(data):
            raise ValueError(f"Incomplete resource header: {path}")
        if resource and length == 0xffffff:
            length = int.from_bytes(bytes(data[pos+x] for x in (7,14,5,2)), "little")
        end = pos + (length or a)
        limit = min(budget(), META if path.casefold().endswith(".meta") else MEMBER)
        if (end > len(data) or pos < start + size or end-pos > limit or
                (resource and end-pos < 16) or (not resource and a > limit)):
            raise ValueError(f"Invalid RPF member: {path}")
        tick()
        if resource:
            version = (a >> 28) * 16 + (b >> 28)
            header = struct.pack("<4sIII", b"RSC7", version, a, b)
            payload = sub_buffer(data, pos+16, end, "Reading vehicle resource", header)
        elif b:
            raise ValueError(f"Protected entry requires a readable mod export: {path}")
        elif length:
            payload = inflate(memoryview(data)[pos:end], a, "compressed RPF entry")
        else:
            payload = sub_buffer(data, pos, end, "Reading RPF entry")
        yield path, payload

    yield from visit(0, "")


class Resources(dict):
    """The selected location is transient, never part of a portable project."""
    def __init__(self, source):
        super().__init__()
        self.location = Path(source).resolve(strict=True)


def discover(source):
    files = Resources(source)
    remaining = TOTAL
    entries = 100_000

    def limit(name):
        return min(remaining, META if name.lower().endswith(".meta") else MEMBER)

    def add(name, data, depth=0):
        nonlocal remaining, entries
        tick()
        entries -= 1
        if entries < 0 or len(data)>limit(name):
            raise ValueError(f"Archive entry exceeds the import budget: {name}")
        remaining -= len(data)
        if remaining < 0 or len(data) > MEMBER or depth > 8:
            raise ValueError("Mod exceeds import limits. Select a single DLC.")
        suffix = Path(name).suffix.lower()
        prefix = name + "/"
        if suffix == ".rpf":
            try:
                for entry, payload in rpf(data, budget=lambda: remaining):
                    add(prefix+entry, payload, depth+1)
            except (ValueError,zlib.error) as exc:
                raise ValueError(f"Check {name}. {exc}") from exc
        elif suffix == ".zip":
            try:
                with zipfile.ZipFile(BufferReader(data)) as archive:
                    if len(archive.filelist)>100_000:
                        raise ValueError("Too many entries in the selected ZIP.")
                    for item in archive.infolist():
                        if Path(item.filename).suffix.lower() in KINDS:
                            check_size(item.file_size, "ZIP entry", item.compress_size)
                            if item.file_size > limit(item.filename):
                                raise ValueError(f"ZIP entry too large: {item.filename}")
                            if item.flag_bits & 1:
                                raise ValueError(f"Supply a readable local export for {item.filename}.")
                            entry = safe(item.filename)
                            with archive.open(item) as stream:
                                payload = read_stream(stream, item.file_size, "Unpacking vehicle files")
                            add(prefix+entry, payload, depth+1)
                            del payload
            except (zipfile.BadZipFile,EOFError,NotImplementedError,zlib.error) as exc:
                raise ValueError(f"Cannot read {name}. Check the ZIP or select its extracted folder.") from exc
        elif suffix in (".rar", ".7z"):
            from project import HOME, workspace_paths
            jobs = workspace_paths.root(HOME)/"Jobs"
            jobs.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=jobs) as folder:
                path = Path(folder)/("input" + suffix)
                path.write_bytes(data)
                for entry in bytes(rar(path)).decode("utf8").splitlines():
                    if Path(entry).suffix.lower() in KINDS:
                        add(prefix+safe(entry), rar(path, entry, ceiling=limit(entry)), depth+1)
        else:
            if name.lower() in files:
                raise ValueError("Duplicate resource: "+name)
            files[name.lower()] = bytes(data) if suffix == ".meta" else data

    source = Path(source).resolve(strict=True)
    for path in source.rglob("*") if source.is_dir() else [source]:
        if path.suffix.lower() not in KINDS or not path.is_file():
            continue
        if not path.resolve().is_relative_to(source) or path.stat().st_size > limit(path.name):
            raise ValueError("External or oversized input: "+path.name)
        with path.open("rb") as stream:
            block = read_stream(stream, os.fstat(stream.fileno()).st_size, "Reading vehicle files",
                                ceiling=limit(path.name))
        add(path.relative_to(source).as_posix() if source.is_dir() else path.name, block)
        del block
    return files
