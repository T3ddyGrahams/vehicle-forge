"""Private 1.0.2.1 handlinginfo dependency. No stock payload in exported projects."""
import hashlib
import struct
import zlib
from late_vehicle_package import hash32
from donor_profiles import PINS
from drive_profiles import Stream, require, SINGLE, LAYOUTS, original_keys, selected_slot
from late_vehicle_package import directory, system


_REFERENCE = {"phoenix":(190263312,2415),"deviant":(170303504,2406),
              "schafter3":(193450000,2414),"italirsx":(176295952,2418)}


def source(profile, archive=None):
    if isinstance(profile,str) and profile in _REFERENCE:
        return Stream(*_REFERENCE[profile],17840,PINS[profile][4])
    return require(profile,archive).member


def owner_id(name):
    import mmh3
    return mmh3.hash64(name.encode("ascii"), signed=False)[0]


def owner_field(data):
    """The stream owner and the inner handling ID are separate lookups."""
    tables = directory(data)
    if tuple((kind, size) for kind, size, _ in tables) not in LAYOUTS:
        raise ValueError("Unexpected private handling owner layout")
    # Identify the single owner by schema, not by searching for the donor hash.
    return system(tables[1][2]) + 8


def rekey(data, before, after):
    field = owner_field(data)
    if struct.unpack_from("<Q", data, field)[0] != owner_id(before):
        raise ValueError("Incorrect private handling owner for " + before)
    target = owner_id(after)
    if not target or target == owner_id(before):
        raise ValueError("Reserved handling owner")
    struct.pack_into("<Q", data, field, target)


def for_startup(resource, expected, model, profile, *, legacy):
    """Upgrade an exact owner-only predecessor without changing any installed file."""
    if resource == expected:
        return expected
    if legacy and len(resource) == len(expected):
        old = bytearray(expected[16:])
        rekey(old, model, profile)
        if resource == expected[:16] + old:
            return expected
    raise ValueError("Incompatible private handling dependency: " + model + ". Compile and install again.")


def session_current(provider, names):
    """Don't reuse a once-valid provider with a shared handling owner."""
    for name in names:
        if not name or not name.isascii() or not name.replace("_", "").isalnum():
            return False
        path = provider/"sdk_addons"/(name+"_handlinginfo.zmt")
        try:
            if not 96 <= path.stat().st_size <= 65536:
                return False
            body = path.read_bytes()[16:]
            if struct.unpack_from("<Q", body, owner_field(body))[0] != owner_id(name):
                return False
        except (OSError, ValueError, struct.error):
            return False
    return True


def _read(archive, profile):
    member=source(profile,archive)
    with archive.open("rb") as stream:
        stream.seek(member.offset)
        obj=zlib.decompressobj()
        try:
            data=bytearray(obj.decompress(stream.read(member.stored),member.size+1))
        except zlib.error as exc:
            raise ValueError("Invalid local handling resource") from exc
    if not obj.eof or obj.unused_data or len(data)!=member.size or hashlib.sha256(data).hexdigest()!=member.sha256:
        raise ValueError("Unsupported local donor handlinginfo resource")
    return data


def linked_keys(archive, profile):
    """Only keys actually linked from this authenticated vehicle may be remapped."""
    from drive_profiles import entries
    if archive is None:
        from title_data import current_archive
        archive=current_archive()
    data=_read(archive,profile)
    if struct.unpack_from("<Q",data,owner_field(data))[0] != owner_id(profile):
        raise ValueError("Unknown handling source owner")
    selected_slot(data,hash32(profile))
    return frozenset(entries(data))


def clone(archive, model, profile="phoenix"):
    data=_read(archive,profile)
    key=hash32(model)
    if not key or key==hash32(profile) or key in original_keys().values():
        raise ValueError("Reserved handling ID")
    start=system(directory(data)[0][2])
    if start!=96+SINGLE[2][1]:
        # A secondary key can belong to an existing stock profile. Keep the
        # exact linked payload and offsets, but publish only our active key.
        slot=selected_slot(data,hash32(profile))
        struct.pack_into("<I",data,owner_field(data)+12,1)
    else:
        slot=start+528*((hash32(profile)>>7)&1)+16
    rekey(data, profile, model)
    entry=data[slot:slot+32]
    if struct.unpack_from("<I",entry)[0]!=hash32(profile):
        raise ValueError("Unexpected donor handling ID")
    data[start:start+1056]=(bytes([128])*16+bytes(512))*2
    group=start+528*((key>>7)&1)
    data[group]=key&127
    struct.pack_into("<I",entry,0,key)
    data[group+16:group+48]=entry
    return struct.pack("<4s4BII",b"RSC8",3,31,0,0,len(data),3)+data



