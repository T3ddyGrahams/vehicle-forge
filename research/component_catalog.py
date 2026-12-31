"""Private add-on component catalog for the measured 1.0.2.1 PSO layout."""
import struct
from dataclasses import dataclass
from hashlib import sha256
import mmh3
from build_startup_mount_fixtures import framed

HEADER,NAMES,LOD,BODY,LISTS,ROOT,REFS = 0x06b510a2,1,0xa73568b2,0x35113883,0x5c,0x70a06c31,7
FLAGS,SHORTS,HASHES,OFFSETS,PARTS,SLOTS = 0x11,0x13,0x4f,0xfa7cf588,0x34,0x101
# Record sizes the linker relies on, checked against the schema stored in each catalog.
RECORDS = {HEADER:56, LOD:24, BODY:176, OFFSETS:28, SLOTS:272}


@dataclass(frozen=True)
class CatalogLayout:
    """Ordered PSO block types. Blocks are addressed by type because optional blocks shift the numbering."""
    types: tuple

    @property
    def start(self):
        return (8+16*len(self.types)+15)&~15

    def index(self, kind):
        return self.types.index(kind)+1


STANDARD = CatalogLayout((HEADER,NAMES,LOD,BODY,0xccc5bbe5,LISTS,ROOT,REFS,FLAGS,SHORTS,HASHES,OFFSETS,PARTS,SLOTS))
COMPACT = CatalogLayout(tuple(t for t in STANDARD.types if t!=0xccc5bbe5))


@dataclass(frozen=True)
class NativeDonorProfile:
    """Measured component contract of one stock donor. Registering a donor still requires verified resources."""
    name: str
    layout: CatalogLayout
    roots: int
    parts: int
    slots: int
    groups: int = 2
    info: tuple = (15,5,9)  # vehicle info: block count, reference block, root block
    grow_directory: bool = False
    source: tuple = None  # levels.rpf offset, stream count, SHA-256; None uses the verified shared prefix


PROFILES = {p.name:p for p in (
    NativeDonorProfile("phoenix",STANDARD,34,22,22),
    NativeDonorProfile("deviant",STANDARD,47,18,17),
    NativeDonorProfile("schafter3",STANDARD,13,135,27,grow_directory=True,
        source=(73902698496,10,"d384f8b494bb19c8c297a758d51f0e8265ac78ab32b92cfce3dccc21d202133b")),
    NativeDonorProfile("italirsx",COMPACT,38,856,20,info=(13,4,8),
        source=(74050953216,6,"8f69360fa21b4e824068da1f5a438c26d424a47aef5dfdc2113bdd62aeaa7613")),
)}


INFO_ROOT, OWNER, DETAIL = 0xd25ffb01, 0xf14244fd, 0xb07176ab
# Measured vehicle-info schemas. Optional name, vertex and material pools can
# shift the owner, reference and root ordinals independently.
_FULL_INFO = (1,0x578f6a03,OWNER,0x21,REFS,DETAIL,0xb5feb11f,0x3d9aef8b,
              INFO_ROOT,0x8b464cf4,0x4a,SHORTS,0x825d57ab,0xf5908771,0xfe88b23d)
_SMALL_INFO = (1,OWNER,0xb5feb11f,0xf5908771,0x8b464cf4,0x3d9aef8b,REFS,0x578f6a03,SHORTS,INFO_ROOT)
INFO_TYPES = frozenset(tuple(t for t in family if t not in optional)
                       for family, options in ((_FULL_INFO, ((),(0x21,0x4a))),
                                               (_FULL_INFO[:5]+(0xb5feb11f,DETAIL)+_FULL_INFO[7:], ((1,SHORTS),)),
                                               (_SMALL_INFO, ((),(1,SHORTS))))
                       for optional in options)
LINKED_TYPES = (OFFSETS,SHORTS,HASHES,LOD,FLAGS,NAMES,NAMES,NAMES,LISTS,PARTS,SLOTS,HEADER,BODY,REFS)
EXTENDED = CatalogLayout(STANDARD.types[:10]+(0x15,)+STANDARD.types[10:])
LINK_LAYOUTS = (STANDARD,COMPACT,EXTENDED)


