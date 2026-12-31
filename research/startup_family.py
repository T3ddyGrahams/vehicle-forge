"""Private build 1.0.2.1 merged vehicle metadata. No runtime registry writes."""
import hashlib
import struct
from wheel_parts import WHEEL_GROUPS, wheel_choices, verified_parts, separable
import mmh3
from late_vehicle_package import directory, address, model, hash32, u, system, BASE_SHA

# 1.0.2.1 e59aa857.vehicleClass, enum 320e22c4. Only verified symbols.
VEHICLE_CLASSES = dict(COMPACT=0, SEDAN=1, SUV=2, COUPE=3, MUSCLE=4,
                       SPORT_CLASSIC=5, SPORT=6, SUPER=7, EMERGENCY=18)

def apply_class(stock, definition, choice):
    if choice is None:
        return
    if choice not in VEHICLE_CLASSES:
        raise ValueError(f"Unknown native vehicle class: {choice}")
    start = system(u("Q", stock, 48))
    row = next(r for r in range(start, start + 24*u("H", stock, 74), 24)
               if u("I", stock, r) == 0x320e22c4)
    code = VEHICLE_CLASSES[choice]
    item = system(u("Q", stock, row+8)) + 16*code
    if u("I", stock, item) != code or u("I", stock, item+8) != hash32("VC_"+choice):
        raise ValueError("Incompatible vehicle class schema")
    definition[568] = code

# Verified model field plateType (type 0x62, enum 0xacaf8d56).
PLATE_POLICY = 2
# Live visual assembly group with the native plate shader flag 0x200.
PLATE_GROUP = 0xa239ac32


def detach_roof_animation(stock, table, definition):
    """The replacement body has no graph for the donor's convertible roof.

    The native window selector reserves a scarce roof controller even
    without its drawable. Match the fixed-roof representation in this
    schema. Normal window motion, glass, door joints and LODs are separate.
    """
    empty = hash32("null")
    dictionary, clip = struct.unpack_from("<II", definition, 196)
    ref, size, capacity = struct.unpack_from("<QHH", definition, 208)
    if (dictionary, clip, ref, size, capacity) == (empty, empty, 0, 0, 0):
        return
    fields = (
        (hash32("animConvRoofDictName"), 196, 0x4a, 0),
        (hash32("animConvRoofName"), 200, 0x4a, 0),
        (0x100, 0, 0x62, 0x14b10183),
        (hash32("animConvRoofWindowsAffected"), 208, 0x1d0052, 0),
    )
    descriptor = b"".join(struct.pack("<4I", *row) for row in fields)
    if stock.count(descriptor) != 1:
        raise ValueError("Incompatible convertible roof schema")
    if not ref or not size or size != capacity or dictionary in (empty, 0) or clip in (empty, 0):
        raise ValueError("Inconsistent donor roof animation")
    kind, _ = address(ref, table, size * 4)
    if kind != 0x101:
        raise ValueError("Unexpected convertible roof window list")
    struct.pack_into("<II", definition, 196, empty, empty)
    struct.pack_into("<QHH", definition, 208, 0, 0, 0)


def disable_native_plate(stock, definition):
    descriptor = struct.pack("<4I",hash32("plateType"),564,0x62,0xacaf8d56)
    if stock.count(descriptor)!=1:
        raise ValueError("Incompatible model plate type schema")
    start = system(u("Q",stock,48))
    row, = [r for r in range(start,start+24*u("H",stock,74),24)
            if u("I",stock,r)==0xacaf8d56]
    if u("H",stock,row+16)!=4:
        raise ValueError("Unexpected native plate type enum")
    item = system(u("Q",stock,row+8))+16*3
    if u("I",stock,item)!=3 or u("I",stock,item+8)!=hash32("VPT_NONE"):
        raise ValueError("Missing native no-plate enum")
    if u("I",definition,564) not in range(4):
        raise ValueError("Unknown donor plate type")
    struct.pack_into("<I",definition,564,3)



def component_choices(stock, table):
    """Collect all native alternatives, including groups unused by this donor."""
    groups = {}
    for tag, size, pointer in table:
        if tag != 0x3aace08d:
            continue
        start = system(pointer)
        if size % 64:
            raise ValueError("Invalid native component group pool")
        for row in range(start, start + size, 64):
            capacity, count, ref = struct.unpack_from("<IIQ", stock, row + 8)
            if not count:
                continue
            kind, offset = address(ref, table, capacity * 8)
            if kind != 0x6442e507 or count > capacity:
                raise ValueError("Invalid native component choices")
            keys = {u("I", stock, offset + i * 8) for i in range(count)}
            groups.setdefault(u("I", stock, row), set()).update(keys)
    return groups


def native_plate_parts(stock, table):
    """Resolve shared plate variants from the pinned native component groups."""
    groups = component_choices(stock, table)
    null = hash32("null")
    plates = groups.get(PLATE_GROUP, set()) - {null}
    if not plates or any(plates & keys for group, keys in groups.items() if group != PLATE_GROUP):
        raise ValueError("Missing or ambiguous native plate component choices")
    return plates


def replaced_wheel_parts(installed, families, components):
    """Only suppress components with complete geometry in the imported body."""
    if not components:
        return set()
    selected = set(installed)
    if not separable(selected, families):
        raise ValueError("Unrecognized native wheel selection. Choose Donor Wheels for this profile.")
    return selected & set().union(*(families[key] for key in components))


