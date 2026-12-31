"""Session-local vehicle catalogue for the verified title.

Both layouts verify the original archive. Only a verified stream adapter may
skip fitting the generated body into the original fixed-size deflate slot.
"""
import hashlib
from pathlib import Path
import struct
import zlib

from metadata_control import ENTRY, STORED, PLAIN
from .package_storage import ordinary_path, require_space


NAME = "vehicle_metadata.rpf"
STREAM_NAME = "vehicle_metadata.zmt"
_HEADER = struct.Struct("<4s4BII")
START = 0x8ac6000
SIZE = 0xC142000 - START
OFFSET = ENTRY - START
ORIGINAL = "9f3c5943e5c35b93aa97fd01cfdb8eab09d6ac512e0facb01b1f1805f3922966"
PREFIX = "a52366cc8e2ef0409439372fb86cd9f74f9a70eed84cef16af5a84e265ab4aec"
SUFFIX = "60c1cea742bd036e364138a94f76e5820fc25862e904f02ae028c51a2802e72e"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _check_stream(packed, body):
    if len(packed) != STORED:
        raise ValueError("Invalid vehicle catalogue block length")
    z = zlib.decompressobj()
    try:
        raw = z.decompress(packed, PLAIN + 1)
    except zlib.error as exc:
        raise ValueError("Corrupt compressed vehicle catalogue") from exc
    if len(raw) != PLAIN or not z.eof or z.unused_data or _sha(raw) != body:
        raise ValueError("Vehicle catalogue does not match the selected packages")
    return raw


def size(streamed):
    return _HEADER.size + PLAIN if streamed else SIZE


def _header():
    return _HEADER.pack(b"RSC8", 3, 31, 0, 0, PLAIN, 3)


def _read(path):
    ordinary_path(path)
    length = size(path.name == STREAM_NAME)
    if path.name not in (NAME, STREAM_NAME) or path.stat().st_nlink != 1 or path.stat().st_size != length:
        raise ValueError("Expected one private vehicle catalogue")
    with path.open("rb") as f:
        data = f.read(length + 1)
    if len(data) != length:
        raise ValueError("Vehicle catalogue changed during verification")
    return data


def verify(path, body):
    """Read back the exact header and body, or every unchanged archive byte."""
    path = Path(path)
    data = _read(path)
    view = memoryview(data)
    if path.name == STREAM_NAME:
        if view[:_HEADER.size] != _header() or _sha(view[_HEADER.size:]) != body:
            raise ValueError("Invalid streamed vehicle catalogue header or body")
        return _sha(data)
    if _sha(view[:OFFSET]) != PREFIX or _sha(view[OFFSET+STORED:]) != SUFFIX:
        raise ValueError("Foreign data in the vehicle catalogue")
    _check_stream(view[OFFSET:OFFSET+STORED], body)
    return _sha(data)


def _target(source, folder, streamed):
    target = Path(folder) / (STREAM_NAME if streamed else NAME)
    ordinary_path(target, missing=True)
    if target.exists() or target.resolve().is_relative_to(Path(source).parent.resolve()):
        raise ValueError("Choose a fresh private catalogue directory outside the original game")
    require_space(target.parent, size(streamed), "vehicle catalogue")
    return target


def verified_original(source):
    source = Path(source)
    ordinary_path(source)
    with source.open("rb") as f:
        f.seek(START)
        original = f.read(SIZE)
    if len(original) != SIZE or _sha(original) != ORIGINAL:
        raise ValueError("The original vehicle catalogue differs from the supported title build")
    return original


def _write_stream(target, payload, body):
    with target.open("xb") as f:
        f.write(_header())
        f.write(payload)
    return verify(target, body)


def direct(source, folder, payload, body):
    """Measure or write the complete uncompressed RSC8 for a verified direct session."""
    if len(payload) != PLAIN or _sha(payload) != body:
        raise ValueError("Vehicle catalogue does not match the selected packages")
    verified_original(source)
    if folder is not None:
        return _write_stream(_target(source, folder, True), payload, body)


def create(source, folder, packed, body, *, streamed=False):
    """Keep existing fixed-block providers readable, including older stream snapshots."""
    payload = _check_stream(packed, body)
    target = _target(source, folder, streamed)
    original = verified_original(source)
    if streamed:
        return _write_stream(target, payload, body)
    with target.open("xb") as f:
        f.write(memoryview(original)[:OFFSET])
        f.write(packed)
        f.write(memoryview(original)[OFFSET+STORED:])
    return verify(target, body)
