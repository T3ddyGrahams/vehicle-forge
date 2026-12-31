"""Reproduce the 1.0.2.1 reference fingerprints from authorized original files.

Run with a configured developer workspace. Output contains no assets. Uses
only the clear, aligned vehicle streams and the existing verified readers.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/p) for p in ("compiler", "research", ".")]

from component_catalog import HEADER, BODY, identity
from donor_profiles import PINS
from donor_sources import TIERS, VERSION
from late_vehicle_package import directory, system, u
from local_game_resources import LocalGameResources
from resource_packer import ResourcePacker
from title_data import vehicles
from game_resources import home
from reference_data import environment

# Only the measured vehicle ranges for this specific build are examined.
INFO_RANGE = (145_000_000, 203_000_000)
FRAGMENT_RANGE = (71_700_000_000, 75_900_000_000)
ZHEAD = (0xda, 0x9c, 1, 0x5e)


def pages(stream, first, last):
    """Enumerate possible heads, not directory or unaligned file contents."""
    batch = 32*1024**2
    for start in range(first & ~4095, last, batch):
        stream.seek(start)
        data = stream.read(min(batch, last-start)+512)
        for delta in (0, 16):
            rows = np.frombuffer(data, dtype="u1")[delta:delta+batch:4096]
            for i in np.flatnonzero(rows==120):
                at = int(i)*4096+delta
                if at+1>=len(data) or data[at+1] not in ZHEAD:
                    continue
                try:
                    head = zlib.decompressobj().decompress(data[at:at+512],192)
                except zlib.error:
                    continue
                if len(head)>=32:
                    yield start+at,head


def chunk(stream, pos, limit):
    codec = zlib.decompressobj()
    stream.seek(pos)
    data = bytearray()
    while not codec.eof and len(data)<=limit:
        piece = stream.read(131072)
        if not piece:
            break
        data.extend(codec.decompress(piece, limit+1-len(data)))
    if not codec.eof or len(data)>limit:
        raise ValueError("Incomplete native stream")
    end = stream.tell()-len(codec.unused_data)
    return (end+15)&~15, (end-pos, len(data), hashlib.sha256(data).hexdigest()), bytes(data)


def follows(stream, pos):
    stream.seek(pos)
    raw = stream.read(2)
    return len(raw)==2 and raw[0]==120 and raw[1] in ZHEAD


def resource(stream, pos, fragment):
    start = pos
    parts, members = [], []
    while len(members)<(4 if fragment else 2) and follows(stream,pos):
        pos,entry,content = chunk(stream,pos,32*1024**2 if fragment else 2**20)
        members.append(entry)
        parts.append(content)
    if not members:
        raise ValueError("Empty native resource")
    if fragment:
        # A section consists of whole 64 KiB pages, a remainder or both.
        # For a three-member resource the middle member disambiguates it.
        split = 2 if len(parts)==4 or (len(parts)==3 and len(parts[1])%65536) else 1
        data = ResourcePacker.stored_vehicle_fragment(b"".join(parts[:split]), b"".join(parts[split:]))
    else:
        split = len(parts)
        data = b"".join(parts)
    return [start,split,hashlib.sha256(data).hexdigest(),*members], data


def catalog(stream, pos):
    """Read up to the end of the last available clear schema member."""
    start = pos
    data = bytearray()
    count = 0
    while count<90 and follows(stream,pos):
        pos,_,part = chunk(stream,pos,65536)
        data.extend(part)
        count += 1
        if len(part)<65536:
            break
    end = struct.unpack_from(">I",data,4)[0]
    if data[end:end+4]!=b"LSCH" or end+struct.unpack_from(">I",data,end+4)[0]>len(data):
        raise ValueError("Incomplete vehicle schema")
    directory_rows = []
    at = 8
    while at+16<=end and data[at+8:at+16]==b"\xaa"*8:
        directory_rows.append(struct.unpack_from("<II",data,at))
        at += 16
    at = (at+15)&~15
    owners = []
    for kind,length in directory_rows:
        if kind==BODY:
            if length%176:
                raise ValueError("Incomplete body catalogue")
            owners.extend(u("Q",data,j+8) for j in range(at,at+length,176))
        at = (at+length+15)&~15
    if at!=end or not owners or len(set(owners))!=len(owners):
        raise ValueError("Invalid catalogue ownership")
    return [start,count,hashlib.sha256(data).hexdigest()], owners


def unique(target, key, value):
    if key in target:
        raise ValueError(f"Ambiguous source for {key}")
    target[key] = value


def discover(archive):
    models = vehicles(archive)
    keys = {identity(k):k for k in models}
    names = {k+s for k in models for s in TIERS}
    metadata, fragments, links, catalogues = {}, {}, {}, []
    with archive.open("rb") as stream:
        for pos, head in pages(stream,*INFO_RANGE):
            if head[16:21]!=b"0DRPz":
                continue
            try:
                entry, body = resource(stream,pos,False)
                rows = directory(body)
            except (ValueError, zlib.error, struct.error):
                continue
            for kind,n,ptr in rows:
                if kind==0xf14244fd and n in (192,384):
                    key = u("Q",body,system(ptr)+8)
                    if key in keys:
                        unique(metadata,keys[key],entry)
    print(f"{len(metadata)} vehicle info records verified.",flush=True)
    with archive.with_name("levels.rpf").open("rb") as stream:
        for pos, head in pages(stream,*FRAGMENT_RANGE):
            if head[:4]==b"PSIN" and u("I",head,8)==HEADER:
                desc, owners = catalog(stream,pos)
                for key in owners:
                    if key in keys:
                        unique(links,keys[key],len(catalogues))
                catalogues.append(desc)
            if (len(head)<176 or head[:8]!=bytes(8) or not 0x50000000<=u("Q",head,168)<0x50200000
                    or not 0x50000000<=u("Q",head,24)<0x50200000):
                continue
            # Verify the embedded name before reading the much larger graphics data.
            try:
                off = system(u("Q",head,168))
                nxt,_,data = chunk(stream,pos,2**21)
                if len(data)<off+64 and follows(stream,nxt):
                    data += chunk(stream,nxt,2**21)[2]
                key,sep,_ = data[off:off+64].partition(b"\0")
                name = key.decode("ascii").lower()
            except (UnicodeError, ValueError, zlib.error):
                continue
            if sep and name in names:
                entry,_ = resource(stream,pos,True)
                unique(fragments,name,entry)
    print(f"{len(fragments)} fragments, {len(links)} catalogue references.",flush=True)
    if set(metadata)!=set(models) or set(fragments)!=names or len(keys)!=len(models):
        raise ValueError("Incomplete vehicle inventory")
    result = {}
    for key in sorted(models):
        info = metadata[key]
        tiers = [fragments[key+t] for t in TIERS]
        if key in PINS and tuple(item[2] for item in [*tiers,info])!=PINS[key][:4]:
            raise ValueError(f"Existing reference changed for {key}")
        result[key] = [links.get(key),info,*tiers]
    return dict(build=VERSION,catalogues=catalogues,models=result)


def encode(obj):
    lines = ['{"build":"'+VERSION+'","catalogues":'+json.dumps(obj["catalogues"], separators=(",",":"))+',"models":{']
    lines.append(",\n".join(json.dumps(k)+":"+json.dumps(v, separators=(",",":"))
                             for k,v in sorted(obj["models"].items())))
    return ("\n".join(lines)+"\n}}\n").encode("ascii")


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New fingerprint text file (existing files are preserved)")
    args = parser.parse_args()
    title = environment(home(),compile_only=True)["title"]
    reader = LocalGameResources(title)
    reader.verify_title()
    before = reader.snapshot()
    result = discover(reader.archive("packs.rpf"))
    if before!=reader.snapshot():
        raise ValueError("Original game files changed while scanning")
    raw = encode(result)
    with args.output.open("xb") as file:
        file.write(raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__=="__main__":
    main()