# Optional drawable references in the pinned profile's body assembly.
PHOENIX_HOOD = ("bonnet_mu_01b","bonnet_mu_01c","intakes_filter_01","intakes_manifold_01")
ATTACHMENTS = PHOENIX_HOOD + (
               "aerial_lr_mnt_02","aerial_lr_mnt_04","aerial_lr_mnt_05","aerial_lr_mnt_06_x2",
               "lights_roof_offr_bar_med_mnt_x1","lights_roof_offr_bar_xsml_mnt_x2")
PHOENIX_INDUCTION = "induction_hrmu_base_a"
INDUCTION_GROUP = 0xda2aa669

def attachment_filters(donor, exclude):
    """The blower base belongs to optional assemblies, outside the body array."""
    allowed = ATTACHMENTS + ((PHOENIX_INDUCTION,) if donor == "phoenix" else ())
    if (not isinstance(exclude, list) or any(s not in allowed for s in exclude)
            or len(set(exclude)) != len(exclude)):
        raise ValueError("Unsupported donor attachment filter")
    return [s for s in exclude if s != PHOENIX_INDUCTION], PHOENIX_INDUCTION in exclude

# 1.0.2.1 default creation searches these three tags. Keep the donor's
# remaining body choices as well, including the original minimal preset.
DEFAULT_SPAWN_TAGS=frozenset((0x518e5c1c,0x4f9263bb,0xcc751d74))
DEVIANT_BODY_TAGS=DEFAULT_SPAWN_TAGS | {0x61cf93d6,0x68090f3c}
BODY_GROUP=0xd418625e
# On the pinned Deviant these three parts each bundle bumper_f and
# grill_trim of the same damage variant (001, 002, 003 respectively).
FRONT_GROUP=0xe7a4b1f5
DEVIANT_FRONT_PARTS=frozenset((0xbdf5723a,0xb4335eb6,0xa148b8e1))

def deviant_front_group(donor, group, choices):
    if donor!="deviant" or group!=FRONT_GROUP or choices.isdisjoint(DEVIANT_FRONT_PARTS):
        return False
    if choices!=DEVIANT_FRONT_PARTS | {hash32("null")}:
        raise ValueError("Unexpected Deviant bumper and grille choices")
    return True

def check_deviant_choices(choices):
    tags=[]
    for row in choices:
        matches=DEVIANT_BODY_TAGS.intersection(row)
        if len(matches)!=1:
            raise ValueError("Missing or ambiguous Deviant body preset tag")
        tags.extend(matches)
    if set(tags)!=DEVIANT_BODY_TAGS or len(tags)!=len(DEVIANT_BODY_TAGS):
        raise ValueError("Incomplete or duplicate Deviant spawn choices")

def validate_deviant_spawn(body,name):
    validate_body_spawn(body,name,"deviant")

def validate_body_spawn(body,name,donor,expected=None):
    """Read the registered rows and their relocated arrays, after compaction."""
    table=directory(body)
    model_id=mmh3.hash64(name.encode("ascii"),signed=False)[0]
    def array(row,offset,kind,stride):
        cap,n,p=struct.unpack_from("<IIQ",body,row+offset)
        if not n or n>cap:
            raise ValueError("Empty or invalid vehicle spawn array")
        tag,base=address(p,table,cap*stride)
        if tag!=kind:
            raise ValueError("Unexpected vehicle spawn array type")
        return range(base,base+n*stride,stride)
    def keys(row,offset):
        return [u("I",body,i) for i in array(row,offset,0x4a,4)]
    _,root=address(u("I",body,32),table,56)
    refs=[u("Q",body,k) for k in array(root,40,7,8)]
    registered=set(refs)
    def rows(pool,stride):
        _,size,p=table[pool-1]
        if size%stride:
            raise ValueError("Truncated vehicle spawn record")
        base=system(p)
        for off in range(0,size,stride):
            if (off<<20|pool) in registered:
                yield base+off
    def one(items):
        values=list(items)
        if len(values)!=1:
            raise ValueError("Missing or ambiguous registered vehicle spawn record")
        return values[0]
    group=one(i for i in rows(75,208) if u("Q",body,i+24)==model_id)
    family=u("I",body,group+8)
    visual=one(i for i in rows(44,48) if u("Q",body,i+32)==model_id)
    primary=u("I",body,visual+8)
    parts=set(keys(group,40))
    assembly=one(i for i in rows(119,72) if u("I",body,i+8) in parts
                 and u("I",body,i+12)==BODY_GROUP and keys(i,32).count(primary)==1)
    part=u("I",body,assembly+8)
    appearance=one(i for i in rows(41,144) if u("I",body,i+16)==family)
    children={u("I",body,i+8):i for i in rows(57,240) if u("I",body,i+12)==family}
    choices=[]
    fronts=0
    for row in children.values():
        if u("Q",body,row+24)!=model_id or u("I",body,row+16)!=hash32(name):
            raise ValueError("Foreign vehicle or handling preset")
        # Pure parents may supply tags to children without local choices.
        if body[row+48:row+64]==bytes(16):
            if expected is not None and u("I",body,row+8) in expected:
                raise ValueError("Missing private body preset")
            continue
        for g in array(row,48,0x3aace08d,64):
            if donor=="deviant" and u("I",body,g)==FRONT_GROUP:
                weight=one(array(g,8,0x6442e507,8))
                if struct.unpack_from("<If",body,weight)!=(hash32("null"),100.0):
                    raise ValueError("Unexpected Deviant bumper or grille")
                fronts+=1
            if u("I",body,g)!=BODY_GROUP:continue
            parent=u("I",body,row+124)
            if (parent or donor=="deviant") and parent not in children:
                raise ValueError("Missing body preset parent")
            weight=one(array(g,8,0x6442e507,8))
            if struct.unpack_from("<If",body,weight)!=(part,100.0):
                raise ValueError("Wrong private body assembly in spawn choices")
            choices.append(u("I",body,row+8))
    if expected is None and donor!="deviant":
        # Standalone package readback. The original, unmodified records
        # are still present alongside this model. Compare their complete
        # body selectors (including repeated tags), not a fixed trim count.
        def family_rows(pool,stride):
            _,size,p=table[pool-1]
            if size%stride:
                raise ValueError("Truncated stock family")
            return [body[system(p)+j:system(p)+j+stride] for j in range(0,size,stride)]
        _,original,_=native_family(body,table,family_rows,donor)
        def tags(row):
            cap,n,p=struct.unpack_from("<IIQ",row,64)
            if not (cap or n or p):
                return ()
            kind,off=address(p,table,cap*4)
            if n>cap or kind!=0x4a:
                raise ValueError("Invalid body selection tags")
            return tuple(struct.unpack_from(f"<{n}I",body,off))
        wanted=[]
        for row in original:
            cap,n,p=struct.unpack_from("<IIQ",row,48)
            if not n:
                continue
            kind,at=address(p,table,cap*64)
            if n>cap or kind!=0x3aace08d:
                raise ValueError("Invalid stock component groups")
            for j in range(at,at+64*n,64):
                if u("I",body,j)==BODY_GROUP and u("I",body,j+12):
                    wanted.append(tags(row))
        actual=[tags(body[children[k]:children[k]+240]) for k in choices]
        if sorted(actual)!=sorted(wanted):
            raise ValueError("Missing or duplicate private body preset")
    if not choices or len(set(choices))!=len(choices) or (
            expected is not None and sorted(choices)!=sorted(expected)):
        raise ValueError("Missing or duplicate private body preset")
    if donor=="deviant":
        check_deviant_choices([keys(children[key],64) for key in choices])
        if fronts!=2:
            raise ValueError("Missing or duplicate Deviant bumper and grille group")
    if ((donor=="deviant" and not body[appearance+131]&1) or keys(appearance,32).count(part)!=1 or
            u("I",body,appearance+20)!=hash32(name)):
        raise ValueError("Wrong private fallback appearance")

