"""Bounded streaming for OPEN vehicle imports. All spill files are private and temporary."""
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
import io
import mmap
import os
from pathlib import Path
import shutil
import struct
import tempfile
import zlib

MIB = 1 << 20
CHUNK = MIB
MEMBER = 2 << 30
TOTAL = 6 << 30
META = 16 * MIB
_current = ContextVar("vehicle_import", default=None)


def available():
    """Conservative in-memory working set for one block, not a file-size policy."""
    try:
        if os.name == "nt":
            import ctypes
            buf = ctypes.create_string_buffer(64)
            struct.pack_into("<I", buf, 0, len(buf))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(buf):
                return struct.unpack_from("<Q", buf, 16)[0]
        else:
            return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGESIZE")
    except (AttributeError, OSError, ValueError):
        pass
    return 256 * MIB


def memory_limit():
    return max(2*MIB, min(32*MIB, available() // 32))


@contextmanager
def operation(progress=None, cancelled=None, folder=None):
    """One budget per worker. No process-wide progress hooks or mutable shared files."""
    token = _current.set(dict(progress=progress, cancelled=cancelled, folder=folder,
                              expanded=0, resident=0))
    try:
        yield
    finally:
        _current.reset(token)


def tick(stage=None, done=0, total=0):
    state = _current.get()
    if state:
        if state["cancelled"] and state["cancelled"]():
            raise CancelledError()
        if stage and state["progress"]:
            state["progress"](stage, done, total)


def check_size(size, label, packed=None):
    if not 0 <= size <= MEMBER:
        raise ValueError(f"{label} declares {size:,} bytes outside the safe per-resource budget.")
    if packed is not None and size > max(64*MIB, packed * 512):
        raise ValueError(f"{label} expands excessively. Check the compressed data and page sizes.")


def _directory():
    state = _current.get()
    directory = state["folder"] if state else None
    if directory is None:
        from project import HOME, workspace_paths
        directory = workspace_paths.root(HOME) / "Jobs"
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    return directory


def _spill(size):
    directory = _directory()
    free = shutil.disk_usage(directory).free
    if free < size + 128*MIB:
        raise ValueError(f"Vehicle import needs {size/MIB:.1f} MiB of temporary space "
                         f"plus a 128 MiB reserve. Only {free/MIB:.1f} MiB is available.")
    # Anonymous on POSIX, delete-on-close on Windows. The read-only mapping
    # retains its contents until the last consumer drops the buffer.
    return tempfile.TemporaryFile(dir=directory, prefix="vf-read-")


def collect(chunks, expected, label, *, ceiling=MEMBER):
    """Small buffers stay in memory. Large ones never form a contiguous Python bytes copy."""
    if expected is not None:
        check_size(expected, label)
        if expected > ceiling:
            raise ValueError(f"{label} exceeds the remaining archive budget.")
    state = _current.get()
    limit = memory_limit()
    if state and state["resident"] >= 4 * limit:
        limit = min(limit, 128 * 1024)
    disk = expected is not None and expected > limit
    stream = _spill(expected) if disk else io.BytesIO()
    size = 0
    try:
        for block in chunks:
            size += len(block)
            if size > min(ceiling, MEMBER) or expected is not None and size > expected:
                raise ValueError(f"{label} exceeds its declared or permitted size.")
            tick(label if size >= CHUNK else None, size, expected or 0)
            if not disk and size > limit:
                old = stream
                stream = _spill(size)
                disk = True
                stream.write(old.getbuffer())
                old.close()
            if disk and expected is None and size % (16*MIB) < len(block):
                if shutil.disk_usage(_directory()).free < 144*MIB:
                    raise ValueError("Insufficient temporary space while unpacking this vehicle.")
            stream.write(block)
        if expected is not None and size != expected:
            raise ValueError(f"Incomplete {label}. Expected {expected:,} bytes, read {size:,}.")
        if not disk:
            if state:
                state["resident"] += size
            return stream.getvalue()
        stream.flush()
        return mmap.mmap(stream.fileno(), size, access=mmap.ACCESS_READ)
    finally:
        stream.close()


def read_stream(stream, size, label, *, ceiling=MEMBER):
    return collect(iter(lambda:stream.read(CHUNK), b""), size, label, ceiling=ceiling)


def inflate(source, expected, label):
    """Bound both compressor input and each output chunk, including highly compressible padding."""
    check_size(expected, label, len(source))
    state = _current.get()
    if state:
        state["expanded"] += expected
        if state["expanded"] > TOTAL:
            raise ValueError("Combined expanded vehicle data exceeds the safe working budget.")
    def blocks():
        decoder = zlib.decompressobj(-15)
        remaining = expected
        for offset in range(0, len(source), CHUNK):
            tick()
            part = source[offset:offset+CHUNK]
            while len(part):
                block = decoder.decompress(part, min(CHUNK, remaining+1))
                if block:
                    yield block
                    remaining -= len(block)
                if decoder.eof:
                    return
                part = decoder.unconsumed_tail
        raise ValueError(f"Incomplete {label}. Select an intact mod.")
    try:
        return collect(blocks(), expected, label)
    except zlib.error as exc:
        raise ValueError(f"Damaged {label}. Extract the mod again.") from exc


def sub_buffer(data, start, end, label, prefix=b""):
    """Build changed RSC headers in a stream instead of concatenating two large buffers."""
    view = memoryview(data)
    def blocks():
        if prefix:
            yield prefix
        for offset in range(start, end, CHUNK):
            yield view[offset:min(offset+CHUNK,end)]
    return collect(blocks(), end-start+len(prefix), label)


def same(left, right):
    if left is right:
        return True
    if len(left) != len(right):
        return False
    if type(left) is type(right) is bytes:
        return left == right
    for start in range(0, len(left), CHUNK):
        tick()
        if left[start:start+CHUNK] != right[start:start+CHUNK]:
            return False
    return True


class BufferReader(io.RawIOBase):
    """Seekable borrowed buffer for nested ZIP files without a second full copy."""
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def seek(self, offset, whence=0):
        pos = (0, self.pos, len(self.data))[whence] + offset
        if pos < 0:
            raise OSError("Invalid archive offset")
        self.pos = pos
        return pos

    def tell(self):
        return self.pos

    def read(self, size=-1):
        # ZIP reads its central directory in a single request before it
        # validates member offsets. Do not copy an untrusted multi-GiB span.
        if size > 64*MIB or size < 0 and len(self.data)-self.pos > 64*MIB:
            raise ValueError("Invalid or oversized ZIP directory.")
        block = self.data[self.pos:] if size < 0 else self.data[self.pos:self.pos+size]
        self.pos += len(block)
        return block