def info_contract(data, owner):
    """Validate all owner and detail references before changing any ID."""
    from late_vehicle_package import directory, system, u
    blocks = directory(data)
    kinds = tuple(row[0] for row in blocks)
    if kinds not in INFO_TYPES:
        raise ValueError("Unknown native vehicle info tables")
    root, refs = kinds.index(INFO_ROOT)+1, kinds.index(REFS)+1
    _,length,p = blocks[root-1]
    if length!=184 or u("I",data,32)!=root:
        raise ValueError("Invalid vehicle info root")
    count,used,ptr = struct.unpack_from("<IIQ",data,system(p)+40)
    if count!=used or ptr!=refs or blocks[refs-1][1]!=count*8:
        raise ValueError("Invalid vehicle info root references")
    start = system(blocks[refs-1][2])
    ids = set(struct.unpack_from(f"<{count}Q",data,start))
    expected = set()
    for i,(tag,n,p) in enumerate(blocks,1):
        if tag in (OWNER,DETAIL):
            stride = 192 if tag==OWNER else 208
            if n%stride or (tag==OWNER and n not in (192,384)):
                raise ValueError("Incompatible vehicle info records")
            expected.update(i|(off<<20) for off in range(0,n,stride))
    if len(ids)!=count or ids!=expected:
        raise ValueError("Incomplete or repeated vehicle info references")
    _,n,ptr = blocks[kinds.index(OWNER)]
    offsets = tuple(system(ptr)+8+off for off in range(0,n,192))
    owners = tuple(u("Q",data,at) for at in offsets)
    if owners[0]!=identity(owner) or not all(owners) or len(set(owners))!=len(owners):
        raise ValueError("Unrecognized or repeated vehicle info owner")
    return (len(blocks),refs,root), count, offsets


def owner_keys(model, count):
    # A secondary vehicle-info identity (a stock variant, not a component)
    # must not register itself under the donor's original name on unload.
    return (identity(model),) + tuple(identity(f"{model}/owner/{j}") for j in range(1,count))


def measure(catalog, data, name, model, source):
    """Validate a measured contract against the actual, already re-keyed info."""
    from late_vehicle_package import u
    matches = [item for item in LINK_LAYOUTS if len(catalog)>=item.start
               and tuple(u("I",catalog,8+16*i) for i in range(len(item.types)))==item.types]
    if len(matches)!=1:
        raise ValueError("Unknown native catalogue layout")
    layout, = matches
    blocks,_ = _linker_pools(catalog,layout)
    info,roots,fields = info_contract(data,model)
    if tuple(u("Q",data,i) for i in fields)!=owner_keys(model,len(fields)):
        raise ValueError("Unexpected auxiliary vehicle identity")
    rows = blocks[layout.index(BODY)]
    found = [i for i in range(0,len(rows),RECORDS[BODY]) if u("Q",rows,i+8)==identity(name)]
    if len(found)!=1:
        raise ValueError("Missing or repeated native body descriptor")
    at, = found
    parts = u("I",rows,at+112)
    groups,count = struct.unpack_from("<II",rows,at+160)
    if not groups or groups & (groups-1) or not 0<count<=min(parts,groups*16):
        raise ValueError("Invalid native component group count")
    return NativeDonorProfile(name,layout,roots,parts,count,groups,info,
                              u("H",data,78)<info[0]+len(LINKED_TYPES),source), blocks


def source_for(donor):
    if isinstance(donor,str) and donor in PROFILES:
        return PROFILES[donor].source
    from donor_sources import lookup
    source = lookup(donor).catalogue
    if not source:
        raise ValueError("Missing native component catalogue for "+donor)
    return source


def profile(donor):
    if donor not in PROFILES:
        raise ValueError(f"Unknown component donor {donor!r}")
    return PROFILES[donor]


def donor_catalog(donor, archive, fallback):
    """Read bounded, aligned catalog streams from the same title as packs.rpf."""
    import zlib
    source=source_for(donor)
    if source is None:
        return fallback.read_bytes()
    from pathlib import Path
    if not archive:
        raise ValueError(f"Original game archives required for the {donor} component catalog")
    pos,count,digest=source
    result=bytearray()
    with Path(archive).with_name("levels.rpf").open("rb") as stream:
        for _ in range(count):
            stream.seek(pos)
            decoder=zlib.decompressobj()
            chunk=decoder.decompress(stream.read(131072),65537)
            if not decoder.eof or len(chunk)>65536:
                raise ValueError("Invalid component stream for "+donor)
            result.extend(chunk)
            pos=(stream.tell()-len(decoder.unused_data)+15)&~15
    if sha256(result).hexdigest()!=digest:
        raise ValueError("Unexpected component catalog for "+donor)
    return bytes(result)


def identity(s):
    return mmh3.hash64(s.encode("ascii"), signed=False)[0]

def split(data, layout=STANDARD):
    if data[:4]!=b"PSIN" or framed(bytearray(data))!=data:
        raise ValueError("invalid catalog checksum or magic")
    return _linker_pools(data,layout)