def linked_id(stock, name, key, ids, reserved):
    """Allocate a private link, keeping existing keys whenever possible."""
    if key in ids:
        raise ValueError(f"{name}: duplicate donor record {key:08x}")
    stem = f"{name}_{key:08x}"
    for attempt in range(256):
        value = hash32(stem if not attempt else f"{stem}_{attempt}")
        if (value and value not in reserved and value not in ids.values()
                and struct.pack("<I", value) not in stock):
            ids[key] = value
            return value
    raise ValueError(f"{name}: no available link for donor record {key:08x}")


def native_family(stock, table, rows, donor):
    """Select the unique default body family, excluding alternate-only trims."""
    owner = mmh3.hash64(donor.encode("ascii"),signed=False)[0]
    groups = [g for g in rows(75,208) if u("Q",g,24)==owner]
    children = rows(56,240)+rows(57,240)
    linked = rows(41,144)
    candidates = []
    for group in groups:
        key = u("I",group,8)
        presets = [r for r in children if u("I",r,12)==key]
        appearances = [r for r in linked if u("I",r,16)==key]
        if not presets or not appearances:
            continue
        tags = set()
        for row in presets:
            if u("Q",row,24)!=owner:
                raise ValueError("inconsistent donor family")
            if len(groups)>1:
                cap,n,ptr = struct.unpack_from("<IIQ",row,64)
                if not (cap or n or ptr):
                    continue
                tag,at = address(ptr,table,cap*4)
                if tag!=0x4a or n>cap:
                    raise ValueError("Invalid native appearance tags")
                tags.update(struct.unpack_from(f"<{n}I",stock,at))
        candidates.append((len(tags & DEFAULT_SPAWN_TAGS),group,presets,appearances))
    # A peer without any appearance is not an alternative spawn family.
    # Require tag disambiguation only between complete candidate families.
    if len(candidates)>1:
        best = max((item[0] for item in candidates),default=0)
        candidates = [item for item in candidates if best and item[0]==best]
    if len(candidates)>1:
        # A stock trim can offer the same spawn tags but mix several
        # handling identities. Prefer a unique, entirely primary trim.
        candidates=[(score,group,children,rows) for score,group,children,rows in candidates
                    if all(u("I",r,16)==hash32(donor) for r in children)
                    and all(u("I",r,20)==hash32(donor) for r in rows)]
    if len(candidates)!=1:
        raise ValueError("Missing or ambiguous default vehicle family")
    return candidates[0][1:]


def native_rows(stock, table):
    """Provide fresh copies to the linked family and its private assembly."""
    def rows(pool, stride):
        _,size,p = table[pool-1]
        if size%stride:
            raise ValueError("invalid row size")
        start = system(p)
        return [bytearray(stock[i:i+stride]) for i in range(start,start+size,stride)]
    return rows


def _contains_visual(stock, table, row, visual):
    n,ptr = struct.unpack_from("<IQ",row,36)
    if not n:
        return False
    kind,off = address(ptr,table,4*n)
    return kind==0x4a and visual in struct.unpack_from(f"<{n}I",stock,off)


