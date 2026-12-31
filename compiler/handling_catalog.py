"""Private build 1.0.2.1 HANDLING_FILE. Keep the donor catalog local."""
import hashlib
import struct
import zlib
from late_vehicle_package import hash32

STOCK = '4d7adac9aba0ed0e68e7f182caefe062a41176b8456ab84312cb376aaef8becd'
STRIDES = {65:208,111:248,93:352,20:48,96:72,63:56,112:40,86:528}


def framed(body):
    frame = len(body) - 20
    if body[frame:frame+8] != b"CHKS\0\0\0\x14" or body[-4:] != b"zppp":
        raise ValueError("unsupported checksum frame")
    struct.pack_into(">II", body, frame + 8, 0, 0)
    h = 0x3fac7125
    for byte in body:
        h = ((h + (byte if byte < 128 else byte - 256)) * 0x401) & 0xffffffff
        h ^= h >> 6
    h = h * 9 & 0xffffffff
    struct.pack_into(">II", body, frame + 8, len(body), (h ^ (h >> 11)) * 0x8001 & 0xffffffff)
    return bytes(body)


def original(path):
    chunks=[]
    with path.open('rb') as f:
        f.seek(473280512)
        for _ in range(59):
            start=f.tell()
            raw=f.read(65536)
            stream=zlib.decompressobj()
            data=stream.decompress(raw,65537)
            if not stream.eof or len(data)>65536:
                raise ValueError('Invalid local handling chunk')
            chunks.append(data)
            f.seek((start+len(raw)-len(stream.unused_data)+15)&~15)
    payload=b''.join(chunks)
    if hashlib.sha256(payload).hexdigest()!=STOCK:
        raise ValueError('Unsupported local handling catalog')
    return payload


def split(payload):
    end=struct.unpack_from('>I',payload,4)[0]
    offset=0x790
    blocks={}
    for i in range(1,121):
        length=struct.unpack_from('<I',payload,12+16*(i-1))[0]
        offset=(offset+15)&~15
        blocks[i]=bytearray(payload[offset:offset+length])
        offset+=length
    if offset!=end or payload[end:end+4]!=b'LSCH':
        raise ValueError('Invalid handling catalog boundaries')
    return blocks


# SDK trial bounds for this donor, not engine-wide limits.
FIELDS = {
    "fSuspensionRaise": (105,156,0.02,0,0.05),
    "fEngineInertia": (93,24,0.165,0.165,1.0),
    "fMass": (65,8,1660,1200,2100),
    "fBrakeForce": (86,180,0.375,0.1875,0.75),
    "fSteeringLock": (86,8,0.725,0.35,0.725),
}


DONOR_DEFAULTS = {
    "schafter3": dict(fMass=2250., fSteeringLock=.725, fBrakeForce=.405),
    "italirsx": dict(fMass=1770., fSteeringLock=.71, fBrakeForce=.515, fEngineInertia=.1),
}


def validate(values,private,*,donor="phoenix"):
    if not isinstance(values,dict) or (values and private is not True):
        raise ValueError("Handling overrides require a private profile")
    for field,value in values.items():
        if field not in FIELDS or type(value) not in (int,float):
            raise ValueError("Unsupported handling property: "+str(field))
        low,high=FIELDS[field][-2:]
        if not low<=value<=high:
            raise ValueError(f"{field} must be between {low} and {high}")
    from donor_profiles import PINS
    if donor not in PINS and values.keys()-{"fMass","fBrakeForce","fSteeringLock","fEngineInertia"}:
        raise ValueError("Unverified handling override for "+donor)
    if donor in DONOR_DEFAULTS:
        unsupported = sorted(set(values) - DONOR_DEFAULTS[donor].keys())
        if unsupported:
            raise ValueError("Unverified handling override for "+donor+": "+", ".join(unsupported))
    return values