def _schema(data, end):
    """Return the serialized schema rows and the offset of their field records."""
    limit=end+struct.unpack_from(">I",data,end+4)[0]
    pos=end+8
    while pos+32<=limit and data[pos+16:pos+24]==b"\xaa"*8:
        pos+=32
    return data[end+8:pos],pos,limit


def _linker_pools(data, layout=STANDARD):
    if layout not in LINK_LAYOUTS:
        raise ValueError("unknown catalog layout")
    if len(data) < layout.start:
        raise ValueError("truncated catalog directory")
    end,=struct.unpack_from(">I",data,4)
    if end<layout.start or end+8>len(data) or data[end:end+4]!=b"LSCH":
        raise ValueError("missing catalog schema")
    schema_size=struct.unpack_from(">I",data,end+4)[0]
    if schema_size<8 or end+schema_size>len(data):
        raise ValueError("truncated catalog schema")
    blocks={}
    pos=layout.start
    for i,expected in enumerate(layout.types,1):
        kind,n,tag=struct.unpack_from("<IIQ",data,8+16*(i-1))
        if tag!=0xaaaaaaaaaaaaaaaa or pos+n>end:
            raise ValueError("unsupported block")
        if kind!=expected:raise ValueError("schema mismatch")
        stride = RECORDS.get(kind, 8 if kind in (REFS, HASHES) else 1)
        if n % stride or (kind == ROOT and n != 56):
            raise ValueError("invalid catalog block size")
        blocks[i]=bytearray(data[pos:pos+n])
        pos=(pos+n+15)&~15
    if pos!=end:raise ValueError("unexpected PSIN extent")
    rows,_,_=_schema(data,end)
    sizes={struct.unpack_from("<I",rows,j)[0]:struct.unpack_from("<H",rows,j+24)[0] for j in range(0,len(rows),32)}
    if len(sizes) * 32 != len(rows):
        raise ValueError("duplicate catalog schema")
    if any(sizes.get(kind)!=size for kind,size in RECORDS.items()):
        raise ValueError("unsupported catalog record size")
    return blocks,end

def _slots(pools, donor, body):
    """Validate the component slot map and return its bytes.

    The map is an array of 272-byte groups: 16 control bytes (0x80 marks an
    empty slot), then 16 entries of 16 bytes holding a key and a part range.
    """
    groups,count,ref=struct.unpack_from("<IIQ",body,160)
    if (groups,count)!=(donor.groups,donor.slots):raise ValueError("unexpected component slots")
    index=donor.layout.index(SLOTS)
    start=ref>>20
    raw=pools[index][start:start+groups*RECORDS[SLOTS]]
    if start % RECORDS[SLOTS] or ref&0xfffff!=index or len(raw)!=groups*RECORDS[SLOTS]:raise ValueError("bad catalog reference")
    keys=[]
    ranges=[]
    for group in range(0,len(raw),RECORDS[SLOTS]):
        for i,control in enumerate(raw[group:group+16]):
            if control==0x80:continue
            if control>0x80:raise ValueError("unsupported component slot state")
            key,_,first,size=struct.unpack_from("<IIHH",raw,group+16+16*i)
            keys.append(key)
            ranges.append((first,size))
    if len(keys)!=count or len(set(keys))!=count:raise ValueError("missing or duplicate component slot")
    end=0
    for first,size in sorted(ranges):
        if first!=end or not size:raise ValueError("component slots do not cover the part list")
        end+=size
    if end!=donor.parts:raise ValueError("component slots do not cover the part list")
    return raw