def native_assembly(stock, table, rows, donor, linked):
    """Resolve the same primary assembly for physical contacts and the private copy."""
    if [table[i-1][0] for i in (44,118,119,54)]!=[0x77f2b89e,0xcaef606,0xcaef606,0x4a]:
        raise ValueError("bad component schema")
    owner = mmh3.hash64(donor.encode("ascii"),signed=False)[0]
    body, = [r for r in rows(44,48) if u("Q",r,32)==owner]
    visual = u("I",body,8)
    parts = rows(118,72)+rows(119,72)
    available = {u("I",r,8):r for r in parts if _contains_visual(stock,table,r,visual)}
    if len(available)>1:
        installed_ids = set()
        for r in linked:
            cap,n,ptr = struct.unpack_from("<IIQ",r,32)
            tag,at = address(ptr,table,4*cap)
            if tag!=0x4a or n>cap:
                raise ValueError("Invalid appearance components")
            installed_ids.update(struct.unpack_from(f"<{n}I",stock,at))
        available = {key:r for key,r in available.items() if key in installed_ids}
    if len(available)!=1:
        raise ValueError("Missing or ambiguous native body assembly")
    part, = available.values()
    return body,parts,part[:]


def verify_inherited_links(body, table, ref, private, expected):
    """Check the selected main part's unmodified links after pool relocation."""
    from body_attachments import keys
    kind,start = address(ref,table,72)
    part = body[start:start+72]
    if (kind!=0x0caef606 or u("I",part,8)!=private or u("I",part,12)!=BODY_GROUP
            or keys(body,table,part,48)!=expected):
        raise ValueError("Changed inherited body assembly links")


