"""Private startup component linker for the pinned 1.0.2.1 donor family."""
import struct
from late_vehicle_package import u,system,directory,address,hash32
from component_catalog import identity

class StartupCapacityError(ValueError):
    """The combined metadata does not fit the fixed native allocation."""


WHEEL_HEADER = 0x06b510a2
WHEEL_DATA = 0xfa7cf588


def wheel_records(records):
    """Retain the complete native tyre arrangement including paired tyres."""
    from wheel_topology import from_table
    from_table(records)
    return bytes(records)


def verify_wheel_catalog(body, name, original=None):
    """Read the actual references reached through the model root in a compiled catalog."""
    blocks=directory(body)
    _,root=address(u("I",body,32),blocks,56)
    capacity,count,ref=struct.unpack_from("<IIQ",body,root+40)
    kind,start=address(ref,blocks,capacity*8)
    if kind!=7 or count!=capacity:
        raise ValueError("Invalid vehicle root array")
    headers={i for i,(tag,_,_) in enumerate(blocks,1) if tag==WHEEL_HEADER}
    matches=[]
    for value, in struct.iter_unpack("<Q",memoryview(body)[start:start+count*8]):
        if value & 0xfffff not in headers:
            continue
        _,off=address(value,blocks,56)
        if u("Q",body,off+8)==identity(name):
            matches.append(off)
    if len(matches)!=1:
        raise ValueError("Missing or repeated native wheel header for "+name)
    off=matches[0]
    def data(offset,tag,extent,count):
        cap,n,ptr=struct.unpack_from("<IIQ",body,off+offset)
        actual,at=address(ptr,blocks,extent)
        if (cap,n,actual)!=(count,count,tag):
            raise ValueError("Invalid native wheel header link")
        return body[at:at+extent]
    count=u("I",body,off+16)
    if not 4<=count<=12:
        raise ValueError("Unsupported native wheel mount count")
    records=data(16,WHEEL_DATA,28*count,count)
    aux=data(32,0x13,8,4)
    wheel_records(records)
    if original is not None:
        expected,details,flags=original
        if records!=expected or aux!=details or body[off+48:off+56]!=flags:
            raise ValueError("Native wheel dimensions or options changed")
    return records


def prepare(info,table,name,add,weights_pool,include_wheels=False):
    b=info[16:]
    blocks=directory(b)
    from component_catalog import INFO_TYPES, LINKED_TYPES
    kinds=tuple(k for k,_,_ in blocks)
    base=len(kinds)-len(LINKED_TYPES)
    if base<=0 or kinds[:base] not in INFO_TYPES or kinds[base:]!=LINKED_TYPES:
        raise ValueError("unexpected linked catalog")
    from component_catalog import (OFFSETS, SHORTS, HASHES, LOD, FLAGS, NAMES, LISTS,
                                   PARTS, SLOTS, HEADER, BODY)
    def slot(kind, member=0):
        index=LINKED_TYPES.index(kind)+member
        if LINKED_TYPES[index]!=kind:
            raise ValueError("Unexpected linked component member")
        return base+index+1
    def pool(kind, member=0):
        _,n,p=blocks[slot(kind,member)-1]
        return bytearray(b[system(p):system(p)+n])
    if u("Q",pool(BODY),8)!=identity(name):
        raise ValueError("unexpected linked catalog")
    extra=[(0x3aace08d,weights_pool)]
    def new(tag,data):
        extra.append((tag,data))
        return len(table)+len(extra)
    def typed(i,tag=None):
        return new(i if tag is None else tag,pool(i))
    def link(row,field,value):
        struct.pack_into("<Q",row,field,value)
    lod=pool(LOD)
    link(lod,16,add(61,pool(HASHES)))
    obj=pool(BODY)
    link(obj,24,new(0xa73568b2,lod))
    link(obj,40,add(11,pool(FLAGS)))
    groups=pool(LISTS)
    raw=bytearray()
    for i in range(3):
        link(groups,i*16+8,(len(raw)<<20)|(len(table)+len(extra)+1))
        raw.extend(pool(NAMES,i))
    new(1,raw)
    link(obj,56,add(71,groups))
    link(obj,120,typed(PARTS))
    link(obj,168,typed(SLOTS,0x103))
    refs=[new(0x35113883,obj)]
    wheels=None
    if include_wheels:
        header=pool(HEADER)
        mounts=wheel_records(pool(OFFSETS))
        count=len(mounts)//28
        aux=pool(SHORTS)
        if (len(header)!=56 or len(aux)!=8 or u("Q",header,8)!=identity(name)
                or struct.unpack_from("<IIQIIQ",header,16)!=(count,count,slot(OFFSETS),4,4,slot(SHORTS))):
            raise ValueError("Incompatible linked donor wheel header")
        link(header,24,new(WHEEL_DATA,mounts))
        link(header,40,new(0x13,aux))
        refs.insert(0,new(WHEEL_HEADER,header))
        wheels=(bytes(mounts),bytes(aux),bytes(header[48:56]))
    return refs,extra,wheels