def _add_model(pools, model, donor):
    if not model.isascii() or not model.isidentifier() or model.lower()!=model:
        raise ValueError("invalid model")
    b=pools
    ix=donor.layout.index
    count,cap,vec=struct.unpack_from("<IIQ",b[ix(ROOT)],40)
    if count!=cap or vec!=ix(REFS) or count*8!=len(b[ix(REFS)]):raise ValueError("unexpected catalog root")
    refs=set(v for v, in struct.iter_unpack("<Q",b[ix(REFS)]))
    expected = {(offset << 20) | ix(kind) for kind in (HEADER, BODY)
                for offset in range(0, len(b[ix(kind)]), RECORDS[kind])}
    if len(refs) != count or refs != expected:
        raise ValueError("invalid catalog root references")
    def clone(kind):
        i,stride=ix(kind),RECORDS[kind]
        matches=[]
        for off in range(0,len(b[i]),stride):
            key,=struct.unpack_from("<Q",b[i],off+8)
            if key==identity(model):raise ValueError("duplicate model")
            if key==identity(donor.name) and (off<<20|i) in refs:matches.append(off)
        if len(matches)!=1:raise ValueError("missing or ambiguous donor "+donor.name)
        off,=matches
        row=b[i][off:off+stride]
        struct.pack_into("<Q",row,8,identity(model))
        return row
    def add(i,row):
        if len(b[i])+len(row)>1<<20:raise ValueError("pool overflow")
        ref=len(b[i])<<20|i
        b[i].extend(row)
        return ref
    header=clone(HEADER)
    body=clone(BODY)
    ref,=struct.unpack_from("<Q",body,24)
    if ref&0xfffff!=ix(LOD):raise ValueError("unexpected LOD descriptor")
    entry=b[ix(LOD)][ref>>20:(ref>>20)+24]
    if len(entry) != RECORDS[LOD] or (ref >> 20) % RECORDS[LOD]:
        raise ValueError("invalid LOD reference")
    c,n,p=struct.unpack_from("<IIQ",entry,8)
    suffixes=("_hi","_mid","")
    names=b[ix(HASHES)]
    if ((c,n,p&0xfffff)!=(3,3,ix(HASHES)) or (p>>20)+24>len(names)
            or struct.unpack_from("<3Q",names,p>>20)!=tuple(identity(donor.name+s) for s in suffixes)):
        raise ValueError("unrecognized fragment sequence")
    added=[identity(model+s) for s in suffixes]
    if len(set(added)) != 3 or set(added).intersection(v for v, in struct.iter_unpack("<Q",names)):raise ValueError("fragment identity collision")
    struct.pack_into("<Q",entry,16,add(ix(HASHES),struct.pack("<3Q",*added)))
    struct.pack_into("<Q",body,24,add(ix(LOD),entry))
    add(ix(REFS),struct.pack("<QQ",add(ix(HEADER),header),add(ix(BODY),body)))
    struct.pack_into("<II",b[ix(ROOT)],40,count+2,count+2)
    return b


def extend_catalog(data, model, donor="phoenix"):
    donor=profile(donor)
    pools,end=split(data,donor.layout)
    b=_add_model(pools,model,donor)
    result=bytearray(data[:donor.layout.start])
    for i,pool in b.items():
        struct.pack_into("<I",result,12+(i-1)*16,len(pool))
        result.extend(pool)
        result.extend(b"p"*(-len(result)%16))
    struct.pack_into(">I",result,4,len(result))
    result.extend(data[end:])
    return bytes(framed(result))

def link_info(resource, catalog, model):
    pools,_=split(catalog)
    return _link_info(resource,catalog,pools,model,profile("phoenix"))


def link_donor_info(resource, catalog, model, donor="phoenix"):
    from provider_inputs import PREFIX
    if isinstance(donor,str) and donor not in PROFILES:
        source=source_for(donor)
        if sha256(catalog).hexdigest()!=source[2]:
            raise ValueError("Unexpected component catalog for "+donor)
        measured,pools=measure(catalog,resource[16:],donor,model,source)
        return _link_info(resource,catalog,_add_model(pools,model,measured),model,measured)
    donor=profile(donor)
    expected=donor.source[2] if donor.source else PREFIX if len(catalog)==458752 else None
    if expected is None:
        pools,_=split(catalog,donor.layout)
    elif sha256(catalog).hexdigest()!=expected:
        raise ValueError("Unexpected component catalog prefix for build 1.0.2.1" if donor.source is None
                         else "Unexpected component catalog for "+donor.name)
    else:
        pools,_=_linker_pools(catalog,donor.layout)
    return _link_info(resource,catalog,_add_model(pools,model,donor),model,donor)