def extend(stock, name, donor="phoenix", *, vehicle_info=None, own_body=False, early_info=None, paint_rgb=None, imported_wheels=None, donor_wheels=None, imported_mounts=None, _packages=None, classes=None, filters=None, layouts=None, handling=None, years=None, localized=None, _legacy_handling=False, _legacy_plate=False, _legacy_plate_attachments=False, space=None, lighting=None, circuits=None, palette_colours=None, archive=None, replacement_bodies=(), source_plates=(), _legacy_preset_links=False, _legacy_roof=False):
    if hashlib.sha256(stock).hexdigest()!=BASE_SHA or not name.isidentifier() or not name.isascii() or name.lower()!=name:
        raise ValueError("unexpected control or model identifier")
    if own_body != (early_info is not None):
        raise ValueError("independent body requires a startup LOD catalog")
    from startup_component import StartupCapacityError
    t=directory(stock)
    # Each tuple identifies a pool in the hash-pinned merged resource.
    for index, expected in ((41,0x51019114),(56,0xfc1c7000),(57,0xfc1c7000),
                            (75,0x78814510),(121,0xe59aa857),(6,7),(10,16)):
        if t[index-1][0]!=expected:
            raise ValueError("unexpected startup schema")
    def data(i):
        _,size,p=t[i-1]
        return stock[system(p):system(p)+size]
    def h64(s):
        return mmh3.hash64(s.encode(),signed=False)[0]
    rows=native_rows(stock,t)
    plate_parts = native_plate_parts(stock, t) if own_body and not (_legacy_plate or _legacy_plate_attachments) else set()
    from body_attachments import catalogue as attachments, keys as body_keys, without_drawables, retain, PresetLinks
    index = attachments(stock, PLATE_GROUP) if own_body and replacement_bodies else None
    additions={}
    imported_wheels = imported_wheels or {}
    wheel_parts = (wheel_choices(component_choices(stock,t), verified_parts(archive,stock,t))
                   if imported_wheels else {})
    refs=[]
    linked_keys=set()
    extra=[]
    packages=_packages or [(name,vehicle_info,early_info,paint_rgb)]
    donor_wheels=donor_wheels or set()
    imported_mounts=imported_mounts or set()
    linked_models={key for key,_,linked,_ in packages if linked}
    if (not imported_mounts <= linked_models
            or any(not {"rims","tyres"}<=set(imported_wheels.get(key,())) for key in imported_mounts)):
        raise ValueError("Invalid imported wheel mount ownership")
    # The native wheel header carries per-corner dimensions, including
    # brakediscWidth and brakediscRadius. It never selects a mesh. Keep
    # geometry filtering below driven exclusively by the imported families.
    wheel_headers=donor_wheels | imported_mounts
    circuit_checks=[]
    inherited_checks=[]
    if not set(circuits or ()) <= linked_models.intersection(replacement_bodies):
        raise ValueError("Light circuit requires a private replacement body")
    light_checks={}
    wheel_checks={}
    body_checks={}
    trim_checks=[]
    plate_checks=[]
    if source_plates and (not set(source_plates)<=linked_models.intersection(replacement_bodies)
                          or _legacy_handling or _legacy_preset_links or _legacy_plate
                          or _legacy_plate_attachments or _legacy_roof):
        raise ValueError("Source plate requires a current private replacement")
    if (not donor_wheels<=linked_models
            or any({"rims","tyres"}<=set(imported_wheels.get(key,())) for key in donor_wheels)):
        raise ValueError("Invalid donor wheel ownership")
    if handling:
        ids32=[hash32(item[0]) for item in packages]
        dependencies=[hash32(item[0]+suffix) for item in packages for suffix in
                      ("_vehicleinfostr","_handlinginfo") if suffix=="_vehicleinfostr" or item[0] in handling]
        if (len(set(ids32))!=len(ids32) or len(set(dependencies))!=len(dependencies)
                or not set(handling).issubset({item[0] for item in packages})
                or any(not key for key in ids32+dependencies)):
            raise ValueError("Invalid or colliding vehicle metadata identities")
    from donor_profiles import FIXED_PROFILES, PINS, occupant_profile, require, source_id
    from title_data import definitions
    originals=definitions(stock)
    def selected_source(key):
        value=donor.get(key) if isinstance(donor,dict) else donor
        if isinstance(value,str) and value in PINS:
            return require(value)
        if not own_body or key not in (handling or ()):
            raise ValueError("Additional donors require private components and handling")
        return source_id(value)
    selected = {key:selected_source(key) for key,*_ in packages}
    for name,vehicle_info,early_info,paint_rgb in packages:
        donor=selected[name]
        # Always use fields from the authenticated model pool. Vehicle labels
        # and case-sensitive internal names need not equal the model hash.
        original,source_definition=originals[donor]
        year_check=u("I",source_definition,20)
        display,make=struct.unpack_from("<II",source_definition,176)
        if not name.isascii() or not name.isidentifier() or name.lower()!=name:
            raise ValueError("invalid package identity")
        if struct.pack("<Q",h64(name)) in stock or struct.pack("<I",hash32(name)) in stock:
            raise ValueError("model identity collision")
        group,children,linked=native_family(stock,t,rows,donor)
        parent=u("I",group,8)
        ids={}
        for r in [group]+linked+children:
            key=u('I',r,8)
            linked_id(stock, name, key, ids, linked_keys)
        def add(i,row):
            extra=additions.setdefault(i,bytearray())
            off=t[i-1][1]+len(extra)
            if off+len(row)>1<<20: raise StartupCapacityError(f"Startup metadata pool {i} overflow")
            extra.extend(row)
            return (off<<20)|i
        def addrow(i,row):
            refs.append(add(i,row))
        if own_body:
            carrier=None
            if name in source_plates:
                from plate_carrier import selection
                carrier=selection(archive,donor)
                if carrier is None:
                    raise ValueError("Unverified native plate carrier")
            def unique(key):
                return linked_id(stock, name, key, ids, linked_keys)
            def copy_array(row,field,old,new,remove=None,*,inventory=False):
                cap,count,ptr=struct.unpack_from("<IIQ",row,field-8)
                kind,start=address(ptr,t,4*cap)
                if kind!=0x4a or count>cap:raise ValueError("bad component list")
                buf=bytearray(stock[start:start+cap*4])
                offsets=[i for i in range(0,count*4,4) if u("I",buf,i)==old]
                if len(offsets)!=1:raise ValueError("ambiguous component list")
                struct.pack_into("<I",buf,offsets[0],new)
                if remove:
                    keys=struct.unpack_from(f"<{count}I",buf)
                    retained=retain(keys, remove, new, repeated=inventory)
                    buf=struct.pack(f"<{len(retained)}I",*retained)
                    struct.pack_into("<II",row,field-8,len(retained),len(retained))
                if inventory and carrier:
                    count=u("I",row,field-4)
                    keys=struct.unpack_from(f"<{count}I",buf)
                    buf=struct.pack(f"<{count}I",*carrier.replace(keys))+buf[count*4:]
                struct.pack_into("<Q",row,field,add(54,buf))
            body,parts,part=native_assembly(stock,t,rows,donor,linked)
            key=u("I",body,8)
            struct.pack_into("<I",body,8,unique(key))
            struct.pack_into("<Q",body,32,h64(name))
            addrow(44,body)
            parent_part=u("I",part,8)
            struct.pack_into("<I",part,8,unique(parent_part))
            exclude,skip_induction=attachment_filters(donor,(filters or {}).get(name,[]))
            omitted_hashes={h64(donor+"_"+s) for s in exclude}
            remove={u("I",r,8) for r in rows(44,48) if u("Q",r,32) in omitted_hashes}
            if len(remove)!=len(exclude):raise ValueError("Missing or repeated attachment")
            # Body assemblies may include drawables alongside their primary
            # model. The same catalogue also offers optional visual parts in
            # the fallback appearance and weighted per-trim spawn profiles.
            suppressed = frozenset()
            if index is not None and name in replacement_bodies:
                remove.update(index.visuals.intersection(body_keys(stock, t, part, 32)))
                suppressed = index.parts
            copy_array(part,40,key,ids[key],remove)
            if name in (circuits or {}):
                from light_circuits import link
                circuit = link(stock,t,part,circuits[name],donor,archive,unique,add,addrow,copy_array)
                if circuit:
                    circuit_checks.append(circuit)
            addrow(119,part)
            if name not in (circuits or {}):
                inherited_checks.append((refs[-1],ids[parent_part],body_keys(stock,t,part,48)))
            unavailable = suppressed.intersection(body_keys(stock, t, group, 40)) if suppressed else None
            copy_array(group,48,parent_part,ids[parent_part],unavailable,inventory=True)
            if (t[78][0],t[103][0])!=(0x6442e507,0x3aace08d):
                raise ValueError("unexpected weighted component schema")
            # Select the donor's explicit null choice only for optional groups
            # whose entire visual set belongs to the excluded attachment family.
            null=hash32("null")
            omit={h64(f"{donor}_dmg_mod_{part}_{i:03d}")
                  for part in ("bumper_f","bumper_r","bonnet","boot","wing_lf","wing_rf")
                  for i in range(1,4)}
            omitted={u("I",r,8) for r in rows(44,48) if u("Q",r,32) in omit}
            roof_ids={u("I",r,8) for r in rows(44,48) if u("Q",r,32)==h64(f"{donor}_roof")}
            roofs=set()
            options=set()
            if skip_induction:
                induction=h64("phoenix_"+PHOENIX_INDUCTION)
                base,=[u("I",r,8) for r in rows(44,48) if u("Q",r,32)==induction]
                blowers={u("I",r,8) for r in parts if u("I",r,12)==INDUCTION_GROUP and _contains_visual(stock,t,r,base)}
                if not blowers:raise ValueError("Missing Phoenix induction assemblies")
                options.update(blowers)
            for row in parts:
                if u("I",row,36)==1:
                    kind,at=address(u("Q",row,40),t,4)
                    if kind==0x4a and u("I",stock,at) in omitted:options.add(u("I",row,8))
                    if kind==0x4a and u("I",stock,at) in roof_ids:roofs.add(u("I",row,8))
            # Select a body-compatible appearance with minimal donor drawables.
            # The catalog is shared, but installed choices belong to this copy.
            counts={u("I",r,8):u("I",r,36) for r in parts}
            def installed(row):
                cap,n,p=struct.unpack_from("<IIQ",row,32)
                kind,start=address(p,t,cap*4)
                if kind!=0x4a or n>cap:raise ValueError("invalid appearance array")
                return struct.unpack_from(f"<{n}I",stock,start)
            candidates=[r for r in linked if installed(r).count(parent_part)==1]
            if donor=="deviant":
                # The default spawn path can fall back to an appearance. Only
                # one stock Deviant choice satisfies the option checked at
                # offset 0x83. Preserve that record rather than setting a flag
                # on the lightweight appearance.
                candidates=[r for r in candidates if r[131]&1]
                if len(candidates)!=1:
                    raise ValueError("Missing or ambiguous Deviant fallback appearance")
            def score(row):
                keys=installed(row)
                return sum(counts.get(k,0) for k in keys if k!=parent_part),len(keys)
            if not candidates:raise ValueError("no compatible appearance profile")
            components = imported_wheels.get(name,())
            if components:
                # A preset can install a complete wheel in place of its two
                # parts. Only use a separable preset for component replacement.
                candidates=[r for r in candidates if separable(installed(r),wheel_parts)]
                if not candidates:
                    raise ValueError("No compatible separate rim and tyre selection. Choose Donor Wheels.")
            profile=min(candidates,key=score)
            replaced = replaced_wheel_parts(installed(profile),wheel_parts,components)
            keys=[ids[parent_part] if k==parent_part else k for k in installed(profile)
                  if k not in roofs and k not in options and k not in plate_parts and k not in replaced and k not in suppressed]
            if carrier:
                keys=carrier.replace(keys)
            if name in (palette_colours or {}):
                from startup_paint import select,swatches
                requested=palette_colours[name]
                if paint_rgb!=requested:
                    raise ValueError("Inconsistent vehicle paint request")
                estimate=select(keys,requested,swatches(stock))
                if space is not None:
                    space.setdefault("paint",{})[name]=estimate
            packed=struct.pack(f"<{len(keys)}I",*keys)
            struct.pack_into("<IIQ",profile,32,len(keys),len(keys),add(54,packed))
            if paint_rgb is not None:
                # 1.0.2.1 appearance 0x51019114 field 0x5bdc13e3, RGB8 and alpha.
                if len(paint_rgb)!=3 or profile[107]!=255:raise ValueError("unexpected primary colour")
                profile[104:107]=bytes(paint_rgb)
            linked=[profile]
            null_offset=data(79).find(struct.pack("<If",null,100.0))
            if null_offset<0 or null_offset%8:raise ValueError("missing null weight")
            weights_pool=bytearray()
            excluded=set()
            body_profiles=set()
            trim_links=None
            if index is not None and name in replacement_bodies and not _legacy_preset_links:
                family={u("I",r,8):ids[u("I",r,8)] for r in children}
                if carrier:
                    private=carrier.private(family,unique,add,addrow)
                    plate_checks.append((carrier,ids[parent],private))
                trim_links=PresetLinks(stock,t,family,add)
                trim_checks.append(trim_links)
            for child in children:
                if trim_links:
                    trim_links.direct(child)
                cap,count,ptr=struct.unpack_from("<IIQ",child,48)
                if not count:continue
                kind,off=address(ptr,t,64*cap)
                if kind!=0x3aace08d or count>cap:raise ValueError("bad component group")
                groups=bytearray(stock[off:off+64*cap])
                changed=False
                binds_body=False
                for j in range(0,count*64,64):
                    size,num,ref=struct.unpack_from("<IIQ",groups,j+8)
                    if not num:continue
                    kind,start=address(ref,t,8*size)
                    if kind!=0x6442e507 or num>size:raise ValueError("bad component weights")
                    weights=bytearray(stock[start:start+size*8])
                    choices={u("I",weights,k) for k in range(0,num*8,8)}
                    # Some profiles also pin the same optional roof at 100%.
                    visuals=choices-{null}
                    binds_body |= parent_part in choices
                    front=deviant_front_group(donor,u("I",groups,j),choices)
                    plate_group = bool(plate_parts) and u("I",groups,j)==PLATE_GROUP
                    if plate_group and not visuals <= plate_parts:
                        raise ValueError("Unexpected native plate component choice")
                    wheel_group = WHEEL_GROUPS.get(u("I",groups,j)) in components
                    extras = bool(visuals and visuals <= suppressed)
                    if front or plate_group or wheel_group or extras or (visuals and (visuals<=roofs or (null in choices and visuals<=options))):
                        struct.pack_into("<IIQ",groups,j+8,1,1,(null_offset<<20)|79)
                        changed=True
                        continue
                    if not suppressed.isdisjoint(visuals):
                        without_drawables(weights, num, suppressed, null)
                    for k in range(0,num*8,8):
                        if u("I",weights,k)==parent_part:
                            struct.pack_into("<I",weights,k,ids[parent_part])
                    if weights!=stock[start:start+size*8]:
                        changed=True
                        struct.pack_into("<Q",groups,j+16,add(79,weights))
                # New donors have distinct spawn tags even with an identical
                # parent (including a null parent). Keep every such body preset.
                # Preserve the existing Phoenix package digest and selection.
                parent_id=u("I",child,124)
                if binds_body and donor!="phoenix":
                    body_checks.setdefault(name,[]).append(ids[u("I",child,8)])
                redundant=not binds_body or (donor=="phoenix" and parent_id in body_profiles)
                if redundant and stock.count(child[8:12])==1:
                    excluded.add(u("I",child,8))
                    continue
                if binds_body:
                    body_profiles.add(parent_id)
                if trim_links:
                    changed |= trim_links.nested(groups,count)
                if changed:
                    if early_info and (weights_pool or count==10 or (donor!="phoenix" and binds_body)):
                        struct.pack_into("<Q",child,56,len(weights_pool)<<20|len(t)+len(extra)+1)
                        weights_pool.extend(groups)
                    else:struct.pack_into("<Q",child,56,add(104,groups))
            children=[r for r in children if u("I",r,8) not in excluded]
            if not body_profiles or any(u("I",r,124) in excluded for r in children):
                raise ValueError("missing body or parent preset")
        if early_info:
            from startup_component import prepare,finish
            component_refs,more,wheels=prepare(early_info,t+[None]*len(extra),name,add,
                                                 weights_pool,name in wheel_headers)
            extra.extend(more)
            refs[:0]=component_refs
            if wheels is not None:
                wheel_checks[name]=wheels
        # The live tuning owner selects its base through the appearance and
        # component presets separately from the model's primary handling ID.
        if name in (handling or ()) and not _legacy_handling:
            allowed = {hash32(donor)}
            for records,field in ((linked,20),(children,16)):
                for record in records:
                    old = u("I",record,field)
                    if old not in allowed:
                        # Some commercial model presets inherit (0), others
                        # select a second owner-local payload. All private
                        # presets must resolve to the one selected profile.
                        if field==20 and donor not in PINS and old:
                            from handling_info import linked_keys as handling_keys
                            allowed.update(handling_keys(archive,donor))
                        if old not in allowed and not (field==16 and not old and donor not in PINS
                                and u("Q",record,24)==h64(donor)):
                            raise ValueError("Unexpected preset handling binding")
                    struct.pack_into("<I",record,field,hash32(name))
        for r in linked:
            struct.pack_into("<I",r,8,ids[u("I",r,8)])
            struct.pack_into("<I",r,16,ids[parent])
            addrow(41,r)
        for r in children:
            struct.pack_into("<II",r,8,ids[u("I",r,8)],ids[parent])
            struct.pack_into("<Q",r,24,h64(name))
            if u("I",r,124) in ids:struct.pack_into("<I",r,124,ids[u("I",r,124)])
            addrow(57,r)
        if name in (lighting or {}):
            from lamp_catalog import clone as private_lights
            light_checks[name]=private_lights(stock,t,group,lighting[name],add,archive=archive,donor=donor)
        struct.pack_into("<I",group,8,ids[parent])
        struct.pack_into("<Q",group,24,h64(name))
        addrow(75,group)
        at,_=model(stock,t,original)
        definition=bytearray(stock[at:at+1152])
        if own_body and name in replacement_bodies and not _legacy_roof:
            detach_roof_animation(stock, t, definition)
        year=(years or {}).get(name)
        if year is not None:
            if type(year)!=int or not (year==-1 or 1000<=year<=9999):
                raise ValueError("Invalid vehicle year")
            if u("I",definition,20)!=year_check:raise ValueError("Unexpected template year")
            struct.pack_into("<i",definition,20,year)
        if name in (localized or {}):
            if (u("I",definition,176),u("I",definition,180))!=(display,make):
                raise ValueError("Unexpected donor display fields")
            struct.pack_into("<II",definition,176,hash32("vsdk_name_"+name),
                             hash32("vsdk_make_"+name) if localized[name] else 0)
        apply_class(stock, definition, (classes or {}).get(name))
        if own_body and not _legacy_plate:
            disable_native_plate(stock,definition)
        layout=occupant_profile(donor,(layouts or {}).get(name))
        if layout:
            source,category,expected_layout=layout
            # e59aa857.layout (hash 2f19c989, type 74), from the stock directory only.
            src,_=model(stock,t,source)
            if stock[src+568]!=category or u("I",stock,src+256)!=expected_layout:
                raise ValueError("Incompatible occupant layout profile")
            definition[256:260]=stock[src+256:src+260]
        struct.pack_into("<Q",definition,8,add(10,name.encode()+b"\0"))
        # Keep both dependency lookup keys for the existing donor metadata.
        if vehicle_info:
            slices=[]
            for field in (72,88,104,136):
                cap,count,ref=struct.unpack_from("<IIQ",definition,field-8)
                if not (cap or count or ref):continue
                kind,loc=address(ref,t,cap*4)
                if kind!=0x4a or not 0<count<=cap:raise ValueError("unexpected dependencies")
                slices.append((field,loc,loc+cap*4))
            if (not slices or slices[0][0]!=72 or slices[0][2]-slices[0][1]!=12 or
                    t[53][0]!=0x4a or any(a[2]!=b[1] for a,b in zip(slices,slices[1:]))):
                raise ValueError("unexpected donor allocation")
            start,end=slices[0][1],slices[-1][2]
            payload=bytearray(stock[start:end])
            expected=tuple(hash32(donor+"/"+item) for item in ("vehicleinfostr","hullinfo","handlinginfo"))
            if struct.unpack_from("<3I",payload)!=expected:
                raise ValueError("wrong native dependencies")
            struct.pack_into("<I",payload,0,hash32(vehicle_info))
            if name in (handling or ()):
                if u("I",definition,172)!=hash32(donor) or u("I",payload,8)!=hash32(donor+"/handlinginfo"):
                    raise ValueError("Incompatible handling dependency")
                struct.pack_into("<I",definition,172,hash32(name))
                struct.pack_into("<I",payload,8,hash32(name+"_handlinginfo"))
            ref=add(54,payload)
            for field,lo,_ in slices:
                struct.pack_into("<Q",definition,field,ref+((lo-start)<<20))
        addrow(121,definition)
        if linked_keys.intersection(ids.values()):raise ValueError("linked record collision")
        linked_keys.update(ids.values())
    add(6,struct.pack("<"+"Q"*len(refs),*refs))
    changes={}
    if (replacement_bodies or len(packages)>1 or lighting or FIXED_PROFILES.intersection(selected.values())
            or any(item not in PINS for item in selected.values())):
        from startup_weights import compact
        changes=compact(t,data,additions,extra)
    # Keep single-package authentication byte-compatible, including old revisions.
    # Only the combined launch catalogue can reuse complete preset arrays.
    packed_presets = early_info is not None and _packages is not None and len(packages) > 1
    if packed_presets:
        import startup_colours
        inherited = {i: bytes(additions[i]) for i in (56, 57) if i in additions}
        changes.update(startup_colours.compact(t, data, additions))
    out=bytearray(stock)
    for i in (15, 56, 103):
        if i in changes:
            buf = changes[i]
            _, extent, ptr = t[i-1]
            if len(buf) > extent:
                raise ValueError("Expanded fixed startup pool")
            start = system(ptr)
            out[start:start+extent] = buf.ljust(extent, b"\0")
            struct.pack_into("<I", out, system(u("Q", stock, 56)) + (i-1)*16 + 4, len(buf))
    # Repack the contiguous pools ahead of the directory. All offsets in
    # serialized references remain relative to their original pool.
    pos=system(t[118 if own_body else 5][2])
    end=system(u("Q",stock,56))
    cursor=pos
    if changes:out[pos:end]=bytes(end-pos)
    tail=len(stock)-(10752 if own_body else 8192)
    if any(stock[tail:]): raise ValueError("scratch in use")
    for start,i,n in sorted((system(p),i,n) for i,(_,n,p) in enumerate(t,1) if pos<=system(p)<end):
        if not 0<=start-cursor<16 or any(stock[cursor:start]):raise ValueError("unexpected gap")
        cursor=start+n
        blob=changes.get(i,data(i))+additions.pop(i,b"")
        if early_info and i==85:continue
        if i in (95,85) or (own_body and i==94):
            target=tail
            tail+=len(blob)
        else:
            target=pos
            pos=(pos+len(blob)+15)&~15
        if pos>end or tail>len(stock):
            raise StartupCapacityError(f"Startup resource allocation exhausted at pool {i}")
        out[target:target+len(blob)]=blob
        struct.pack_into("<IIQ",out,end+16*(i-1),t[i-1][0],len(blob),0x50000000+target)
    if additions:raise ValueError("unplaced pool")
    if early_info:
        main_free, tail_free = finish(out,stock,early_info,extra,pos,tail,end)
        if space is not None:
            space.update(main=main_free, tail=tail_free)
    if packed_presets:
        startup_colours.verify(out, t, data, inherited)
    td=directory(out)
    _,root=address(u("I",out,32),td,56)
    count,cap,vec=struct.unpack_from("<IIQ",out,root+40)
    if count!=cap or vec!=6:raise ValueError("unexpected root")
    struct.pack_into("<II",out,root+40,count+len(refs),cap+len(refs))
    for i,(_,n,p) in enumerate(td[:len(t)],1):
        orig=changes.get(i,data(i))
        if i!=u("I",out,32) and out[system(p):system(p)+len(orig)]!=orig:
            raise ValueError(f"changed pool {i}")
    _,at=address(vec,td,(count+len(refs))*8)
    if list(struct.unpack_from("<"+"Q"*len(refs),out,at+count*8))!=refs:
        raise ValueError("startup reference readback failed")
    for ref in refs:
        address(ref,td,1)
    for carrier, parent, private in plate_checks:
        carrier.verify(out,td,parent,private)
    for links in trim_checks:
        links.verify(out,td)
    for ref, private, expected in inherited_checks:
        verify_inherited_links(out,td,ref,private,expected)
    if circuit_checks:
        from light_circuits import verify as verify_circuits
        verify_circuits(out,td,circuit_checks)
    if light_checks:
        from lamp_catalog import verify as verify_lights
        for name,expected in light_checks.items():
            verify_lights(out,td,name,expected)
    for name,expected in wheel_checks.items():
        from startup_component import verify_wheel_catalog
        verify_wheel_catalog(out,name,expected)
    for name,*_ in packages:
        donor=selected[name]
        if name in body_checks:
            validate_body_spawn(out,name,donor,body_checks[name])
        resolved,_=model(out,td,name)
        if name in (years or {}) and u("i",out,resolved+20)!=years[name]:
            raise ValueError("Vehicle year readback failed")
        if name in (handling or ()):
            _,pos=address(u("Q",out,resolved+72),td,12)
            if (u("I",out,resolved+172)!=hash32(name) or
                u("I",out,pos+8)!=hash32(name+"_handlinginfo") or
                u("I",out,pos+4)!=hash32(donor+"/hullinfo")):
                raise ValueError("Private handling linkage failed: "+name)
    return bytes(out)
