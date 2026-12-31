"""Bounded read-only pointers into the verified build, never bundled game data.

Generate the text index with tools/index_donor_sources.py. It contains only
locations, lengths and SHA-256 values. A source location is NOT permission
to compile a model. See donor_profiles and the separate qualification pass.
"""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import zlib

from resource_packer import ResourcePacker

VERSION = "1.0.2.1"
INDEX_SHA = "2b8330af9a40429d15f5c0e1b595e1deba26dca6e75c97eeecf1ac45a7a1d7b4"
TIERS = ("_hi", "_mid", "")


@dataclass(frozen=True)
class Resource:
    offset: int
    split: int
    digest: str
    members: tuple

    def spec(self, archive):
        entries = []
        offset = self.offset
        for stored, length, digest in self.members:
            entries.append(dict(offset=offset, stored=stored, decoded=length, sha256=digest))
            offset = (offset+stored+15) & ~15
        return dict(archive=archive, streams=entries)

    def decode(self, archive, *, fragment=False):
        try:
            _, sections = ResourcePacker.extract_streams(archive, self.spec(archive.name))
        except zlib.error as exc:
            raise ValueError(f"Damaged original vehicle stream in {archive.name}") from exc
        return self.assemble(sections, fragment=fragment)

    def assemble(self, sections, *, fragment):
        if len(sections) != len(self.members):
            raise ValueError("Incomplete vehicle resource")
        if fragment:
            data = ResourcePacker.stored_vehicle_fragment(
                b"".join(sections[:self.split]), b"".join(sections[self.split:]))
        else:
            data = b"".join(sections)
        if hashlib.sha256(data).hexdigest() != self.digest:
            raise ValueError("Vehicle reference fingerprint mismatch")
        return data


@dataclass(frozen=True)
class Sources:
    fragments: tuple
    info: Resource
    catalogue: tuple | None

    @property
    def pins(self):
        return tuple(row.digest for row in self.fragments) + (self.info.digest,)


def unpack(entry, fragment):
    offset, split, digest, *members = entry
    if (type(offset) is not int or offset < 0 or offset % 16 or type(split) is not int
            or not 1 <= split <= 2 or not (1 <= len(members)-split <= 2 if fragment else len(members)==split)
            or len(digest) != 64):
        raise ValueError("Invalid vehicle stream extent")
    for stored, decoded, member in members:
        if (type(stored) is not int or type(decoded) is not int or len(member) != 64
                or not 0 < stored <= 32*1024**2 or not 0 < decoded <= 32*1024**2):
            raise ValueError("Invalid vehicle stream member")
    return Resource(offset, split, digest, tuple(tuple(item) for item in members))


@lru_cache(maxsize=1)
def _load():
    path = Path(__file__).with_name("donor-streams.json")
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest()!=INDEX_SHA:
        raise ValueError("Re-extract Vehicle Forge. Native reference index is missing or changed.")
    obj = json.loads(raw)
    if obj["build"] != VERSION or len(obj["models"]) != 327:
        raise ValueError("Unexpected native reference index version")
    catalogues = tuple(tuple(item) for item in obj["catalogues"])
    result = {}
    for key, (catalogue, info, *fragments) in obj["models"].items():
        if len(fragments)!=len(TIERS) or (catalogue is not None and not 0<=catalogue<len(catalogues)):
            raise ValueError("Invalid vehicle resource family")
        result[key] = Sources(tuple(unpack(entry, True) for entry in fragments),
                              unpack(info, False), None if catalogue is None else catalogues[catalogue])
    return result


def identities():
    return frozenset(_load())


def lookup(name):
    if not isinstance(name, str) or name not in _load():
        raise ValueError(f"Unknown component donor {name!r}")
    return _load()[name]


def verify_inventory(models):
    if set(models) != _load().keys():
        raise ValueError("Original vehicle definitions do not agree with the verified reference index")
