"""Verified local 1.0.2.1 catalogue and aligned resource readers.

The archive inventory is read only after the user has prepared local resources.
Nothing in the cache can grant permission to read an additional archive.
"""
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import struct
import zlib

from late_vehicle_package import BASE_SHA, MODEL, directory, string_bytes, system, u
from local_game_resources import file_stamp
from metadata_control import ENTRY, STORED, PLAIN


def current_archive():
    import reference_data
    from game_resources import home
    env = reference_data.environment(home(), compile_only=True)
    return Path(env["archive"])


def stamp(archive):
    path = Path(archive)
    return path, tuple(file_stamp(path))


def read_catalogue(archive):
    with archive.open("rb") as stream:
        stream.seek(ENTRY)
        packed = stream.read(STORED)
    obj = zlib.decompressobj()
    try:
        body = obj.decompress(packed, PLAIN + 1)
    except zlib.error as exc:
        raise ValueError("Invalid vehicle catalogue stream") from exc
    if not obj.eof or len(body) != PLAIN or hashlib.sha256(body).hexdigest() != BASE_SHA:
        raise ValueError("Unsupported vehicle metadata archive")
    return body


def definitions(body, *, expected=327):
    tables = directory(body)
    models = {}
    for kind, size, ptr in tables:
        if kind != MODEL:
            continue
        if size % 1152:
            raise ValueError("Invalid definition pool")
        for off in range(system(ptr), system(ptr) + size, 1152):
            key = string_bytes(body, tables, u("Q", body, off + 8)).decode("ascii")
            if key.lower() in models:
                raise ValueError("Ambiguous native vehicle name")
            models[key.lower()] = (key, body[off:off+1152])
    if len(models) != expected:
        raise ValueError("Unexpected stock identity count")
    return models


@lru_cache(maxsize=3)
def _vehicles(archive, fingerprint):
    result = definitions(read_catalogue(archive))
    if stamp(archive)[1] != fingerprint:
        raise ValueError("Archive changed during vehicle discovery")
    return result


def vehicles(archive):
    return _vehicles(*stamp(archive)).copy()


def resource_entries(data, *, limit=512*1024):
    """Enumerate complete aligned compressed metadata members in a verified range."""
    for match in re.finditer(rb"\x78[\xda\x9c\x01\x5e]", data):
        pos = match.start()
        if pos % 16:
            continue
        obj = zlib.decompressobj()
        try:
            head = obj.decompress(data[pos:pos+420], 32)
            if head[16:21] != b"0DRPz":
                continue
            obj = zlib.decompressobj()
            raw = data[pos:pos+limit]
            result = obj.decompress(raw, limit + 1)
        except zlib.error:
            continue
        if obj.eof and len(result) <= limit:
            yield pos, len(raw)-len(obj.unused_data), result


def schema(payload):
    """Enumerate all PSIN/LSCH records, including types without live instances."""
    end = struct.unpack_from(">I", payload, 4)[0]
    if payload[:4] != b"PSIN" or payload[end:end+4] != b"LSCH":
        raise ValueError("Missing linked field schema")
    stop = end + struct.unpack_from(">I", payload, end+4)[0]
    if stop > len(payload):
        raise ValueError("Truncated linked schema")
    at = end + 8
    types = []
    while at+32 <= stop and payload[at+16:at+24] == b"\xaa"*8:
        types.append(struct.unpack_from("<I20xI2xH", payload, at))
        at += 32
    for kind, stride, count in types:
        if at+16*count > stop:
            raise ValueError("Truncated native fields")
        fields = tuple(struct.iter_unpack("<4I", payload[at:at+16*count]))
        at += 16*count
        yield kind, stride, fields
    if at != stop:
        raise ValueError("Invalid schema boundary")