def extend(stock,names,overrides=None,*,donors=None,archive=None):
    names=tuple(names)
    overrides=overrides or {}
    if set(overrides).difference(names):
        raise ValueError("Handling profile missing for override")
    if hashlib.sha256(stock).hexdigest()!=STOCK:
        raise ValueError('Unexpected handling catalog version')
    from drive_profiles import sizes,components,SUSPENSION_COUNTS
    from donor_profiles import PINS
    strides=sizes(stock)
    blocks=split(stock)
    refs,root,profiles=blocks[7],blocks[62],blocks[79]
    count=1097
    if struct.unpack_from('<QHH',root)!=(7,count,count) or len(profiles)!=72*count:
        raise ValueError('Unexpected root handling array')
    keys=[struct.unpack_from('<I',profiles,i*72+8)[0] for i in range(count)]
    table=bytearray(refs[:count*8])
    if donors is None:
        donors = dict.fromkeys(names,"phoenix")
    for name in sorted(names):
        profile=donors.get(name)
        if (not isinstance(profile,str) or not profile.isascii() or not profile.isidentifier()
                or keys[:count].count(hash32(profile))!=1):
            raise ValueError(f"Unknown or ambiguous handling identity: {profile}")
        if profile=="deviant" and overrides.get(name):
            raise ValueError("Deviant requires its stock handling settings")
        if profile not in PINS:
            from drive_profiles import require
            require(profile,archive)
        defaults=DONOR_DEFAULTS.get(profile)
        values=validate(overrides.get(name,{}),True,donor=profile)
        donor=keys.index(hash32(profile))*72
        key=hash32(name)
        if not key or key in keys:
            raise ValueError('Handling profile collision: '+name)
        keys.append(key)
        row=profiles[donor:donor+72]
        source=components(blocks,row,strides)
        expected=set(source)
        size=len(expected)
        struct.pack_into('<I',row,8,key)
        n,used,child=struct.unpack_from('<IIQ',row,16)
        if (n,used,child&0xfffff)!=(size,size,7):
            raise ValueError('Unsupported donor handling children')
        struct.pack_into('<Q',row,24,7|(len(refs)<<20))
        for ref in struct.unpack_from(f'<{size}Q',refs,child>>20):
            index,off=ref&0xfffff,ref>>20
            stride=strides[index]
            block=blocks[index]
            if off%stride or len(block)%stride or off+stride>len(block):
                raise ValueError('Invalid handling component extent')
            refs.extend(struct.pack('<Q',index|(len(block)<<20)))
            start=len(block)
            block.extend(block[off:off+stride])
            if index==96:
                axle,axle_count,capacity=struct.unpack_from("<QHH",block,start+8)
                pool=blocks[105]
                src=axle>>20
                span=axle_count*strides[105]
                if (axle&0xfffff!=105 or capacity!=axle_count or axle_count not in SUSPENSION_COUNTS
                        or src%240 or strides[105]!=240 or len(pool)%240 or src+span>len(pool)):
                    raise ValueError("Invalid suspension axle array")
                dest=len(pool)
                pool.extend(pool[src:src+span])
                struct.pack_into("<Q",block,start+8,105|(dest<<20))
                for field,value in values.items():
                    target,offset,default,_,_=FIELDS[field]
                    if target==105:
                        for axle_start in range(dest,dest+span,240):
                            if pool[axle_start+offset:axle_start+offset+4]!=struct.pack("<f",default):
                                raise ValueError("Unexpected axle default for "+field)
                            struct.pack_into("<f",pool,axle_start+offset,value)
            for field,value in values.items():
                target,offset,default,_,_=FIELDS[field]
                if profile not in PINS and index==target:
                    default=struct.unpack_from("<f",source[index],offset)[0]
                if defaults is not None and index == target:
                    default = defaults[field]
                if index==target:
                    if block[start+offset:start+offset+4]!=struct.pack("<f",default):
                        raise ValueError("Unexpected template coefficient for "+field)
                    struct.pack_into("<f",block,start+offset,value)
        if set(x&0xfffff for x in struct.unpack_from(f"<{size}Q",refs,len(refs)-8*size))!=expected:
            raise ValueError("Incomplete handling child set")
        table.extend(struct.pack('<Q',79|(len(profiles)<<20)))
        profiles.extend(row)
    if len(keys)>65534:
        raise ValueError('Handling profile count exceeds native capacity')
    if len(keys)>count:
        struct.pack_into('<QHH',root,0,7|(len(refs)<<20),len(keys),len(keys))
        refs.extend(table)
    out=bytearray(stock[:0x790])
    for i,block in blocks.items():
        struct.pack_into('<I',out,12+(i-1)*16,len(block))
        out.extend(bytes(-len(out)%16))
        out.extend(block)
    struct.pack_into('>I',out,4,len(out))
    out.extend(stock[0x38e6a0:])
    result=framed(out)
    if split(result)!=blocks:
        raise ValueError('Handling catalog readback failed')
    return result
