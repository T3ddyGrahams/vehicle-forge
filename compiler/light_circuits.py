"""Private exterior light wiring in the verified 1.0.2.1 vehicle catalogue.

A controller issues a logical signal. A *different* record maps the signal
to a physical light on a joint. Neither is the emissive mesh, nor the flat
light list attached to the vehicle model. Resolve the specific main part,
never the union of all trim options. All bytes come from the user's prepared
local resources. An optional missing circuit must never imply a live switch.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
import hashlib
import math
import re
import struct
import zlib

from component_catalog import identity
from lamp_catalog import (DAYTIME_FRONT as _DRL_CONTACTS, DAYTIME_KIND as _DAYTIME,
                          DAYTIME_OPTICS, MAIN_BEAM_KIND, TAIL_AUX_KIND, TAIL_KIND as _TAIL)
from late_vehicle_package import address, directory, hash32, system, u
import title_data


# Verified sibling member in the same archive as the vehicle catalogue.
# Pin both decompressed payloads independently before joining any records.
_COMMON = (162422800, 6607610, 16252928,
           "bb26514d5d9995b6916bb14d5b154831c254af0b9bbf937b026cca1d7171e113")
_ARRAY, _PART, _VISUAL, _PRIMARY = 0x4a, 0x0caef606, 0x77f2b89e, 0xd418625e
_CIRCUIT, _SET, _LAMP = 0xda592d57, 0x865400aa, 0xba860a07
_CONTROL, _BINDING = 0x0f93517e, 0x69a4bdea
_SIDE = {"l":0xe91d4563, "r":0xf9c8d7fc}
_SHARED = 0x82c20def
# Typed physical light and controller records in the verified title schema.
_SIGNAL = 0xe55cc9de5dac0806
POSITION_COMMAND, DAY_COMMAND, _AUX_COMMAND = 0xc6a2c4f2, 0x3edd8f5c, 0x964deabd
_BRAKE_COMMAND = 0x6d5bc0dc
_ON = 1 << 16


def _common(archive):
    offset, stored, size, digest = _COMMON
    with archive.open("rb") as stream:
        stream.seek(offset)
        packed = stream.read(stored)
    decoder = zlib.decompressobj()
    try:
        body = decoder.decompress(packed,size+1)
    except zlib.error as exc:
        raise ValueError("Invalid vehicle lighting stream") from exc
    if (len(packed)!=stored or not decoder.eof or decoder.unused_data or len(body)!=size
            or hashlib.sha256(body).hexdigest()!=digest):
        raise ValueError("Unsupported vehicle lighting stream")
    return body


def _array(body, blocks, row, field, kind, width):
    cap,n,p = struct.unpack_from("<IIQ",row,field)
    if n!=cap or p & 0xff000:
        raise ValueError("Invalid light array")
    if n==0:
        return ()
    tag,start = address(p,blocks,n*width)
    if tag!=kind or (p>>20)%width:
        raise ValueError("Invalid light reference")
    return tuple(body[i:i+width] for i in range(start,start+n*width,width))


def _ids(body, blocks, row, field):
    return tuple(u("I",v,0) for v in _array(body,blocks,row,field,_ARRAY,4))


def _records(body, blocks, kind, stride):
    for tag,n,p in blocks:
        if tag!=kind:
            continue
        if n%stride:
            raise ValueError("Invalid light record size")
        start = system(p)
        for i in range(start,start+n,stride):
            yield u("I",body,i+8),body[i:i+stride]


@dataclass(frozen=True)
class Lamp:
    logical: int
    joint: int
    kind: int
    variant: int
    offset: tuple
    record: bytes


@dataclass(frozen=True)
class Wiring:
    key: int
    sets: tuple
    rules: tuple


@dataclass(frozen=True)
class Index:
    by_body: dict
    sets: dict
    controls: dict
    headers: dict
    turn_rules: dict = field(default_factory=dict)
    steps: dict = field(default_factory=dict)
    shared_sets: frozenset = field(default_factory=frozenset)
    _primary: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def resolve(self, donor):
        candidates = self.by_body.get(identity(donor),())
        if len(candidates)!=1:
            return None
        return self.checked(candidates[0])

    def checked(self, row):
        if (row is None or any(k not in self.sets for k in row.sets)
                or any(k not in self.controls for k in row.rules)
                or len(set(row.sets))!=len(row.sets) or len(set(row.rules))!=len(row.rules)):
            return None
        return row

    def commands(self, row, logical):
        # Repetition inside one controller is just as ambiguous as two
        # controllers driving the same target. Keep the actual multiplicity.
        return tuple(self.controls[k][0] for k in row.rules
                     for target in self.controls[k][1] if target==logical)

    def synchronized(self,row,pair,command,extra=()):
        """Prove the two contacts receive identical instructions, step by step.

        A single controller may contain distinct response sequences for its
        left and right targets. Presence in the same row alone proves nothing.
        """
        seen = set()
        for rule in row.rules:
            action,ids = self.controls[rule]
            if not any(k in ids for k in pair):
                continue
            if (action in seen or action not in (command,*extra)
                    or any(ids.count(k)!=1 for k in pair)):
                return False
            left,right = (self.steps.get((rule,k)) for k in pair)
            if (not left or left!=right or any(value not in (0,_ON) for value in left)
                    or (action==command and any(value!=_ON for value in left))):
                return False
            seen.add(action)
        return command in seen

    @cached_property
    def mirror_set(self):
        """Find a single paired repeater bank in the verified shared catalogue.

        Vehicle-local equipment may reuse both signal names with different
        optical axes. It is not a template for an unrelated assembly.
        """
        pair = tuple(hash32("indicator_"+side+"m") for side in "lr")
        matches = []
        for code in self.shared_sets:
            group = self.sets.get(code,())
            if (not group or not code or code not in self.headers
                    or any(p.kind!=_SIGNAL for p in group)
                    or len({p.variant for p in group})!=1
                    or len({p.joint for p in group})!=len(group)):
                continue
            if all(any(p.joint==p.logical==key for p in group) for key in pair):
                matches.append(code)
        return matches[0] if len(matches)==1 else None

    def additions(self, row, contact):
        match = re.fullmatch(r"indicator_([lr])m(1?)",contact)
        if not match or row is None:
            return None
        key = hash32(contact)
        source = self.mirror_set
        if source is None:
            return None
        family = self.sets[source]
        points = [v for v in family if v.joint==key]
        other = hash32("indicator_"+("r" if match[1]=="l" else "l")+"m"+match[2])
        if (len(points)!=1 or points[0].logical!=key
                or sum(p.joint==p.logical==other for p in family)!=1
                or any(v.kind!=_SIGNAL or v.variant!=points[0].variant for v in family)):
            return None
        pt = points[0]
        if (len(pt.record)!=64 or struct.unpack_from("<IIQI",pt.record)!=(key,key,pt.kind,pt.variant)
                or not all(math.isfinite(x) for x in pt.offset)
                or struct.unpack_from("<3f",pt.record,48)!=pt.offset):
            return None
        side = _SIDE[match[1]]
        controls = self.commands(row,key)
        allowed = {side,_SHARED} if source in row.sets else {side}
        if controls.count(side)!=1 or len(controls)!=len(set(controls)) or set(controls)-allowed:
            return None
        # A privately added contact must not collide with an installed set,
        # even if it is addressed under a different logical signal.
        if any(key in (item.joint,item.logical) for code in row.sets if code!=source
               for item in self.sets[code]):
            return None
        return pt


def _index(body, shared):
    sets, controls, headers, turns, steps = {},{},{},{},{}
    common = set()
    for is_shared,block in enumerate((body,shared)):
        tables = directory(block)
        for code,data in _records(block,tables,_SET,40):
            if code in sets:
                raise ValueError("Repeated physical light set")
            if is_shared:
                common.add(code)
            headers[code] = data[:24]
            points = _array(block,tables,data,24,_LAMP,64)
            sets[code] = tuple(Lamp(*struct.unpack_from("<IIQI",p),
                                     struct.unpack_from("<3f",p,48),p) for p in points)
        for code,data in _records(block,tables,_CONTROL,160):
            if code in controls:
                raise ValueError("Repeated light controller")
            links = _array(block,tables,data,144,_BINDING,24)
            controls[code] = (u("I",data,16),tuple(u("I",p,0) for p in links))
            for link in links:
                logical = u("I",link,0)
                # Preserve all physical command links, including numbered
                # turn outputs. An unreadable link cannot prove substitution.
                steps[code,logical] = ()
                if any(link[4:8]):
                    continue
                try:
                    values = _array(block,tables,link,8,_STEP,4)
                except ValueError:
                    continue  # no proof for this link, keep independent stock uses intact
                steps[code,logical] = tuple(u("I",v,0) for v in values)
            if controls[code][0] in _SIDE.values():
                rule = _turn_rule(block,tables,data,links)
                if rule:
                    turns[code] = rule
    tables = directory(body)
    circuits = {}
    for key,r in _records(body,tables,_CIRCUIT,80):
        if key in circuits:
            raise ValueError("Repeated body circuit")
        circuits[key] = Wiring(key,_ids(body,tables,r,16),_ids(body,tables,r,48))
    visuals = {key:u("Q",r,32) for key,r in _records(body,tables,_VISUAL,48)}
    by_body = defaultdict(list)
    for _,part in _records(body,tables,_PART,72):
        if u("I",part,12)!=_PRIMARY:
            continue
        keys = [k for k in _ids(body,tables,part,48) if k in circuits]
        for visual in _ids(body,tables,part,32):
            if visual in visuals:
                by_body[visuals[visual]].append(circuits[keys[0]] if len(keys)==1 else None)
    return Index(dict(by_body),sets,controls,headers,turns,steps,frozenset(common))


@lru_cache(maxsize=2)
def _load(archive, fingerprint):
    result = _index(title_data.read_catalogue(archive), _common(archive))
    if title_data.stamp(archive)[1]!=fingerprint:
        raise ValueError("Lighting catalogue changed while reading")
    return result


def catalogue(archive=None):
    if archive is None:
        archive = title_data.current_archive()
    return _load(*title_data.stamp(archive))


def _primary_wiring(donor, path, stamp, candidates):
    from body_attachments import keys
    from startup_family import BODY_GROUP, native_assembly, native_family, native_rows
    stock = title_data.read_catalogue(path)
    if title_data.stamp(path)[1]!=stamp:
        return None
    table = directory(stock)
    rows = native_rows(stock,table)
    group,_,linked = native_family(stock,table,rows,donor)
    body,parts,part = native_assembly(stock,table,rows,donor,linked)
    key = u("I",part,8)
    if (u("I",part,12)!=BODY_GROUP or sum(u("I",r,8)==key for r in parts)!=1
            or keys(stock,table,part,32).count(u("I",body,8))!=1
            or keys(stock,table,group,40).count(key)!=1
            or not any(keys(stock,table,r,32).count(key)==1 for r in linked)):
        return None
    refs = _ids(stock,table,part,48)
    matches = [(k,r) for k,r in _records(stock,table,_CIRCUIT,80) if k in refs]
    if len(matches)!=1:
        return None
    code,record = matches[0]
    row = Wiring(code,_ids(stock,table,record,16),_ids(stock,table,record,48))
    # Several trims can reference this same single physical record.
    if refs.count(code)!=1 or {r for r in candidates if r and r.key==code}!={row}:
        return None
    return row


def resolve_installed(index, donor, archive=None):
    """Use a unique stock circuit or prove which main part the linker copies.

    Ambiguous visuals are uncommon. Cache their verified assembly per
    catalogue, never the source bytes. The fast path needs no second read.
    Every consumer still checks its own joints, controls and replacement.
    """
    row = index.resolve(donor)
    if row is not None:
        return row
    owner = identity(donor)
    candidates = tuple(index.by_body.get(owner,()))
    if len(candidates)<2:
        return None
    try:
        path,stamp = title_data.stamp(archive if archive is not None else title_data.current_archive())
        key = (path,stamp,candidates)
        cached = index._primary.get(owner)
        if cached is None or cached[0]!=key:
            try:
                row = _primary_wiring(donor,path,stamp,candidates)
            except (ValueError,KeyError,IndexError,struct.error):
                # Multiple primary parts and malformed references do not
                # become usable by retrying the same verified catalogue.
                row = None
            index._primary[owner] = key,row
        else:
            row = cached[1]
    except (OSError,ValueError,KeyError,IndexError,struct.error):
        return None
    return index.checked(row)


def independent_stop_pair(donor, archive=None):
    """Both side sockets must be driven exclusively by the same brake command.

    A logical signal can also serve a second physical attachment. Inspect
    every input to the chosen physical joint, including turn and tail rules.
    """
    if not donor:
        return False
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
    except (OSError,ValueError,KeyError):
        return False
    if row is None:
        return False
    pair = tuple(hash32("brakelight_"+s) for s in "lr")
    if not index.synchronized(row,pair,_BRAKE_COMMAND):
        return False
    variants = set()
    for key in pair:
        points = [p for code in row.sets for p in index.sets[code] if p.joint==key]
        if len(points)!=1:
            return False
        pt, = points
        if pt.kind!=0x3941af2b67973bd3 or pt.logical!=key:
            return False
        variants.add(pt.variant)
    return len(variants)==1


def independent_tail_pair(donor, archive=None):
    """A fixed continuous surface can share only identical running-light states.

    Match every rule by its actual record, not just its command. Some
    assemblies carry an auxiliary optical record on the same joint. It is
    harmless only when both sides agree and neither has an electrical input.
    """
    if not donor:
        return False
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
    except (OSError,ValueError,KeyError):
        return False
    if row is None:
        return False
    pair = tuple(hash32("taillight_"+s) for s in "lr")
    if not index.synchronized(row,pair,POSITION_COMMAND,(_SHARED,_AUX_COMMAND)):
        return False
    signatures = set()
    for key in pair:
        points = [p for code in row.sets for p in index.sets[code] if p.joint==key]
        direct = [p for p in points if p.logical==key and p.kind==_TAIL]
        if (len(direct)!=1 or len(points)>2 or
                any(len(p.offset)!=3 or not all(map(math.isfinite,p.offset)) for p in points)):
            return False
        extra = None
        for p in points:
            if p is direct[0]:
                continue
            if p.kind!=TAIL_AUX_KIND or index.commands(row,p.logical):
                return False
            extra = p.variant
        signatures.add((direct[0].variant,extra))
    return len(signatures)==1


def contact_offset(donor, contact, archive=None):
    """Return one verified physical contact offset, or no capability."""
    try:
        index = catalogue(archive)
        match = index.additions(resolve_installed(index,donor,archive),contact)
    except (OSError,ValueError,KeyError):
        return None
    return match.offset if match is not None else None


def can_supply(donor, contact, archive=None):
    return contact_offset(donor,contact,archive) is not None

# Only adapters with confirmed electrical selectors are eligible. An
# additional controller on the roof or an unrecognised trim stays intact.
_INDICATOR = re.compile(r"indicator_([lr])([fmr])(?:[12])?")
_FRONT = re.compile(r"drlight_([lr])f")
_AUXILIARY = re.compile(r"drlight_mf(?:[1-9][0-9]?)?")
_WARM_DRL, _WHITE_DRL = DAYTIME_OPTICS["warm"], DAYTIME_OPTICS["white"]


def _side(contact):
    match = _INDICATOR.fullmatch(contact) or _FRONT.fullmatch(contact)
    return match[1] if match else None


def _live(index, row, point, side):
    cmds = index.commands(row,point.logical)
    return cmds.count(_SIDE[side])==1 and not (set(cmds)&(set(_SIDE.values())-{_SIDE[side]}))


def _daytime_pair(layout):
    """Match only paired auxiliary lamps on the two separate headlight cases.

    A middle, unpaired, or multi-element strip has no provable side. Never
    infer left or right from the numbering of the auxiliary contacts.
    """
    names = [name for name,_,_ in layout]
    contacts = [n for n in names if n.startswith("drlight_") and not n.endswith("_glass")]
    mains = [n for n in contacts if _FRONT.fullmatch(n)]
    extras = [n for n in contacts if _AUXILIARY.fullmatch(n)]
    if len(set(contacts))!=len(contacts) or (len(contacts),len(mains),len(extras))!=(4,2,2):
        return {}
    for name in contacts:
        i = names.index(name)
        if [n for n,parent,_ in layout if parent==i]!=[name+"_glass"]:
            return {}
    pairs = {}
    for main in mains:
        parent = layout[names.index(main)][1]
        if (not isinstance(parent,int) or not 0<parent<len(names)
                or names[parent]!="headlightcase_"+_side(main)+"f"):
            return {}
        matches = [n for n in extras if layout[names.index(n)][1]==parent]
        if len(matches)!=1:
            return {}
        pairs[main] = matches[0]
    return pairs


def _check_daytime(layout, replacements):
    paired = _daytime_pair(layout)
    if not paired or not replacements.items()<=paired.items():
        raise ValueError("Invalid auxiliary daytime lamp hierarchy")


# In the typed command stream, the dedicated indicator receives subtype 6.
# Subtype 7 also pulses a separate daytime joint through the same command.
# Copy only the exact, flat single-step form. Multi-step signals are distinct.
_STEP = 0x67cbceee
_BLINK, _COMBINED = (struct.pack("<I",v<<16) for v in (6,7))
_DEDICATED = {f"{kind}_{side}f":(role,channel+i)
              for i,side in enumerate("lr")
              for kind,role,channel in (("indicator","indicator",5),("drlight","daytime",14))}


def _turn_rule(body, tables, header, links):
    """Keep only value fields. Embedded pointers are local to the source catalogue."""
    if (any(header[:8]+header[12:16]+header[20:24]+header[32:40]+header[42:144])
            or not links or len({u("I",link,0) for link in links})!=len(links)):
        return None
    values = []
    for link in links:
        if any(link[4:8]) or struct.unpack_from("<II",link,8)!=(1,1):
            return None
        try:
            step, = _array(body,tables,link,8,_STEP,4)
        except ValueError:
            return None
        if step not in (_BLINK,_COMBINED):
            return None
        values.append((bytes(link[:16]),bytes(step)))
    return bytes(header[:144]),tuple(values)


def _separate_sources(switches, owners, positions, config):
    """Require independent native source channels on both sides, never a guess."""
    if config.get("import_mode")=="manual":
        return False
    changes = (config.get("lighting") or {}).get("changes",{})
    sources = set()
    for name,(role,channel) in _DEDICATED.items():
        key = owners.get(name)
        entry = switches.get(key,{})
        if (not key or key.startswith("joint:") or name not in positions
                or key in changes or key.rsplit(":",1)[0] in changes
                or entry.get("mode")!="switch" or entry.get("requested")!=name
                or entry.get("joint")!=name or entry.get("role")!=role
                or entry.get("channel")!=channel or entry.get("sharedSwitch")
                or entry.get("pairedFrom") or entry.get("contact")):
            return False
        sources.add(key)
    return len(sources)==4


def _steady_daytime(index,row,split):
    """Prove both running lights keep their native steady modes.

    A controller can list a lamp even when its instruction turns it off.
    Accept the observed single-step day and position programs only. The
    separate indicator pass verifies its two blink programs independently.
    """
    pair = tuple(hash32(name) for name in _DRL_CONTACTS)
    levels = {DAY_COMMAND:_ON, POSITION_COMMAND:2<<16, _SHARED:2<<16, _AUX_COMMAND:0}
    seen = set()
    for rule in row.rules:
        action,ids = index.controls[rule]
        if not any(k in ids for k in pair):
            continue
        if split and action in _SIDE.values():
            expected = pair[0] if action==_SIDE["l"] else pair[1]
            if tuple(k for k in ids if k in pair)!=(expected,):
                return False
        elif (action not in levels or any(ids.count(k)!=1 or
                index.steps.get((rule,k))!=(levels[action],) for k in pair)):
            return False
        if action in seen:
            return False
        seen.add(action)
    return {DAY_COMMAND,POSITION_COMMAND}<=seen and (not split or set(_SIDE.values())<=seen)


def _separate_rules(index, row, front=()):
    """Prove that removing the secondary pulse retains both normal input paths."""
    if not _steady_daytime(index,row,True):
        return {}
    changed = {}
    points = [p for code in row.sets for p in index.sets[code]]
    points.extend(front)
    for side,command in _SIDE.items():
        indicator = hash32(f"indicator_{side}f"+("1" if front else ""))
        daytime = hash32(f"drlight_{side}f")
        for key,kind in ((indicator,_SIGNAL),(daytime,_DAYTIME)):
            matches = [p for p in points if p.joint==key]
            if len(matches)!=1 or matches[0].logical!=key or matches[0].kind!=kind:
                return {}
        if index.commands(row,indicator)!=(command,):
            return {}
        candidates = [k for k in row.rules if index.controls[k][0]==command]
        if len(candidates)!=1 or candidates[0] not in index.turn_rules:
            return {}
        key, = candidates
        head,links = index.turn_rules[key]
        targets = tuple(u("I",link,0) for link,_ in links)
        if (targets!=index.controls[key][1] or targets.count(indicator)!=1 or targets.count(daytime)!=1
                or any(step!=(_COMBINED if target==daytime else _BLINK)
                       for target,(_,step) in zip(targets,links))):
            return {}
        changed[key] = head,tuple(item for target,item in zip(targets,links) if target!=daytime)
    return changed


def _same_axis(first, second):
    a,b = (struct.unpack_from("<4f",point.record,32) for point in (first,second))
    return (.999<math.hypot(*a)<1.001 and .999<math.hypot(*b)<1.001 and
            abs(sum(x*y for x,y in zip(a,b)))>=.99999*math.hypot(*a)*math.hypot(*b))


def front_pair(index,row,source=None):
    """Reuse only an unambiguous original pair on the first spare turn steps.

    Select once from the user's catalogue. Reopening a package addresses its
    single recorded set directly. No search runs in the game or on each frame.
    """
    if not row:
        return None
    points = [p for code in row.sets for p in index.sets[code]]
    front = {hash32("indicator_"+side+"f"+end) for side in "lr" for end in ("","1","2")}
    glass = {hash32("headlight_"+side+"_glass") for side in "lr"}
    if (any(k in front or k in glass for p in points for k in (p.logical,p.joint))
            or any(index.commands(row,key) for key in glass)):
        return None
    axes = {}
    for side in "lr":
        tags = [hash32("indicator_"+side+"f"+end) for end in ("","1","2")]
        order = [t for k in row.rules if index.controls[k][0]==_SIDE[side]
                 for t in index.controls[k][1] if t in tags]
        if not order or order[0]!=tags[1]:
            return None
        beam = hash32("headlight_"+side)
        low = [p for p in points if p.joint==beam]
        if len(low)!=1 or low[0].kind!=MAIN_BEAM_KIND:
            return None
        axes[tags[1]] = low[0]
    choices = {}
    for code in index.sets if source is None else (source,):
        group = index.sets.get(code)
        if code in row.sets or not group or any(p.kind!=_SIGNAL for p in group):
            continue
        take = tuple(p for key in axes for p in group if p.joint==key)
        if (len(take)!=2 or tuple(p.joint for p in take)!=tuple(axes)
                or take[0].variant!=take[1].variant
                or any(p.logical!=p.joint or any(p.offset) or not _same_axis(p,axes[p.joint])
                       for p in take)):
            continue
        header = index.headers[code]
        choices.setdefault((header[:8],header[12:],take),(code,take))
    if len(choices)==1:
        code,pair = next(iter(choices.values()))
        if _separate_rules(index,row,pair):
            return code,pair
    return None


def _front_sources(switches,owners,positions,config):
    from front_contacts import CONTACTS
    if (config.get("import_mode")=="manual" or (config.get("lighting") or {}).get("changes")
            or any(config.get(k) for k in ("light_positions","headlamp_aim","inactive_lamp_edits"))):
        return False
    channels = set()
    for i,side in enumerate("lr"):
        for stem,end,role,ch in (("indicator_","f","indicator",5),("drlight_","f","daytime",14),
                                 ("headlight_","","low",1)):
            name = stem+side+end
            contact = name+"1" if role=="indicator" else None
            joint = CONTACTS[contact] if contact else name
            key = owners.get(joint)
            signal = switches.get(key,{})
            if (not key or key.startswith("joint:") or joint not in positions
                    or signal.get("mode")!="switch" or signal.get("role")!=role
                    or signal.get("requested")!=name or signal.get("joint")!=joint
                    or signal.get("contact")!=contact or signal.get("channel") not in (None,ch+i)
                    or signal.get("sharedSwitch") or signal.get("pairedFrom")):
                return False
            channels.add(signal.get("channel") is not None)
    return len(channels)==1


def _neutral_sources(switches, owners, positions, config):
    """Do not recolour a shared contact if any contributing surface is unproven."""
    if config.get("import_mode")=="manual":
        return False
    changes = (config.get("lighting") or {}).get("changes",{})
    for i,name in enumerate(_DRL_CONTACTS):
        primary = owners.get(name)
        if (not primary or primary.startswith("joint:") or name not in positions or primary not in switches
                or switches[primary].get("joint")!=name
                or any("joint:"+name in config.get(field,{}) for field in
                       ("light_positions","headlamp_aim","inactive_lamp_edits"))):
            return False
        group = getattr(owners,"members",{}).get(name,(primary,))
        if primary not in group or any(k not in switches or switches[k].get("joint")!=name for k in group):
            return False
        for key,entry in switches.items():
            if name not in (entry.get("joint"),entry.get("requested")):
                continue
            if (entry.get("neutralDaytime") is not True or entry.get("mode")!="switch"
                    or entry.get("joint")!=name or entry.get("requested")!=name
                    or entry.get("role")!="daytime" or entry.get("channel") not in (None,14+i)
                    or bool(entry.get("sharedSwitch"))!=(key not in group)
                    or key in changes or key.rsplit(":",1)[0] in changes):
                return False
    return True


def _white_daytime(index,row,split,source=None):
    """Match only the two measured native presets on an independent daytime pair.

    Resolve a reference set once during compilation. During session assembly
    read only that set. Preserve each fitted location, axis and electrical key.
    """
    tags = tuple(hash32(name) for name in _DRL_CONTACTS)

    def paired(points,variant):
        result = {}
        for point in points:
            key = point.joint
            if key not in tags:
                continue
            if (point.logical!=key or key in result or point.kind!=_DAYTIME or point.variant!=variant
                    or any(point.offset) or len(point.record)!=64
                    or struct.unpack_from("<IIQI",point.record)!=(key,key,_DAYTIME,variant)):
                return None
            result[key] = point.record
        return result if len(result)==2 else None

    sets = [code for code in row.sets if any(p.joint in tags for p in index.sets[code])]
    if len(sets)!=1 or not (original:=paired(index.sets[sets[0]],_WARM_DRL)):
        return None
    if not _steady_daytime(index,row,split):
        return None
    choices = []
    for code in index.sets if source is None else (source,):
        white = paired(index.sets.get(code,()),_WHITE_DRL)
        if (not white or code in row.sets or any(
                white[t][:16]!=original[t][:16] or white[t][20:32]!=original[t][20:32]
                or white[t][48:]!=original[t][48:] for t in tags)):
            continue
        choices.append((code,sets[0],{t:original[t][:16]+white[t][16:20]+original[t][20:] for t in tags}))
    return choices[0] if len(choices)==1 else None


def _private_rules(index, row, blocks, unique, add, addrow, front=()):
    variants = _separate_rules(index,row,front)
    if not variants or [blocks[i-1][0] for i in (17,106,123)]!=[_STEP,_CONTROL,_BINDING]:
        raise ValueError("Incompatible separate daytime and indicator controls")
    private,targets = {},[]
    for key in row.rules:
        if key not in variants:
            targets.append(key)
            continue
        old,items = variants[key]
        new = unique(key)
        if new in index.controls or new in index.sets or new in private:
            raise ValueError("Ambiguous private light controller")
        # A foreign binding's step pointer refers to another pool even if
        # its numeric offset is in range. Re-encode every level privately.
        head = bytearray(old)
        struct.pack_into("<I",head,8,new)
        links = b"".join(item+struct.pack("<Q",add(17,step)) for item,step in items)
        record = bytes(head)+struct.pack("<IIQ",len(items),len(items),add(123,links))
        addrow(106,record)
        private[new] = record,items
        targets.append(new)
    return tuple(targets),private


# Rear side-marker sprites in the same verified controller catalogue as
# turn and daytime lights. These are type, variant and command identifiers.
# Front markers, unrecognised optics and mixed controllers remain intact.
_REAR_MARKER = (0xb852aeb4c73a422c,0x9872324c)
_MARKER_COMMAND = 0x5cfa68c9
_MARKER = re.compile(r"marker_([lr])s([1-9][0-9]?)?")
_REAR_TURNS = {"indicator_lr","indicator_rr"}


def _marker_pairs(layout, free):
    """Match bilateral leaves on a single fixed body or rear bumper."""
    candidates = defaultdict(list)
    for name,parent,_ in layout:
        if _MARKER.fullmatch(name):
            candidates[name].append(parent)
    for left,parents in candidates.items():
        right = left.replace("_ls","_rs")
        if (right==left or left not in free or right not in free or len(parents)!=1
                or candidates.get(right)!=parents):
            continue
        i = parents[0]
        if not isinstance(i,int) or not 0<=i<len(layout):
            continue
        # A marker attached to a moving lid must retain its light regardless
        # of its clearance in the closed pose.
        while 0<=i<len(layout) and re.fullmatch(r"(?:bodyshell[0-9]*|bumper_r)",layout[i][0]):
            parent = layout[i][1]
            if not isinstance(parent,int) or not 0<=parent<i:
                break
            i = parent
        if layout[i][0]=="chassis":
            yield left,right


def _rear_replaced(switches, positions, owners, config):
    """Require imported, switched tail and turn surfaces on both sides."""
    if (config.get("import_mode")=="manual" or (config.get("lighting") or {}).get("changes")
            or any(config.get(k) for k in ("light_positions","headlamp_aim","inactive_lamp_edits"))):
        return False
    for side in "lr":
        for name,role in (("indicator_"+side+"r","indicator"),("taillight_"+side,"tail")):
            key = owners.get(name)
            item = switches.get(key,{})
            if (not key or key.startswith("joint:") or name not in positions
                    or item.get("mode")!="switch" or item.get("role")!=role
                    or item.get("requested")!=name or item.get("joint")!=name
                    or item.get("sharedSwitch") or item.get("pairedFrom") or item.get("contact")):
                return False
    return True


def _marker_set(index,row,markers):
    """Resolve exclusive physical sprites without changing a switch or a shared set."""
    lights = [(code,p) for code in row.sets for p in index.sets[code]]
    for side in "lr":
        tail = hash32("taillight_"+side)
        turn = hash32("indicator_"+side+"r")
        turns = [p for _,p in lights if turn==p.joint]
        if (sum(p.joint==p.logical==tail and p.kind==_TAIL for _,p in lights)!=1
                or index.commands(row,tail).count(_SHARED)!=1 or len(turns)!=1
                or turns[0].logical!=turn or turns[0].kind!=_SIGNAL
                or not _live(index,row,turns[0],side)):
            return None
    ids = {hash32(n) for n in markers}
    matches = [(k,p) for k,p in lights if p.joint in ids or p.logical in ids]
    if (len(ids)!=len(markers) or len(matches)!=len(markers) or {p.joint for k,p in matches}!=ids
            or len({k for k,p in matches})!=1):
        return None
    code = matches[0][0]
    if (any(p.joint!=p.logical or (p.kind,p.variant)!=_REAR_MARKER
            or any(p.offset) or index.commands(row,p.logical)!=(_MARKER_COMMAND,)
            for _,p in matches)):
        return None
    return code,ids


def profile(donor, bones, switches, positions, owners, config, archive=None, *,
            daytime_replacements=None, free_markers=()):
    """Describe fitted contacts, including the active anchors of split lamps.

    Only generate rules for imported switched surfaces. An absent mapping
    is not in itself permission to discard a physical light. An explicit
    edit on a separate projector always wins over automatic consolidation.
    """
    present = {b["name"] for b in bones if _side(b["name"])}
    active, added, lenses = set(),{},[]
    unfitted = getattr(owners,"unfitted",())
    unresolved = set()
    for decision in switches.values():
        if decision.get("mode")!="switch":
            continue
        name = decision.get("contact") or decision["joint"]
        if not name or not _side(name):
            continue
        if decision.get("contact"):
            if name in present or name in added:
                raise ValueError("Duplicate generated lamp contact")
            added[name] = decision["joint"]
            if decision.get("lensLookup") is True:
                lenses.append(name)
        elif name not in positions or name in unfitted:
            # Fitted donor coordinates are only a preview fallback. A switched
            # chip cannot displace another light without a real source origin.
            unresolved.add(name)
            continue
        active.add(name)
    import headlamp_lenses
    shared = headlamp_lenses.fitted(switches,positions,owners,config)
    if not active and not shared:
        return None
    protected = set()
    for name in present-active:
        if (name in unresolved or (name in owners and not owners[name].startswith("joint:")) or
                any("joint:"+name in config.get(field,{}) for field in
                    ("light_positions","headlamp_aim","inactive_lamp_edits")) or
                any(item.get("requested")==name and item.get("mode")!="switch"
                    for item in switches.values())):
            protected.add(name)
    profile = dict(revision=2 if added else 1,present=sorted(present),active=sorted(active),
                   added=added,protected=sorted(protected))
    if lenses:
        profile.update(revision=3,lensContacts=sorted(lenses))
    if daytime_replacements:
        profile.update(revision=4,daytimeReplacements=dict(daytime_replacements))
        validate(profile)
        _check_daytime([(b["name"],b["parent"],None) for b in bones],daytime_replacements)
        for primary,extra in daytime_replacements.items():
            source = owners.get(primary,"")
            item = switches.get(source,{})
            if (not source or source.startswith("joint:") or item.get("mode")!="switch"
                    or item.get("role")!="daytime" or item.get("joint")!=primary
                    or extra in positions or extra in owners
                    or any(v.get("requested")==extra or v.get("joint")==extra for v in switches.values())
                    or any("joint:"+extra in config.get(field,{}) for field in
                           ("light_positions","headlamp_aim","inactive_lamp_edits"))):
                raise ValueError("Unfitted or protected auxiliary daytime lamp")
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
    except (OSError,ValueError,KeyError):
        if added or daytime_replacements:
            raise
        return None
    if row is None:
        if added or daytime_replacements:
            raise ValueError("Generated lamp contact has no verified controller")
        return None
    if (profile["revision"] in (1,2) and _DEDICATED.keys()<=active
            and _separate_sources(switches,owners,positions,config) and _separate_rules(index,row)):
        profile.update(revision=5,separateIndicators=True)
    if any(n.startswith(("indicator_lf","indicator_rf")) for n in added):
        from front_contacts import CONTACTS
        chosen = front_pair(index,row)
        if (profile["revision"]!=2 or added!=CONTACTS or not chosen
                or not _front_sources(switches,owners,positions,config)):
            raise ValueError("Unverified generated front contacts")
        profile.update(revision=7,separateIndicators=True,frontSet=chosen[0])
    if (free_markers and profile["revision"] in (1,2,5,7) and _REAR_TURNS<=active
            and _rear_replaced(switches,positions,owners,config)):
        locked = set(positions).union(owners)
        for signal in switches.values():
            locked.update(signal.get(k) for k in ("joint","requested","contact"))
        layout = [(b["name"],b.get("parent"),None) for b in bones]
        matches = [pair for pair in _marker_pairs(layout,set(free_markers)-locked)
                   if _marker_set(index,row,pair)]
        # Avoid guessing between alternative trim sets or repeated markers.
        if len(matches)==1:
            profile.update(revision=7 if "frontSet" in profile else 6,rearMarkers=list(matches[0]),
                           separateIndicators=profile.get("separateIndicators",False))
    if (profile["revision"] in (1,2,5,6,7) and set(_DRL_CONTACTS)<=active
            and _neutral_sources(switches,owners,positions,config)):
        split = profile.get("separateIndicators",False)
        if match:=_white_daytime(index,row,split):
            profile.update(revision=8,whiteDaytimeSet=match[0],separateIndicators=split)
    if shared and (choice:=headlamp_lenses.optics(index,row,bones=bones)):
        profile.update(baseRevision=profile["revision"],revision=9,sharedLensSet=choice[0])
    elif not active:
        return None
    if added and "frontSet" not in profile and index.mirror_set is not None:
        source = index.mirror_set
        if source not in row.sets and len(index.sets[source])>len(added):
            # Adding a whole stock bank can wake previously unbound joints.
            # Revisions through 9 still reproduce their original catalogues.
            profile.update(mirrorBase=profile["revision"],revision=10,mirrorSet=source)
    offsets = {d["contact"]:d["emitterOffset"] for d in switches.values()
               if d.get("mode")=="switch" and d.get("contact") and "emitterOffset" in d}
    if offsets:
        profile.update(emitterBase=profile["revision"],revision=11,emitterOffsets=offsets)
    attach,omit = _changes(index,row,profile)
    changed = (attach or omit or added or profile.get("separateIndicators")
               or "whiteDaytimeSet" in profile or "sharedLensSet" in profile)
    return profile if changed else None


def validate(profile):
    # Preserve the exact versioned validation rules of pre-existing profiles.
    # A basic profile can also describe a shared lens without any side lamps.
    if isinstance(profile,dict) and profile.get("revision")==11:
        base = profile.copy()
        offsets = base.pop("emitterOffsets",None)
        revision = base.pop("emitterBase",None)
        if (type(base["revision"]) is not int or type(revision) is not int or not 2<=revision<=10
                or "frontSet" in base or not isinstance(offsets,dict) or not offsets):
            raise ValueError("Invalid moving mirror emitter profile")
        base["revision"] = revision
        validate(base)
        # Match the compact native coordinate envelope. Only a fitted spare
        # insert can receive a new optical offset. Never a real donor lamp.
        for contact,offset in offsets.items():
            if (contact not in base["added"] or not isinstance(offset,list) or len(offset)!=3
                    or any(type(v) not in (int,float) or not -4.<=v<=4. for v in offset)):
                raise ValueError("Invalid moving mirror emitter offset")
    elif isinstance(profile,dict) and profile.get("revision")==10:
        base = profile.copy()
        source = base.pop("mirrorSet",None)
        revision = base.pop("mirrorBase",None)
        if (type(base["revision"]) is not int or type(source) is not int or not 0<source<2**32
                or type(revision) is not int or revision not in (2,3,4,5,6,8,9)
                or "frontSet" in base or not base.get("added")):
            raise ValueError("Invalid isolated mirror profile")
        base["revision"] = revision
        validate(base)
    elif isinstance(profile,dict) and profile.get("revision")==9:
        base = profile.copy()
        source = base.pop("sharedLensSet",None)
        revision = base.pop("baseRevision",None)
        if (type(base["revision"]) is not int or type(source) is not int or not 0<source<2**32
                or type(revision) is not int or not 1<=revision<=8 or (revision==1 and base.get("added"))):
            raise ValueError("Invalid shared headlamp profile")
        base["revision"] = revision
        _validate(base,allow_empty=revision==1)
    else:
        _validate(profile)


def _validate(profile, *, allow_empty=False):
    fields = {"revision","present","active","protected","added"}
    if isinstance(profile,dict) and profile.get("revision")==3:
        fields.add("lensContacts")
    if isinstance(profile,dict) and profile.get("revision")==4:
        fields.add("daytimeReplacements")
    if isinstance(profile,dict) and profile.get("revision") in (5,6,7,8):
        fields.add("separateIndicators")
    if isinstance(profile,dict) and profile.get("revision") in (7,8):
        if profile["revision"]==7 or "frontSet" in profile:
            fields.add("frontSet")
        if "rearMarkers" in profile:
            fields.add("rearMarkers")
        if profile["revision"]==8:
            fields.add("whiteDaytimeSet")
    if isinstance(profile,dict) and profile.get("revision")==6:
        fields.add("rearMarkers")
    if (not isinstance(profile,dict) or profile.keys()!=fields or type(profile["revision"]) is not int
            or profile["revision"] not in (1,2,3,4,5,6,7,8) or not isinstance(profile["added"],dict)
            or (profile["revision"] in (2,3) and not profile["added"])):
        raise ValueError("Invalid vehicle light circuit profile")
    for field in ("present","active","protected"):
        values = profile[field]
        if (not isinstance(values,list) or len(values)>24
                or any(not isinstance(n,str) or not _side(n) for n in values)
                or values!=sorted(set(values))):
            raise ValueError("Invalid physical light contact list")
    present,active,protected = (set(profile[q]) for q in ("present","active","protected"))
    added = profile["added"]
    if ((not active and not allow_empty) or present.intersection(added) or protected & active
            or not protected<=present or not added.keys()<=active
            or not active<=present.union(added) or len(added)>2):
        raise ValueError("Inconsistent vehicle light contacts")
    if profile["revision"]==8:
        if (type(profile["whiteDaytimeSet"]) is not int or not 0<profile["whiteDaytimeSet"]<2**32
                or not set(_DRL_CONTACTS)<=active or type(profile["separateIndicators"]) is not bool):
            raise ValueError("Invalid neutral daytime contact profile")
    if "frontSet" in profile:
        from front_contacts import CONTACTS
        if (added!=CONTACTS or profile["separateIndicators"] is not True
                or type(profile["frontSet"]) is not int or not 0<profile["frontSet"]<2**32
                or any(n.startswith(("indicator_lf","indicator_rf")) for n in present)
                or not {"drlight_lf","drlight_rf"}<=active):
            raise ValueError("Invalid generated front contacts")
    else:
        from mirror_contacts import mirror_glass_names
        for contact,leaf in added.items():
            side = _side(contact)
            if (not re.fullmatch(r"indicator_[lr]m1?",contact) or
                    leaf not in mirror_glass_names(side)):
                raise ValueError("Invalid generated mirror contact")
    if "rearMarkers" in profile:
        pair = profile["rearMarkers"]
        if (not isinstance(pair,list) or len(pair)!=2
                or any(not isinstance(n,str) or not _MARKER.fullmatch(n) for n in pair)
                or pair[0]>=pair[1] or pair[0].replace("_ls","_rs")!=pair[1]
                or not _REAR_TURNS<=active or type(profile["separateIndicators"]) is not bool):
            raise ValueError("Invalid rear marker contacts")
    if profile["revision"]==5 or (profile.get("separateIndicators") and "frontSet" not in profile):
        if profile["separateIndicators"] is not True or not _DEDICATED.keys()<=active:
            raise ValueError("Missing independent front lamp assemblies")
    if profile["revision"]==3:
        keys = profile["lensContacts"]
        if (not isinstance(keys,list) or not 1<=len(keys)<=len(added)
                or any(not isinstance(n,str) or n not in added for n in keys)
                or keys!=sorted(set(keys)) or len(set(added.values()))!=len(added)):
            raise ValueError("Invalid mirror lens contacts")
    if profile["revision"]==4:
        pairs = profile["daytimeReplacements"]
        if (not isinstance(pairs,dict) or not 1<=len(pairs)<=2
                or any(not isinstance(n,str) or not _FRONT.fullmatch(n) or n not in active
                       or not isinstance(m,str) or not _AUXILIARY.fullmatch(m)
                       for n,m in pairs.items())
                or len(set(pairs.values()))!=len(pairs)):
            raise ValueError("Invalid auxiliary daytime contacts")


def _daytime_omission(index, row, primary, extra):
    """Keep control rules and all trim records except one redundant physical point."""
    def direct(name):
        key = hash32(name)
        points = [(code,p) for code in row.sets for p in index.sets[code] if p.joint==key]
        if len(points)!=1 or points[0][1].logical!=key or points[0][1].kind!=_DAYTIME:
            raise ValueError("Ambiguous physical daytime contact")
        return points[0]

    base,a = direct(primary)
    code,b = direct(extra)
    commands = index.commands(row,b.logical)
    controls = index.commands(row,a.logical)
    common = {POSITION_COMMAND,DAY_COMMAND}
    if (base!=code or a.variant!=b.variant or a.offset!=b.offset or any(a.offset)
            or not _live(index,row,a,_side(primary))
            or len(set(commands))!=len(commands) or len(set(controls))!=len(controls)
            or not common<=set(commands)<=set(controls)
            or not set(commands)<=common|{_SHARED,_AUX_COMMAND}
            or any(p.kind!=_DAYTIME for p in index.sets[code])):
        raise ValueError("Auxiliary daytime lamp has distinct controls or projection")
    return code,b.joint


def shared_daytime(donor, switches, config, archive=None, *, joints=None):
    """Reuse an independent white DRL circuit for a second neutral LED surface.

    Some housings switch off on their own turn cycle. Others switch colour
    or carry the pulse themselves. Only the former (or a steady pair without
    turn inputs) can also drive an unlabelled white outline.
    """
    if (not donor or config.get("import_mode")=="manual" or
            (config.get("lighting") or {}).get("changes") or any(config.get(k) for k in
            ("light_positions","headlamp_aim","inactive_lamp_edits"))):
        return {}
    tagged = {}
    for key,entry in switches.items():
        name = entry.get("joint")
        if name not in _DEDICATED:
            continue
        if name in tagged or (name in _DRL_CONTACTS and not entry.get("neutralDaytime")):
            return {}
        tagged[name] = key
    if not _separate_sources(switches, tagged, tagged, config):
        return {}
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
        if not row:
            return {}
        present = {hash32(n) for n in joints} if joints is not None else None
        steady = _steady_daytime(index,row,False)
        if not steady and not _steady_daytime(index,row,True):
            return {}
        points = [p for code in row.sets for p in index.sets[code]]
        for side,turn in _SIDE.items():
            daytime = hash32(f"drlight_{side}f")
            indicator = hash32(f"indicator_{side}f")
            for key,kind in ((daytime,_DAYTIME),(indicator,_SIGNAL)):
                # One physical set can also list alternate trim. A mount
                # outside this skeleton cannot drive a second surface here.
                selected = [p for p in points if p.joint==key or
                            (p.logical==key and (present is None or p.joint in present))]
                if len(selected)!=1:
                    return {}
                point, = selected
                if point.logical!=key or point.joint!=key or point.kind!=kind:
                    return {}
                if key==daytime and point.variant!=_WHITE_DRL:
                    return {}
            rules = [r for r in row.rules if index.controls[r][0]==turn]
            if len(rules)!=1 or index.commands(row,indicator)!=(turn,):
                return {}
            rule, = rules
            if (index.steps.get((rule,indicator))!=struct.unpack("<I",_BLINK)
                    or (not steady and index.steps.get((rule,daytime))!=(0,))):
                return {}
    except (OSError,ValueError,KeyError):
        return {}
    return {name:name for name in _DRL_CONTACTS}


def secondary_daytime(donor, bones, archive=None):
    """Resolve two unused, non-blinking daytime sockets by parent assembly."""
    layout = [(b["name"],b.get("parent"),None) for b in bones]
    paired = _daytime_pair(layout)
    if not paired:
        return {}
    try:
        index = catalogue(archive)
        row = resolve_installed(index,donor,archive)
        if not row:
            return {}
        from lamp_catalog import _DAY_ANCHORS
        for primary,extra in paired.items():
            code,joint = _daytime_omission(index,row,primary,extra)
            point = next(p for p in index.sets[code] if p.joint==joint)
            if extra not in _DAY_ANCHORS.get(point.variant,()):
                return {}
    except (OSError,ValueError,KeyError):
        return {}
    return paired


def _replaces_turn(index, row, point, target, side):
    """Prove every command of the retired physical lamp still has a destination.

    A controller can address several outputs under the same command with
    different instruction streams. In particular a daytime output can be
    explicitly dark on a turn. A command name alone is insufficient.
    """
    old = index.commands(row, point.logical)
    new = index.commands(row, target.logical)
    blink = _SIDE[side]
    if (blink not in old or len(old) != len(set(old)) or len(new) != len(set(new))
            or set(old) - {blink, _SHARED, POSITION_COMMAND, DAY_COMMAND, _AUX_COMMAND}
            or not set(old) <= set(new)):
        return False
    for rule in row.rules:
        command, targets = index.controls[rule]
        if point.logical not in targets:
            continue
        if targets.count(target.logical) != 1:
            return False
        # Flat command tables (no instruction links) use the ordinary
        # controller. A malformed native link has an explicit empty tuple.
        before = index.steps.get((rule,point.logical))
        after = index.steps.get((rule,target.logical))
        if before is None and after is None:
            continue
        if not before or not after:
            return False
        if command == blink:
            expected = _COMBINED if target.kind == _DAYTIME else _BLINK
            if (any(v != int.from_bytes(_BLINK, "little") for v in before)
                    or any(v != int.from_bytes(expected, "little") for v in after)):
                return False
        elif before != after:
            return False
    return True


def _changes(index, row, profile):
    """Prove a substitute before removing an old visual signal on the same side."""
    validate(profile)
    added = profile["added"] if "frontSet" not in profile else {}
    if "frontSet" in profile and not front_pair(index,row,profile["frontSet"]):
        raise ValueError("Missing or incompatible physical front pair")
    if any(index.additions(row,n) is None for n in added):
        raise ValueError("Mirror controller or physical set is incompatible")
    attach = bool(added and index.mirror_set not in row.sets)
    controlled = profile.get("mirrorSet")
    if controlled is not None and (not attach or controlled!=index.mirror_set
                                   or len(index.sets[controlled])<=len(added)):
        raise ValueError("Changed or non-exclusive shared mirror bank")
    active = set(profile["active"])
    present = set(profile["present"])
    names = {hash32(n):n for n in present.union(added)}
    mapped = defaultdict(list)
    for code in row.sets+((index.mirror_set,) if attach else ()):
        for pt in index.sets[code]:
            name = names.get(pt.joint)
            if code==controlled and name not in added:
                continue
            if name and _live(index,row,pt,_side(name)):
                mapped[name].append((code,pt))
    if any(len(mapped[name])!=1 for name in added):
        raise ValueError("Conflicting physical mirror circuits")
    # Keep one physical source for each actual cluster. Numbered repeaters
    # are not duplicates when their individual chips are present. A combined
    # DRL can take the front indicator only if the same side command drives it.
    covered = defaultdict(list)
    for name in active:
        if len(mapped[name])!=1:
            continue
        _,point = mapped[name][0]
        if match:=_INDICATOR.fullmatch(name):
            if point.kind==_SIGNAL:
                covered[match.groups()].append(point)
        elif point.kind==_DAYTIME and not profile.get("separateIndicators"):
            # A private split controller removes the turn pulse here.
            covered[_side(name),"f"].append(point)
    omit = defaultdict(set)
    for name in present-active-set(profile["protected"]):
        match = _INDICATOR.fullmatch(name)
        if (not match or match.groups() not in covered or len(mapped[name])!=1):
            continue
        code,point = mapped[name][0]
        if (point.kind==_SIGNAL and point.logical==point.joint and
                all(x.kind==_SIGNAL for x in index.sets[code]) and
                any(_replaces_turn(index, row, point, target, match[1])
                    for target in covered[match.groups()])):
            omit[code].add(point.joint)
    for primary,extra in profile.get("daytimeReplacements",{}).items():
        code,point = _daytime_omission(index,row,primary,extra)
        omit[code].add(point)
    if "rearMarkers" in profile:
        matched = _marker_set(index,row,profile["rearMarkers"])
        if not matched:
            raise ValueError("Changed rear marker controller")
        code,points = matched
        omit[code].update(points)
    return attach,dict(omit)


def _packed(values):
    return struct.pack(f"<{len(values)}I",*values)


def link(stock, blocks, part, profile, donor, archive, unique, add, addrow, copy_array):
    """Clone the affected main-part circuit and only proven combined turn rules.

    A whole missing verified set is reusable, unless some of its entries
    would expose another visual contact. For an overlapping subset copy
    only the surviving descriptors into a new private typed record. Never
    repoint a shared set, mutate shared commands or edit the archive.
    """
    if [blocks[i-1][0] for i in (42,54,63,113)]!=[_CIRCUIT,_ARRAY,_LAMP,_SET]:
        raise ValueError("Unexpected light pools")
    index = catalogue(archive)
    row = resolve_installed(index,donor,archive)
    if row is None or u("I",part,12)!=_PRIMARY:
        raise ValueError("Missing or ambiguous vehicle light circuit")
    attach,omit = _changes(index,row,profile)
    replacements = {}
    for contact,offset in profile.get("emitterOffsets",{}).items():
        # Additions has proved the exact paired bank, electrical side, descriptor
        # width and orientation. Only the local translation of a private copy
        # changes. The joint keeps its original deformation and rest position.
        p = index.additions(row,contact)
        if not p or p.joint in omit.get(index.mirror_set,()):
            raise ValueError("No exclusive physical mirror insert")
        record = bytearray(p.record)
        struct.pack_into("<4f",record,48,*offset,offset[0])
        replacements.setdefault(index.mirror_set,{})[p.joint] = bytes(record)
    if "whiteDaytimeSet" in profile:
        choice = _white_daytime(index,row,profile["separateIndicators"],profile["whiteDaytimeSet"])
        if not choice:
            raise ValueError("Changed or incompatible daytime light pair")
        _,daytime,variants = choice
        replacements[daytime] = variants
    if "sharedLensSet" in profile:
        import headlamp_lenses
        choice = headlamp_lenses.optics(index,row,source=profile["sharedLensSet"])
        if not choice or choice[1] in replacements or choice[1] in omit:
            raise ValueError("Changed or conflicting headlamp optical group")
        _,beam,variants = choice
        replacements[beam] = variants
    if not (attach or omit or profile.get("separateIndicators") or replacements):
        return None
    old = next((r for k,r in _records(stock,blocks,_CIRCUIT,80) if k==row.key),None)
    links = _ids(stock,blocks,part,48)
    if (links.count(row.key)!=1 or not old or _ids(stock,blocks,old,16)!=row.sets
            or _ids(stock,blocks,old,48)!=row.rules):
        raise ValueError("Wrong main part for light circuit")
    updated, private = [],{}
    front = ()
    extra = (index.mirror_set,) if attach else ()
    if "frontSet" in profile:
        code,front = front_pair(index,row,profile["frontSet"])
        extra = (code,)
    for code in row.sets+extra:
        if code==profile.get("frontSet"):
            points = [p.record for p in front]
        elif code==profile.get("mirrorSet"):
            # Only the actual inserts have newly granted physical emitters.
            # Existing sources and electrical rules are never repurposed here.
            wanted = {hash32(n) for n in profile["added"]}
            variants = replacements.get(code,{})
            points = [variants.get(p.joint,p.record) for p in index.sets[code] if p.joint in wanted]
            if len(points)!=len(profile["added"]):
                raise ValueError("Missing or repeated mirror source")
        elif code in omit or code in replacements:
            lights = index.sets[code]
            rejected = omit.get(code,())
            variants = replacements.get(code,{})
            # A second physical record can share a joint while its other
            # logical ID powers a separate position light. Keep that record.
            points = [variants.get(p.joint,p.record)
                      for p in lights if not (p.joint==p.logical and p.joint in rejected)]
        else:
            updated.append(code)
            continue
        if not points:
            continue
        new = unique(code)
        if new in index.sets or new in index.controls:
            raise ValueError("Ambiguous private signal identity")
        header = bytearray(index.headers[code])
        struct.pack_into("<I",header,8,new)
        header.extend(struct.pack("<IIQ",len(points),len(points),add(63,b"".join(points))))
        addrow(113,header)
        private[new] = bytes(header),tuple(points)
        updated.append(new)
    rules,controls = row.rules,{}
    if profile.get("separateIndicators"):
        rules,controls = _private_rules(index,row,blocks,unique,add,addrow,front)
    key = unique(row.key)
    if (not updated or len(set(updated))!=len(updated) or key in index.sets or key in index.controls
            or key in links):
        raise ValueError("Invalid private light circuit")
    clone = bytearray(old)
    struct.pack_into("<I",clone,8,key)
    struct.pack_into("<IIQ",clone,16,len(updated),len(updated),add(54,_packed(updated)))
    if controls:
        struct.pack_into("<IIQ",clone,48,len(rules),len(rules),add(54,_packed(rules)))
    addrow(42,clone)
    copy_array(part,56,row.key,key)
    return (u("I",part,8),tuple(key if k==row.key else k for k in links),key,bytes(clone),
            tuple(updated),private,rules,controls)


def verify(body, blocks, checks):
    """Read back the effective chain of private records after pool repacking."""
    parts,rows,sets,controls = {},{},{},{}
    for part,_,key,_,_,extra,_,turns in checks:
        controls.update(dict.fromkeys(turns))
        parts[part] = rows[key] = None
        sets.update(dict.fromkeys(extra))
    for targets,kind,stride in ((parts,_PART,72),(rows,_CIRCUIT,80),(sets,_SET,40),
                                (controls,_CONTROL,160)):
        if not targets:
            continue
        for key,data in _records(body,blocks,kind,stride):
            if key in targets:
                if targets[key] is not None:
                    raise ValueError("Duplicate private lighting record")
                targets[key] = data
    for part,links,key,expected,updated,private,rules,turns in checks:
        for code,(header,expected_links) in turns.items():
            if controls[code]!=header:
                raise ValueError("Invalid private lighting controller")
            bindings = _array(body,blocks,header,144,_BINDING,24)
            if _turn_rule(body,blocks,header,bindings)!=(header[:144],expected_links):
                raise ValueError("Invalid private lighting command bindings")
        if (parts[part] is None or _ids(body,blocks,parts[part],48)!=links or
                rows[key]!=expected or _ids(body,blocks,rows[key],16)!=updated
                or _ids(body,blocks,rows[key],48)!=rules):
            raise ValueError("Private lighting linkage failed")
        for code,(header,points) in private.items():
            if (sets[code]!=header or _array(body,blocks,sets[code],24,_LAMP,64)!=points):
                raise ValueError("Invalid private lighting descriptors")


def check_contacts(profile, layout, data, sk, ptr):
    """Verify native contact identities, then return the original mechanical layout."""
    from mirror_contacts import _keys
    from plate_attachments import lookup
    validate(profile)
    names = [name for name,_,_ in layout]
    primary = profile["revision"] != 1
    expected = profile["present"]+list(profile["added"] if primary else ())
    if sorted(n for n in names if _side(n))!=sorted(expected):
        raise ValueError("Wrong lamp joint inventory")
    if "daytimeReplacements" in profile:
        _check_daytime(layout,profile["daytimeReplacements"])
    if "rearMarkers" in profile:
        pair = tuple(profile["rearMarkers"])
        if pair not in _marker_pairs(layout,pair):
            raise ValueError("Missing or movable rear marker contact")
    if not profile["added"]:
        return layout
    mechanical = list(layout)
    if primary:
        from joint_names import skeleton_names
        tree = skeleton_names(names)
        at = ptr(sk+72,len(tree))
        if data[at:at+len(tree)]!=tree:
            raise ValueError("Wrong primary joint index")
        poses = ptr(sk+56,len(names)*64)
        bones = ptr(sk+40,len(names)*80)
        parents = ptr(sk+64,len(names)*2)
    capacity,count = struct.unpack_from("<II",data,sk+24)
    if not (0<count<capacity<=65536 and not capacity & (capacity-1)):
        raise ValueError("Invalid signal contact table")
    start = ptr(sk+32,8*capacity)
    rows = list(struct.iter_unpack("<II",data[start:start+8*capacity]))
    from plate_attachments import EMPTY
    live = [(k,i) for k,i in rows if k!=EMPTY]
    if (len(live)!=count or len(dict(live))!=count or
            any(i>=len(layout) or lookup(rows,k)!=i for k,i in live)):
        raise ValueError("Invalid signal contact keys")
    for contact,leaf in profile["added"].items():
        name = contact if primary else leaf
        if names.count(name)!=1 or (leaf if primary else contact) in names:
            raise ValueError("Missing signal contact target")
        target = names.index(name)
        parent = layout[target][1]
        keys = set(_keys(contact)+_keys(leaf))
        if contact in profile.get("lensContacts",()):
            lens = contact+"_glass"
            keys.update(_keys(lens))
            if lens in names or len(keys)!=6:
                raise ValueError("Conflicting mirror lens identity")
        expected_parent = ("headlight_hi_" if "frontSet" in profile else "mirror_")+_side(contact)
        if (not 0<=parent<len(names) or names[parent]!=expected_parent
                or any(row[1]==target for row in layout)
                or {k for k,i in live if i==target}!=keys):
            raise ValueError("Missing or conflicting signal contact")
        if primary:
            key,tag = _keys(contact)
            if (struct.unpack_from("<I",data,bones+80*target+28)[0]!=key or
                    struct.unpack_from("<I",data,poses+64*target+60)[0]!=key or
                    struct.unpack_from("<H",data,parents+2*target)[0]!=parent or
                    layout[target][2]!=tag):
                raise ValueError("Mismatched primary mirror contact")
            mechanical[target] = (leaf,parent,_keys(leaf)[1])
    if "frontSet" in profile:
        from front_contacts import housing
        if not housing(mechanical):
            raise ValueError("Invalid fixed front light layout")
    return mechanical