def inspect_private(resource, model, profile="phoenix", *, archive=None, allow_legacy=False):
    """Prove an identity-only clone still has every donor link and secondary byte."""
    key=hash32(model)
    if not key or key==hash32(profile) or key in original_keys().values():
        raise ValueError("Reserved handling ID")
    data=bytearray(resource[16:])
    member=source(profile,archive)
    if len(data)!=member.size or resource[:16]!=struct.pack("<4s4BII",b"RSC8",3,31,0,0,len(data),3):
        raise ValueError("Invalid handling resource envelope")
    if tuple((kind,n) for kind,n,_ in directory(data)) != SINGLE:
        selected_slot(data,key,private=True)
        if archive is None:
            from title_data import current_archive
            archive=current_archive()
        if resource!=clone(archive,model,profile):
            raise ValueError("Handling clone differs from the verified multi-entry donor data")
        return key
    kind,length,ref=struct.unpack_from("<IIQ",data,16224)
    if (kind,length,ref)!=(0x101,1056,0x50000000+14976):
        raise ValueError("Unexpected handling map descriptor")
    start=ref-0x50000000
    group=start+528*((key>>7)&1)
    if data[group]!=key&127 or struct.unpack_from("<I",data,group+16)[0]!=key:
        raise ValueError("Incorrect handling map bucket, control or key")
    entry=data[group+16:group+48]
    data[group]=128
    data[group+16:group+48]=bytes(32)
    if data[start:start+1056]!=(bytes([128])*16+bytes(512))*2:
        raise ValueError("Unexpected additional handling entry")
    donor=hash32(profile)
    slot=start+528*((donor>>7)&1)
    data[slot]=donor&127
    struct.pack_into("<I",entry,0,donor)
    data[slot+16:slot+48]=entry
    if not (allow_legacy and struct.unpack_from("<Q",data,owner_field(data))[0]==owner_id(profile)):
        rekey(data, model, profile)
    if hashlib.sha256(data).hexdigest()!=member.sha256:
        raise ValueError("Handling clone differs from the verified linked donor data")
    return key


def binding(body, model_id):
    from late_vehicle_package import directory, address, model, u
    blocks=directory(body)
    at,_=model(body,blocks,model_id)
    _,deps=address(u("Q",body,at+72),blocks,12)
    return at+172,deps+8


def validate_presets(body,model_id):
    import mmh3
    from late_vehicle_package import directory,system,u
    tables=directory(body)
    ident=mmh3.hash64(model_id.encode(),signed=False)[0]
    def rows(kind,size):
        for schema,length,pointer in tables:
            if schema!=kind:continue
            if length%size:raise ValueError("Invalid preset pool")
            start=system(pointer)
            yield from range(start,start+length,size)
    groups=[u("I",body,i+8) for i in rows(0x78814510,208) if u("Q",body,i+24)==ident]
    if len(groups)!=1:raise ValueError("Missing or ambiguous private preset family")
    expected=hash32(model_id)
    for kind,size,parent,field in ((0x51019114,144,16,20),(0xfc1c7000,240,12,16)):
        found=[i for i in rows(kind,size) if u("I",body,i+parent)==groups[0]]
        if not found or any(u("I",body,i+field)!=expected for i in found):
            raise ValueError("Private handling preset mismatch: "+model_id)


def validate_binding(body, model_id, private):
    from late_vehicle_package import u
    field,resource=binding(body,model_id)
    if private:
        expected=(hash32(model_id),hash32(model_id+"_handlinginfo"))
    else:
        expected=(hash32("phoenix"),hash32("phoenix/handlinginfo"))
    if (u("I",body,field),u("I",body,resource))!=expected:
        raise ValueError("Handling definition and streaming dependency disagree for "+model_id)
    return field,resource
