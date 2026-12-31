"""Local title 1.0.2.1 engine metadata. No waveform or bank processing."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import struct
import zlib

import mmh3
import numpy as np

from drive_profiles import ROAD
from metadata_control import hash32
from late_vehicle_package import u
import title_data


# One contiguous clear metadata stream in the supported build. Do not
# scan other content. Any change to its decompressed bytes is unsupported.
START = 622592
SIZE = 19947076
DIGEST = "4be33648f35b01a16078319e5d39a129c1c868fe2d95bed22282d814a250b143"
DATA = 8
VEHICLE = 9
PROFILE_SIZE = 108
TABLE = 0x7fffffff


def stock(path):
    path, stamp = title_data.stamp(path)
    if path.name.casefold() != "audio.rpf":
        raise ValueError("Select the original audio archive")
    output = bytearray()
    with path.open('rb') as stream:
        while len(output) < SIZE:
            if not output:
                stream.seek(START)
            block = stream.read(65536+1024)
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(block, 65537)
            except zlib.error as exc:
                raise ValueError("Unsupported vehicle audio metadata") from exc
            if len(raw) != min(65536, SIZE-len(output)) or not decoder.eof:
                raise ValueError("Incomplete vehicle audio metadata")
            output.extend(raw)
            stream.seek((stream.tell()-len(decoder.unused_data)+15) & ~15)
    if title_data.stamp(path)[1] != stamp or hashlib.sha256(output).hexdigest() != DIGEST:
        raise ValueError("Unsupported or changed vehicle audio metadata")
    return bytes(output)


def h64(name):
    return mmh3.hash64(name.encode("ascii"), signed=False)[0]


def check(value, context):
    if not value:
        raise ValueError("Invalid vehicle audio " + context)


def table(b, start, count, bits):
    dtype = np.dtype([("name", "<u%d" % (bits//8)), ("offset", "<u4")])
    check(start >= 0 and 0 <= count <= (len(b)-start)//dtype.itemsize, "index")
    return np.frombuffer(b,dtype,count,start)


def words(b, start, stride=1):
    check(0<=start<=len(b)-4, "reference size")
    count = u("I", b, start)
    check(count <= (len(b)-start-4)//(4*stride), "footer")
    return np.frombuffer(b, '<u4', count*stride, start+4)


class Bank:
    def __init__(self, data):
        check(16 <= len(data) <= SIZE + 4*1024**2 and u("I",data,0) == 581, "version")
        self.raw = data
        self.end = DATA + u("I",data,4)
        check(self.end < len(data)-16, "body")
        self.header = self.end + 4 + u("I",data,self.end)
        check(self.header < len(data)-16 and data[self.header:self.header+8] == struct.pack('<II',4,0),"header")
        self.n = u("I",data,self.header+8)
        check(0 < self.n <= 120000, "record count")
        self.outer32 = table(data, self.header+12, self.n, 32)
        second = self.header + 12 + self.outer32.nbytes
        check(second < len(data)-4 and u("I",data,second)==self.n,"index count")
        self.outer64 = table(data, second+4, self.n, 64)
        self.footer = second+4+self.outer64.nbytes
        check(data[self.footer:self.footer+8]==bytes(8),"reference header")
        self.events = words(data, self.footer+8)
        pointers = self.footer+12+self.events.nbytes
        self.keys = words(data, pointers, 2)
        self.refs = words(data, pointers+4+self.keys.nbytes)
        check(pointers+8+self.keys.nbytes+self.refs.nbytes==len(data),"trailing records")
        ordered = np.sort(self.outer32['offset'])
        check(np.array_equal(ordered,np.sort(self.outer64['offset'])) and
              np.all(ordered[1:]>ordered[:-1]) and int(ordered[-1])+DATA+4<=self.end,"ownership")
        starts = np.frombuffer(data,"<u4",(self.end-DATA)//4,DATA)
        check(all(len(rows) and rows[-1]<self.end and np.all(rows[1:]>=rows[:-1])
                  for rows in (self.refs,self.events)), "reference offsets")
        # Discover both vehicle indices through the actual referenced type.
        vehicle_offsets = ordered[(ordered%4==0) & (starts[ordered//4]==VEHICLE)]
        candidates = {}
        for o in ordered[(ordered%4==0) & (starts[ordered//4]==TABLE)]:
            k = DATA+int(o)
            count = u("I",data,k+4)
            if count!=len(vehicle_offsets):
                continue
            for bits in (32,64):
                group = table(data,k+8,count,bits)
                if np.array_equal(np.sort(group['offset']),vehicle_offsets):
                    check(bits not in candidates,"ambiguous vehicle index")
                    candidates[bits] = (k,group)
        check(set(candidates)=={32,64}, "vehicle indexes")
        self.pos32,self.inner32 = candidates[32]
        self.pos64,self.inner64 = candidates[64]
        check(self.pos32+16+self.inner32.nbytes==self.pos64, "vehicle index adjacency")
        for a,b in [(self.outer32,self.inner32),(self.outer64,self.inner64)]:
            check(np.all(b['name'][1:]>b['name'][:-1]), "vehicle key order")
            low = a['name'] & 255
            check(np.all((low[1:]>low[:-1])|((low[1:]==low[:-1])&(a['name'][1:]>a['name'][:-1]))),"key order")
            matches = a[np.isin(a['offset'],vehicle_offsets)]
            check(np.array_equal(np.sort(matches),b), "vehicle index mismatch")
        self.map32 = {int(k):int(v) for k,v in self.inner32}
        self.map64 = {int(k):int(v) for k,v in self.inner64}
        sizes = np.diff(np.append(ordered,self.end-DATA))
        check(np.all(sizes[np.searchsorted(ordered,vehicle_offsets)]==PROFILE_SIZE),"vehicle record size")
        for h,o in self.map32.items():
            check(u("I",data,DATA+o+8)==h,"record identity")

    def get(self, name):
        p = self.map32.get(hash32(name))
        return p if p is not None and self.map64.get(h64(name))==p else None


def mapping32(name):
    check(isinstance(name,str) and re.fullmatch(r"[a-z][a-z0-9_]{1,47}",name), "owner")
    return hash32(name)


def _merged(rows, copies, bits, adjust=None):
    original=rows.copy()
    if adjust is not None:
        p = original["offset"]
        adjust(p)
    new = np.array([(keys[bits], location) for keys,location in copies],dtype=rows.dtype)
    result=np.concatenate((original, new))
    indexes=result["name"]
    check(len(np.unique(indexes))==len(result),"duplicate identity")
    order=np.lexsort((indexes,indexes&255)) if adjust is not None else np.argsort(indexes)
    return struct.pack("<I",len(result))+result[order].tobytes()


def _references(ids, transfers):
    extra=[]
    for src,dst,length in transfers:
        lo,hi=np.searchsorted(ids,[src,src+length])
        extra.extend((ids[lo:hi]-src+dst).tolist())
    check(not extra or int(ids[-1])<min(extra),"independent records")
    return struct.pack("<I",len(ids)+len(extra))+ids.tobytes()+np.asarray(extra,dtype="<u4").tobytes()


# Selectors in the digest-checked 581 catalogue. Use the same disabled slot
# the title uses for combustion-only, electric-only and unboosted powertrains.
# The shared transmission, tyres, impacts, horns, doors and radio stay intact.
SELECTORS = 168
ENGINE_FIELDS = {hash32(key): kinds for key,kinds in (
    ("engine", (139,)), ("electricengine", (278,)), ("intake", (92,)),
    ("turbo", (90,174)), ("supercharger", (91,)),
)}
SYNTH_FILE = "engines.bin"


def _selector_name(model, donor):
    # Length prefix disambiguates names that themselves contain separators.
    return f"vf_engine_{len(model)}_{model}_{donor}"


def _voice(value):
    if isinstance(value,dict):
        check(set(value)=={"voice","synthesis"} and type(value["synthesis"]) is int
              and value["synthesis"]==1, "synthesis version")
        value=value["voice"]
    check(isinstance(value,str),"profile name")
    return value


class _Selectors:
    """Discover the title's shared selector index and its own inactive routes."""
    def __init__(self, bank, usable):
        self.b=bank
        self.links=bank.keys.reshape(-1,2)
        self.by_id=dict(zip(map(int,bank.outer32["name"]),map(int,bank.outer32["offset"])))
        offsets=np.sort(bank.outer32["offset"])
        kinds=np.frombuffer(bank.raw,"<u4",(bank.end-DATA)//4,DATA)[offsets//4]
        owners=offsets[(offsets%4==0) & (kinds==SELECTORS)]
        indexes=[]
        for start in offsets[(offsets%4==0) & (kinds==TABLE)]:
            k=DATA+int(start)
            if u("I",bank.raw,k+4)!=len(owners):
                continue
            group=table(bank.raw,k+8,len(owners),32)
            if np.array_equal(np.sort(group["offset"]),owners):
                indexes.append((k,group))
        check(len(indexes)==1,"selector index")
        self.start,self.index=indexes[0]
        self.end=self.start+8+self.index.nbytes
        check(self.end<bank.pos32 and self.start>max(int(bank.events[-1]),int(bank.refs[-1])),
              "selector location")
        check(np.array_equal(np.sort(bank.outer32[np.isin(bank.outer32["offset"],owners)]), self.index),
              "selector ownership")
        self.length=dict(zip(map(int,offsets),map(int,np.diff(np.append(offsets,bank.end-DATA)))))
        self.templates={}
        off=set()
        found=set()
        for donor in usable:
            source=bank.get(donor)
            check(source is not None, "selector source")
            start=self.reference(u("I",bank.raw,DATA+source+12))
            kind,count=struct.unpack_from("<II",bank.raw,start)
            check(kind==SELECTORS and 8+count*8==self.length[start-DATA],"selector record")
            payload=bank.raw[start:start+8+8*count]
            pairs=tuple(struct.iter_unpack("<II",payload[8:]))
            check(len(dict(pairs))==count and ENGINE_FIELDS.keys()<=dict(pairs).keys(), "selector fields")
            for field,value in pairs:
                if field not in ENGINE_FIELDS or value==0xffffffff:
                    continue
                route=u("I",bank.raw,self.reference(value))
                if route==0:
                    off.add(value)
                    found.add(field)
                else:
                    check(route in ENGINE_FIELDS[field], "unexpected engine route")
            self.templates[donor]=(start,payload)
        check(len(off)==1 and found==ENGINE_FIELDS.keys(),"inactive engine route")
        self.off=off.pop()

    def reference(self, value):
        check(value<len(self.links),"selector link")
        key,domain=map(int,self.links[value])
        check(domain==1 and key in self.by_id,"selector target")
        return DATA+self.by_id[key]

    def isolated(self, donor):
        start,template=self.templates[donor]
        clone=bytearray(template)
        for i,(field,v) in enumerate(struct.iter_unpack("<II",template[8:])):
            if field in ENGINE_FIELDS and v!=0xffffffff:
                struct.pack_into("<I",clone,12+8*i,self.off)
        return start,clone


def session(rows, *, enabled=False, archive=None):
    """Only a verified host can request isolated motor slots. Keep an
    unqualified default donor on the game's normal route. Never silently
    replace an explicitly chosen native sound.
    """
    from engine_sound.settings import installed_recipe
    result, seen = {}, set()
    available = None
    for row in rows:
        model = row["modelId"]
        check(model not in seen, "duplicate owner")
        seen.add(model)
        selected = row.get("nativeAudio")
        if selected is not None:
            mapping32(selected)
        if enabled and installed_recipe(row) is not None:
            voice = selected if selected is not None else row.get("donor")
            mapping32(voice)
            if archive is not None:
                if available is None:
                    try:
                        available = catalogue(Path(archive))
                    except (OSError, ValueError):
                        # The normal default needs no replacement audio bank.
                        # Explicit overrides still undergo the regular checks.
                        available = {}
                if voice not in available:
                    check(selected is None, "profile")
                    continue
            selected = {"voice": voice, "synthesis": 1}
        if selected is not None:
            result[model] = selected
    return result


def synthesis_data(rows, voices, *, archive=None):
    requested = {k for k, v in voices.items() if isinstance(v, dict)}
    if not requested:
        return None
    from engine_sound.stream import encode
    rows = list(rows)
    # Validate selected owners even when only a subset of the recipes was
    # routable. The launcher passes the same verified archive to both calls.
    expected = session(rows, enabled=True, archive=archive)
    if archive is None:
        expected = {k: v for k, v in expected.items() if not isinstance(v, dict) or k in requested}
    check(voices == expected, "playback selection")
    return encode(row for row in rows if row["modelId"] in requested)


def build(payload, requests, profiles):
    """Clone individual engine metadata for local, independent vehicles."""
    if not requests:
        return payload
    check(hashlib.sha256(payload).hexdigest()==DIGEST, "source")
    b=Bank(payload)
    check(isinstance(requests,dict) and len(requests)<=512,"profile count")
    check(all(isinstance(key,str) for key in requests), "names")
    isolated={name for name,value in requests.items() if isinstance(value,dict)}
    routing=_Selectors(b,profiles) if isolated else None
    insert=routing.start if routing else b.pos32
    entries=[]
    selectors=[]
    links=bytearray()
    records=bytearray()
    remap=[]
    for name in sorted(requests):
        donor=_voice(requests[name])
        h=mapping32(name)
        check(donor in profiles and name not in profiles,"profile")
        original=b.get(donor)
        check(original is not None, "profile name")
        src=DATA+original
        clone=bytearray(payload[src:src+PROFILE_SIZE])
        struct.pack_into("<I",clone,8,h)
        if name in isolated:
            label=_selector_name(name,donor)
            key=hash32(label)
            check(key not in routing.by_id and not np.any(
                (routing.links[:,0]==key) & (routing.links[:,1]==1)), "private selector collision")
            struct.pack_into("<I",clone,12,(b.keys.nbytes+len(links))//8)
            links.extend(struct.pack("<II",key,1))
            old,route=routing.isolated(donor)
            pos=insert+len(records)
            selectors.append(({32:key,64:h64(label)},pos-DATA))
            remap.append((old,pos,len(route)))
            records.extend(route)
        pos=insert+len(records)
        entries.append(({32:h,64:h64(name)},pos-DATA))
        remap.append((src,pos,PROFILE_SIZE))
        records.extend(clone)
    # Offsets are relative to DATA. Unrelated records after the tables move
    # with them. No original event or reference targets this index tail.
    check(max(int(b.refs[-1]),int(b.events[-1]))<insert, "reference range")
    def adjust(pos):
        offsets=pos+DATA
        pos[offsets>=insert]+=len(records)
        if routing:
            pos[offsets>=routing.end]+=8*len(selectors)
        pos[offsets>=b.pos64]+=8*len(requests)
        pos[offsets>=b.pos64+8+b.inner64.nbytes]+=12*len(requests)
    result = bytearray(payload[:insert])
    result.extend(records)
    if routing:
        result.extend(struct.pack("<I",TABLE))
        result.extend(_merged(routing.index,selectors,32))
        result.extend(payload[routing.end:b.pos32])
    for k,table0,width in ((b.pos32,b.inner32,32),(b.pos64,b.inner64,64)):
        result.extend(struct.pack('<I',TABLE))
        result.extend(_merged(table0,entries,width))
        if width==32:
            result.extend(payload[b.pos32+8+b.inner32.nbytes:b.pos64])
    result.extend(payload[b.pos64+8+b.inner64.nbytes:b.end])
    struct.pack_into('<I',result,4,len(result)-DATA)
    result.extend(payload[b.end:b.header+8])
    result.extend(_merged(b.outer32,entries+selectors,32,adjust))
    result.extend(_merged(b.outer64,entries+selectors,64,adjust))
    result.extend(payload[b.footer:b.footer+8])
    result.extend(_references(b.events,remap))
    result.extend(struct.pack('<I',(b.keys.nbytes+len(links))//8)+b.keys.tobytes()+links)
    result.extend(_references(b.refs,remap))
    out=Bank(result)
    check(out.n==b.n+len(requests)+len(selectors) and result[8:insert]==payload[8:insert], "original records")
    check(all(out.map32.get(k)==v for k,v in b.map32.items()) and
          all(out.map64.get(k)==v for k,v in b.map64.items()),"stock identity")
    verified=_Selectors(out,profiles) if routing else None
    for name in requests:
        p=out.get(name)
        donor=_voice(requests[name])
        q=b.get(donor)
        start=16 if name in isolated else 12
        check(p is not None and result[p+DATA+start:p+DATA+PROFILE_SIZE]==payload[q+DATA+start:q+DATA+PROFILE_SIZE],
              "private record")
        if name in isolated:
            at=verified.reference(u("I",result,DATA+p+12))
            _,route=routing.isolated(donor)
            check(result[at:at+len(route)]==route, "private selector")
    return bytes(result)


NAME="audio/config/game.dat581.rel"


def profiles(bank,archive):
    models=title_data.vehicles(archive)
    return frozenset(name for name,(_,d) in models.items() if u("I",d,568) in ROAD and bank.get(name) is not None)


def compile_audio(archive, choices):
    if not choices:
        return None
    original=stock(archive.with_name("audio.rpf"))
    return build(original,choices,profiles(Bank(original),archive))


def installed(path, owners):
    # Derive private ownership from the actual records, independent of receipts.
    check(SIZE < path.stat().st_size <= SIZE+4*1024**2, "mount size")
    raw=path.read_bytes()
    check(len(raw)==path.stat().st_size,"mount size change")
    target=Bank(raw)
    archive=title_data.current_archive()
    source=stock(archive.with_name("audio.rpf"))
    base=Bank(source)
    usable=profiles(base,archive)
    def signature(bank, name):
        start=DATA+bank.get(name)
        return bank.raw[start+12:start+PROFILE_SIZE]
    names={signature(base,k):k for k in sorted(usable)}
    matches={}
    for owner in owners:
        if target.get(owner) is not None and base.get(owner) is None:
            row=signature(target,owner)
            voice=names.get(row)
            if voice is None:
                # A synthesized record references its own named selector.
                # It is accepted only if the entire image reconstructs exactly.
                ref=u("I",row,0)
                check(len(base.keys)//2<=ref<len(target.keys)//2, "private selector index")
                key,kind=map(int,target.keys[2*ref:2*ref+2])
                choices=[donor for donor in usable if hash32(_selector_name(owner,donor))==key]
                check(kind==1 and len(choices)==1,"private selector identity")
                voice={"voice":choices[0],"synthesis":1}
            matches[owner]=voice
    check(matches and None not in matches.values() and raw==build(source,matches,usable), "mount content")
    return matches

@dataclass(frozen=True)
class Voice:
    """A road vehicle with an independently identified native voice."""
    name: str
    category: int
    layers: tuple
    # The associated stock drive is optional. Its absence must not disqualify a voice.
    drive: object = None
    routes: tuple = ()

    def affinity(self, other):
        # Compare references within one verified catalogue. Shared defaults
        # and empty values convey no acoustic evidence.
        if not self.layers or not getattr(other,"layers",None):
            return None
        a, b = set(self.layers), set(other.layers)
        return len(a & b)/len(a | b)


def _layers(bank, voices):
    by_key=dict(zip(map(int, bank.outer32["name"]),map(int,bank.outer32["offset"])))
    ids=bank.keys.reshape(-1,2)
    result = {}
    endpoints = sorted(by_key.values())+[bank.end-DATA]
    lengths=dict(zip(endpoints,np.diff(endpoints)))
    for name in voices:
        record=DATA+bank.get(name)
        link = u('I',bank.raw,record+12)
        check(link<len(ids), "voice link")
        ref=by_key.get(int(ids[link,0]))
        check(ref is not None, "voice owner")
        at = DATA+ref
        kind,n=struct.unpack_from("<II",bank.raw,at)
        check(kind==168 and 8+n*8==lengths[ref],"voice table")
        pairs=tuple(struct.iter_unpack("<II",bank.raw[at+8:at+8+n*8]))
        check(len(dict(pairs))==n,"voice fields")
        result[name]=tuple((k,v) for k,v in pairs if v<len(ids))
    common=set.intersection(*(set(r) for r in result.values())) if result else set()
    return {k:tuple(sorted(set(r)-common)) for k,r in result.items()}


@lru_cache(maxsize=2)
def _voices(archive, stamp, audio, audio_stamp):
    bank=Bank(stock(audio))
    layout=title_data.vehicles(archive)
    keys=profiles(bank,archive)
    layers=_layers(bank,keys)
    # Reuse the validated selector links. A turbo *effect* is not proof of
    # a turbocharged engine. No new fields enter the compiled sound request.
    lookup=_Selectors(bank,keys)
    effects={hash32(key):key for key in ("engine","electricengine","intake","turbo","supercharger")}
    def routes(name):
        _,record=lookup.templates[name]
        return tuple(sorted(effects[k] for k,v in struct.iter_unpack("<II",record[8:])
                            if k in effects and v not in (0xffffffff,lookup.off)))
    if title_data.stamp(archive)[1]!=stamp or title_data.stamp(audio)[1]!=audio_stamp:
        raise ValueError("Original files changed during audio discovery")
    return tuple(Voice(k,u('I',layout[k][1],568),layers[k],routes=routes(k)) for k in sorted(keys))


def catalogue(archive=None):
    if archive is None:
        archive=title_data.current_archive()
    try:
        data=_voices(*title_data.stamp(archive),*title_data.stamp(archive.with_name("audio.rpf")))
    except OSError as exc:
        raise ValueError("Select the original game folder with audio.rpf or choose default sound.") from exc
    return {v.name:v for v in data}


def choice(row, *, manifest=False, archive=None, verify=False):
    if manifest and "engineSound" in row:
        from engine_sound.settings import installed_recipe
        installed_recipe(row)
    key="nativeAudio" if manifest else "native_audio"
    if key not in row:
        return None
    voice=row[key]
    mapping32(voice)
    if verify and voice not in catalogue(archive):
        raise ValueError("Unavailable engine sound. Choose a verified local profile or default sound.")
    return voice