def _link_info(resource, catalog, pools, model, donor):
    roots,parts,layout=donor.roots,donor.parts,donor.layout
    tables,refs_pool,root_pool=donor.info
    from late_vehicle_package import directory,system,u
    data=bytearray(resource[16:])
    table=directory(data)
    if len(table)!=tables or table[refs_pool-1][:2]!=(7,roots*8) or table[root_pool-1][0]!=0xd25ffb01:
        raise ValueError("unexpected vehicle info layout")
    root=system(table[root_pool-1][2])
    if struct.unpack_from("<IIQ",data,root+40)!=(roots,roots,refs_pool):
        raise ValueError("unexpected vehicle info references")
    def append(kind,raw):
        data.extend(bytes(-len(data)%16))
        table.append((kind,len(raw),0x50000000+len(data)))
        data.extend(raw)
        return len(table)
    def take(row,field,kind,n):
        i=layout.index(kind)
        p,=struct.unpack_from("<Q",row,field)
        off=p>>20
        if p&0xfffff!=i or off+n>len(pools[i]):raise ValueError("bad catalog reference")
        return bytearray(pools[i][off:off+n])
    def redirect(row,field,kind,n):
        struct.pack_into("<Q",row,field,append(kind,take(row,field,kind,n)))
    header=pools[layout.index(HEADER)][-RECORDS[HEADER]:]
    body=pools[layout.index(BODY)][-RECORDS[BODY]:]
    if any(u("Q",r,8)!=identity(model) for r in (header,body)):raise ValueError("wrong identity")
    wheel_count=u("I",header,16)
    if not 4<=wheel_count<=12 or any(u("Q",r,off)!=n*0x100000001 for r,off,n in [(header,16,wheel_count),(header,32,4),(body,32,3),(body,48,3),(body,112,parts)]):
        raise ValueError("unsupported component counts")
    if any(body[64:80]+body[128:160]):raise ValueError("unexpected optional fields")
    slots=_slots(pools,donor,body)
    redirect(header,24,OFFSETS,wheel_count*RECORDS[OFFSETS])
    redirect(header,40,SHORTS,8)
    lod=take(body,24,LOD,RECORDS[LOD])
    redirect(lod,16,HASHES,24)
    struct.pack_into("<Q",body,24,append(LOD,lod))
    redirect(body,40,FLAGS,3)
    groups=take(body,56,LISTS,48)
    for j in range(0,48,16):
        redirect(groups,j+8,NAMES,u("I",groups,j))
    struct.pack_into("<Q",body,56,append(LISTS,groups))
    redirect(body,120,PARTS,parts*16)
    struct.pack_into("<Q",body,168,append(SLOTS,slots))
    refs=bytes(data[system(table[refs_pool-1][2]):system(table[refs_pool-1][2])+8*roots])
    refs+=struct.pack("<QQ",append(HEADER,header),append(BODY,body))
    struct.pack_into("<IIQ",data,root+40,roots+2,roots+2,append(7,refs))
    data.extend(bytes(-len(data)%16))
    start=len(data)
    if any(system(p)+n>start for _,n,p in table):
        raise ValueError("directory overlaps pool")
    if donor.grow_directory:struct.pack_into("<H",data,78,len(table))
    data.extend(bytes(16*u("H",data,78)))
    struct.pack_into("<Q",data,56,0x50000000+start)
    if len(table)>u("H",data,78):raise ValueError("directory capacity")
    struct.pack_into("<H",data,76,len(table))
    for i,row in enumerate(table):struct.pack_into("<IIQ",data,start+16*i,*row)
    # PSO LSCH and RSC8 schema rows share the field records. Replace the
    # serialized field markers with section-relative RSC8 pointers.
    rows,pos,end=_schema(catalog,struct.unpack_from(">I",catalog,4)[0])
    rows=bytearray(rows)
    old=system(u("Q",data,40))
    n=u("H",data,72)
    known={u("I",data,old+i*32) for i in range(n)}
    for j in range(0,len(rows),32):
        size=16*u("H",rows,j+30)
        if pos+size>end or u("I",rows,j) in known:raise ValueError("schema conflict")
        struct.pack_into("<Q",rows,j+16,0x50000000+len(data))
        data.extend(catalog[pos:pos+size])
        pos+=size
    if pos!=end:raise ValueError("unaccounted schema fields")
    struct.pack_into("<Q",data,40,0x50000000+len(data))
    struct.pack_into("<H",data,72,n+len(rows)//32)
    data.extend(data[old:old+32*n])
    data.extend(rows)
    data.extend(bytes(-len(data)%65536))
    data[system(u("Q",data,8))+8]=1
    if directory(data)!=table:raise ValueError("directory mismatch")
    # Resolve the serialized references again, including both levels of LOD indirection.
    def follow(ref,kind,size):
        i=ref&0xfffff
        if not 1<=i<=len(table):raise ValueError("invalid component pool")
        tag,n,p=table[i-1]
        if tag!=kind or (ref>>20)+size>n:raise ValueError("component extent")
        return system(p)+(ref>>20)
    vec=follow(u("Q",data,root+48),7,(roots+2)*8)
    body_at=follow(u("Q",data,vec+(roots+1)*8),BODY,RECORDS[BODY])
    lod_at=follow(u("Q",data,body_at+24),LOD,RECORDS[LOD])
    hashes=follow(u("Q",data,lod_at+16),HASHES,24)
    if struct.unpack_from("<3Q",data,hashes)!=tuple(identity(model+s) for s in ("_hi","_mid","")):
        raise ValueError("component LOD identity mismatch")
    return resource[:8]+struct.pack("<I",len(data))+resource[12:16]+data