def pool_fits(offset,size,limit):
    # The native relocator resolves the address even for a zero-length pool.
    return 0 <= offset < limit and 0 <= size <= limit-offset


def finish(out,stock,info,extra,pos,tail,end):
    b=info[16:]
    src=system(u("Q",stock,40))
    n=u("H",stock,72)
    schema=bytearray(stock[src:src+32*n])
    dst=(src+15)&~15
    k,size,p=directory(stock)[84]
    if size!=3072 or src+32*n>len(stock):raise ValueError("unexpected pool extent")
    out[dst:dst+size]=stock[system(p):system(p)+size]
    struct.pack_into("<Q",out,end+84*16+8,0x50000000+dst)
    dst+=size
    start=system(u("Q",b,40))
    # Resolve by type identity. The linked resource includes a donor-specific
    # number of pools and schema rows. Preserve the established emission order.
    types=[0xfd51a102,0xf377e8c8,0x35113883,0xa73568b2,0x100,0x101]
    if any(tag==WHEEL_HEADER for tag,_ in extra):
        types.extend((0xf92d846f,WHEEL_HEADER,WHEEL_DATA))
    kinds=[u("I",b,start+j*32) for j in range(u("H",b,72))]
    for expected in types:
        if kinds.count(expected)!=1:
            raise ValueError("Missing or repeated component type")
        j=kinds.index(expected)
        row=bytearray(b[start+j*32:start+(j+1)*32])
        typ=u("I",row,0)
        if typ!=expected:
            raise ValueError("unexpected component type")
        off=system(u("Q",row,16))
        fields=bytearray(b[off:off+16*u("H",row,30)])
        if typ in (0x100,0x101):
            struct.pack_into("<I",row,0,typ+2)
            if typ==0x101:
                if u("I",fields,44)!=0x100:raise ValueError("unexpected map element")
                struct.pack_into("<I",fields,44,0x102)
        # The old schema location also stores pool 85. Put extra field
        # records in the same checked allocation as the new component pools.
        if len(fields)!=16*u("H",row,30):
            raise ValueError("Incomplete component schema")
        if typ==WHEEL_DATA and fields[:16]!=struct.pack("<4I",hash32("wheelBone"),0,0x4a,0):
            raise ValueError("Incompatible native wheelBone schema")
        if dst+len(fields)<=src+32*n:
            at=dst
            dst+=len(fields)
        elif pool_fits(tail,len(fields),len(out)):
            at=tail
            tail+=len(fields)
        else:
            at=pos
            pos+=len(fields)
            if pos>end-16*len(extra):
                raise StartupCapacityError("Not enough space for native component fields")
        out[at:at+len(fields)]=fields
        struct.pack_into("<Q",row,16,0x50000000+at)
        schema.extend(row)
    count=u("H",stock,76)
    new_end=end-16*len(extra)
    out[new_end:new_end+16*count]=out[end:end+16*count]
    struct.pack_into("<Q",out,56,0x50000000+new_end)
    struct.pack_into("<H",out,76,count+len(extra))
    for i,(tag,data) in enumerate(extra,count):
        if pool_fits(tail,len(data),len(out)):
            place=tail
            tail=(tail+len(data)+15)&~15
        else:
            place=pos
            pos=(pos+len(data)+15)&~15
        if not pool_fits(place,len(data),len(out)):
            raise StartupCapacityError(f"Startup component pool {i+1} cannot be relocated in the allocated section")
        struct.pack_into("<IIQ",out,new_end+16*i,tag,len(data),0x50000000+place)
        out[place:place+len(data)]=data
    free = new_end - pos - len(schema)
    if free < 0:
        raise StartupCapacityError(f"Startup catalog overflow by {-free} bytes")
    struct.pack_into("<Q",out,40,0x50000000+pos)
    struct.pack_into("<H",out,72,len(schema)//32)
    out[pos:pos+len(schema)]=schema
    # Alignment and pool placement constrain both areas independently.
    return free, max(0, len(out) - tail)
