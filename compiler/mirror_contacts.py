"""Native contact identities for articulated mirrors and fixed front assemblies.

Electrical dispatch resolves the contact through the key table. The visible
surface also needs a primary electrical identity. Only replace an unused leaf.
Keep the mechanical keys, mirror pivot, parent and damage linkage intact.
"""
from collections import Counter
import re
import struct

import numpy as np

from plate_attachments import EMPTY, lookup
from vehicle_skeleton import bone_name_hash, joint_tag


def mirror_glass_names(side):
    """Known insert spellings. Physical parent, occupancy and pose checks are mandatory."""
    return ("mirror_glass_"+side, "mirrorglass_"+side, "mirror_"+side+"_glass")


def _keys(name):
    return bone_name_hash(name.encode("ascii")), joint_tag(name)


def _insertions(fragment, bones, aliases, *, lens_contacts=()):
    """Plan a complete insertion without rehashing any occupied slot."""
    v = fragment.v
    sk = fragment.ptr(fragment.draw + 24)
    capacity, count = struct.unpack_from("<II", v, sk + 24)
    table, descriptors = fragment.ptr(sk + 32), fragment.ptr(sk + 40)
    lenses = set(lens_contacts)
    if (not lenses<=aliases.keys() or len(lenses)!=len(lens_contacts)
            or not 0 < count < capacity <= 65536 or capacity & (capacity-1)
            or count + 2*(len(aliases)+len(lenses)) > capacity*4//5 or table+capacity*8 > len(v)
            or descriptors+80*len(bones) > len(v)
            or struct.unpack_from("<H", v, sk+108)[0] != len(bones)):
        return
    rows = list(struct.iter_unpack("<II", v[table:table+capacity*8]))
    used = {k:i for k,i in rows if k!=EMPTY}
    if (len(used)!=count or count!=sum(k!=EMPTY for k,i in rows)
            or any(i>=len(bones) or lookup(rows,k)!=i for k,i in used.items())):
        return
    names = {b["name"]:b for b in bones}
    if len(set(aliases.values()))!=len(aliases):
        return
    changes = []
    pending = []
    for alias, target in aliases.items():
        bone = names[target]
        i = bone["index"]
        at = descriptors + 80*i
        original = _keys(target)
        if (alias in names or (struct.unpack_from("<I",v,at+28)[0],
                               struct.unpack_from("<H",v,at+74)[0]) != original
                or {key for key,owner in used.items() if owner==i} != set(original)):
            return
        pending.append((alias,i))
    # Any explicitly requested lens aliases come last. Keep the slots of
    # every pre-existing mechanical key and both normal contacts identical.
    for contact in sorted(lenses):
        lens = contact+"_glass"
        if lens in names:
            return
        pending.append((lens,names[aliases[contact]]["index"]))
    for alias,i in pending:
        for key in _keys(alias):
            if key == EMPTY or lookup(rows,key) is not None:
                return
            pos = key & (capacity-1)
            while rows[pos][0]!=EMPTY:
                pos = (pos+1) & (capacity-1)
            if rows[pos][1]:
                return
            rows[pos] = key,i
            changes.append((table+8*pos,key,i))
    try:
        fields = _leaf_identities(fragment, bones, aliases, sk, descriptors)
    except (ValueError, struct.error):
        return
    return sk+28,count+len(changes),changes,fields


def _leaf_identities(fragment, bones, aliases, sk, descriptors):
    """Validate a complete electrical identity change before any writes."""
    from joint_names import require, skeleton_names
    from reference_fragment import VIRTUAL
    data = fragment.v
    names = [b["name"] for b in bones]
    tree, local, parents = (fragment.ptr(sk+field) for field in (72,56,64))
    original = skeleton_names(names)
    require(data[tree:tree+len(original)]==original, "Unsupported primary name index")
    require(data.count(struct.pack("<Q",VIRTUAL+tree))==1, "Shared name index")
    updated = list(names)
    strings = [fragment.ptr(descriptors+80*i+48) for i in range(len(names))]
    from front_contacts import CONTACTS, housing
    front = aliases==CONTACTS
    if front:
        require(housing([(b["name"],b["parent"]) for b in bones]), "Unverified front lamp housing")
    fields = []
    for contact,leaf in aliases.items():
        i = names.index(leaf)
        parent = bones[i]["parent"]
        if not front:
            match = re.fullmatch(r"indicator_([lr])m1?",contact)
            require(match and leaf in mirror_glass_names(match[1]),
                    "Unrelated electrical contact")
            require(parent is not None and names[parent]=="mirror_"+match[1] and
                    all(x["parent"]!=i for x in bones), "Not a free mirror leaf")
        descriptor = descriptors+80*i
        pose = local+64*i
        text = strings[i]
        old = leaf.encode("ascii")+b"\0"
        new = contact.encode("ascii")+b"\0"
        require(len(new)<=len(old) and data[text:text+len(old)]==old and
                data.count(struct.pack("<Q",VIRTUAL+text))==1 and
                all(k==i or p+len(names[k])+1<=text or p>=text+len(old) for k,p in enumerate(strings)),
                "Shared or invalid mirror name")
        key,tag = _keys(leaf)
        next_key,next_tag = _keys(contact)
        require(struct.unpack_from("<I",data,pose+60)[0]==key and
                struct.unpack_from("<H",data,parents+2*i)[0]==parent and
                struct.unpack_from("<5H",data,descriptor+70)==(parent,i,tag,i,i+1),
                "Inconsistent local mirror identity")
        require(data.count(struct.pack("<I",key))==3 and struct.pack("<I",next_key) not in data,
                "Unresolved primary mirror references")
        fields.extend(((text,new.ljust(len(old),b"\0")),
                       (descriptor+28,struct.pack("<I",next_key)),
                       (descriptor+74,struct.pack("<H",next_tag)),
                       (pose+60,struct.pack("<I",next_key))))
        updated[i] = contact
    encoded = skeleton_names(updated)
    # A shorter label can still increase the compact index. Never write
    # past the original allocation or repoint any shared name table.
    relocate = len(encoded)>len(original)
    if relocate:
        require(front and len(encoded)<32768,"Insufficient space for joint names")
    else:
        fields.append((tree,encoded.ljust(len(original),b"\0")))
    end = 0
    for start,payload in sorted(fields):
        require(end<=start<=len(data)-len(payload),"Invalid joint metadata range")
        end = start+len(payload)
    if relocate:
        fields.append((None,encoded))
    return fields


def _candidate(doc, key, lamp, rig):
    from signal_lamps import source_channel
    if (lamp.get("confidence")!="high" or lamp.get("manual") or lamp.get("side") not in ("left","right")):
        return
    node,index,_ = map(int,key.split(":"))
    mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
    source = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[index]
    if (source in rig.panes or source in rig.fixed_glass or source in rig.static_vertices
            or node in rig.hidden):
        return
    side = lamp["side"]
    if lamp.get("pairedIndicator"):
        from signal_pairs import panel
        role = panel(lamp,source,rig.selected)
    else:
        channel = source_channel(mesh["primitives"][index], True, lamp)
        if channel!=(5 if side=="left" else 6) and not (channel is None and lamp.get("mirrorIndicator")):
            return
        role = rig.selected.get(source)
    if role=="door_"+side:
        return rig.joints.get(role)


def _leaf(side, door, rig, damage, bones):
    """Only unused leaf inserts under the mirror of the same physical door."""
    by = {b["name"]:b for b in bones}
    mirror = "mirror_"+side
    found = [k for k in mirror_glass_names(side) if k in by]
    if (len(found)!=1 or door not in by or mirror not in by
            or by[mirror]["parent"]!=by[door]["index"]):
        return
    name, = found
    leaf, parent = by[name]["index"],by[mirror]["index"]
    grid = damage.grid
    # A spare insert can be absent from every stock drawable. Its mirror
    # must have sampled vertices and own the exact lattice block referenced
    # by the insert. Never redirect a sampled, rigid or conflicting owner.
    region = damage.regions.get(leaf,damage.regions.get(parent))
    if (by[name]["parent"]!=parent or any(b["parent"]==leaf for b in bones)
            or name in rig.positions or name in rig.targets or name in rig.joints.values()
            or name in rig.panes.values() or name in rig.contact_panes or name in rig.static_panes
            or any(name in values.values() for values in rig.fixed_glass.values())
            or region is None or region!=damage.regions.get(parent) or not 0<=region<len(grid.blocks)
            or grid.blocks[region,6]!=parent or np.any(grid.blocks[:,6]==leaf)
            or tuple(grid.bones[leaf,:4])!=(3,parent,region,65535)
            or grid.bones[leaf,4]==65535):
        return
    # Do not consume a numeric suffix already used by another switch. An
    # existing unnumbered wing repeater keeps its own functional contact.
    base = "indicator_"+side+"m"
    matches = [k for k in by if re.fullmatch(base+r"\d*",k)]
    if not matches:
        contact = base
    elif matches==[base]:
        from signal_lamps import _moving_owner
        if _moving_owner(base,{**by,**{b["index"]:b for b in bones}}) is not None:
            return
        contact = base+"1"
    else:
        return
    if contact+"_glass" in by:
        return
    return name,contact


def _displacement(bone, bones, rig):
    """Match the first fitted ancestor used by the normal joint pose."""
    index = bone["parent"]
    while index is not None:
        ancestor = bones[index]
        if ancestor["name"] in rig.positions:
            return np.asarray(rig.positions[ancestor["name"]])-ancestor["pivot"]
        index = ancestor["parent"]
    return np.zeros(3)


def _point(lamp,placement,rig,damage,bones,target,side):
    point = np.asarray(lamp["position"],float)
    if point.shape!=(3,) or not np.isfinite(point).all():
        return
    x,y,z,_ = placement @ np.r_[point,1.]
    spot = np.array([x,-z,y])
    leaf = next(b for b in bones if b["name"]==target)
    pivot = np.asarray(leaf["pivot"])+_displacement(leaf,bones,rig)
    # Bound the match by the measured mirror cage, independent of body scale.
    grid = damage.grid
    # _leaf proved the same parent block and the full insert record.
    region = grid.blocks[damage.regions[leaf["parent"]]]
    size,start = map(int,region[2:4])
    span = np.ptp(grid.points[start:start+size],axis=0)
    if ((-1 if side=="l" else 1)*x<=0 or not np.isfinite(spot).all()
            or np.linalg.norm(spot-pivot)>np.linalg.norm(span)):
        return
    return spot.tolist()


def _moving_source(bones, target, point, damage, rig):
    """Keep the original spring attachment when a shifted hinge would clip it."""
    from pane_support import _error
    leaf = next(b for b in bones if b["name"]==target)
    parent = bones[leaf["parent"]]
    grid = damage.grid
    block = grid.blocks[damage.regions[parent["index"]]]
    if (len(block)<11 or block[8]==65535 or parent["name"] in rig.positions
            or parent["name"] in rig.targets or parent["name"] in rig.joints.values()):
        return
    shift = _displacement(parent,bones,rig)
    if not shift.any():
        return
    count,start = map(int,block[2:4])
    cell = grid.points[start:start+count]
    # The moving parent cage and its spring links share this shell. If
    # either projection cannot follow the original shift, moving the hinge
    # pulls the visible lens away from the door. Keep hinge AND insert
    # attached and express only the light centre in insert coordinates.
    if not np.any(_error(grid,0,cell+shift)>_error(grid,0,cell)+.00015):
        return
    rotation = np.asarray(leaf["bind_matrix"]).reshape(4,4)[:3,:3]
    if not np.allclose(rotation @ rotation.T,np.eye(3),atol=2.e-5,rtol=0):
        return
    delta = (np.asarray(point)-leaf["pivot"]) @ rotation.T
    if np.isfinite(delta).all() and (np.abs(delta)<=4).all():
        return delta.tolist()


def _references(donor,archive=None):
    """Trials read the same pinned tiers before a local reference folder exists."""
    from donor_profiles import TIERS, pinned_reference
    if archive is not None:
        from donor_probe import stock_tiers
        for expected,(suffix,fragment,ref) in zip(reversed(TIERS),stock_tiers(archive,donor),strict=True):
            if suffix!=expected:
                raise ValueError("Unexpected native lighting reference tier")
            pinned_reference(donor,suffix,ref)
            yield fragment,ref
        return
    from reference_data import reference
    from reference_fragment import ReferenceFragment
    for suffix in reversed(TIERS):
        path,ref = reference(donor+suffix+".zft")
        pinned_reference(donor,suffix,ref)
        yield ReferenceFragment(path),ref


def plan(doc,cfg,candidates,regions,rig,damage,donor,*,archive=None,lens_contacts=()):
    """Resolve mechanical and electrical availability before selecting the shader."""
    from source_lamps import gta5_lighting
    if (rig is None or damage is None or cfg.get("retain_donor_windows")):
        return {}
    from articulation import DOORS
    from panels import read_groups
    from vehicle_glass import read_windows
    tagged = gta5_lighting(doc)
    lamps = {key:v for key,v in candidates.items() if v["role"]=="side"
             and (tagged or v.get("mirrorIndicator"))}
    counts = Counter(lamp.get("side") for lamp in lamps.values())
    wanted = {}
    for key,lamp in lamps.items():
        if not len(regions.get(key,())) or counts[lamp.get("side")]!=1:
            continue
        door = _candidate(doc,key,lamp,rig)
        if door and door==DOORS.get("door_"+lamp["side"]):
            wanted[key] = lamp,door
    if not wanted:
        return {}
    result = {}
    for tier,(fragment,ref) in enumerate(_references(donor,archive)):
        bones = ref["drawable"]["skeleton"]
        if len({b["name"] for b in bones})!=len(bones) or len(bones)!=len(damage.grid.bones):
            return {}
        if not tier:
            from complex_drawable import scene_instances
            placement = np.asarray(scene_instances(doc,cfg,ref,placement_only=True))
        groups = read_groups(fragment,bones)
        windows = read_windows(fragment.v)
        for key,(lamp,door) in wanted.items():
            side = lamp["side"][0]
            leaf = _leaf(side,door,rig,damage,bones)
            parent = groups.get("mirror_"+side,{})
            if (not leaf or leaf[0] in groups or parent.get("parent")!=door
                    or any(j in windows for j in parent.get("children",()))):
                result.pop(key,None)
                continue
            target,contact = leaf
            if tier:
                if key in result and (result[key]["joint"],result[key]["contact"])!=leaf:
                    result.pop(key)
                continue
            if any(k in cfg.get(field,{}) for field in ("light_positions","headlamp_aim","inactive_lamp_edits")
                   for k in (key,"joint:"+target,"joint:"+contact,"joint:indicator_"+side+"m")):
                continue
            point = _point(lamp,placement,rig,damage,bones,target,side)
            if point is None:
                continue
            from light_circuits import can_supply, contact_offset
            if not can_supply(donor,contact,archive):
                continue
            offset = contact_offset(donor,contact,archive)
            if offset is None or np.shape(offset)!=(3,) or not np.isfinite(offset).all():
                continue
            result[key] = dict(joint=target,contact=contact,contactOffset=list(map(float,offset)),contactPosition=point)
            local = _moving_source(bones,target,point,damage,rig)
            if local is not None:
                result[key]["emitterOffset"] = local
        if not result:
            return {}
        aliases = {v["contact"]:v["joint"] for v in result.values()}
        if (len(aliases)!=len(result) or not _insertions(fragment,bones,aliases,lens_contacts=lens_contacts)):
            return {}
    by_name = {bone["name"]:bone for bone in bones}
    for item in result.values():
        # Commit only after every tier accepts the same spare insert, the
        # physical mirror group, catalogue rule, position and alias table.
        selected = by_name[item["joint"]]
        damage.regions.setdefault(selected["index"],damage.regions[selected["parent"]])
        if item["contact"] in lens_contacts:
            item["lensLookup"] = True
    return result


def apply(fragment,bones,switches,positions,owners):
    """Bind only the contacts actually accepted by the surface pass."""
    selected = {k:v for k,v in switches.items() if v.get("contact") is not None}
    if not selected:
        return
    aliases = {v["contact"]:v["joint"] for v in selected.values()}
    if len(aliases)!=len(selected) or set(aliases.values()).intersection(positions):
        raise ValueError("Conflicting mirror contact positions")
    lenses = [v["contact"] for v in selected.values() if v.get("lensLookup") is True]
    pending = _insertions(fragment,bones,aliases,lens_contacts=lenses)
    if not pending:
        raise ValueError("Inconsistent mirror lookup across native levels")
    table = {b["name"]:b for b in bones}
    for key,record in selected.items():
        target = record["joint"]
        matrix = np.asarray(table[target]["bind_matrix"]).reshape(4,4)
        offset = np.asarray(record["contactOffset"])
        if "emitterOffset" in record:
            parent = bones[table[target]["parent"]]
            if parent["name"] in positions or parent["name"] in owners:
                raise ValueError("Conflicting manual mirror attachment")
            positions[parent["name"]] = np.asarray(parent["pivot"])
            owners[parent["name"]] = key
            positions[target] = np.asarray(table[target]["pivot"])
        else:
            positions[target] = np.asarray(record["contactPosition"])-offset @ matrix[:3,:3]
        owners[target] = key
    field,count,changes,identities = pending
    for at,payload in identities:
        if at is None:
            from reference_fragment import append, VIRTUAL
            tree = append(fragment.v,payload)
            struct.pack_into("<Q",fragment.v,fragment.ptr(fragment.draw+24)+72,VIRTUAL+tree)
        else:
            fragment.v[at:at+len(payload)] = payload
    for at,k,i in changes:
        struct.pack_into("<II",fragment.v,at,k,i)
    struct.pack_into("<I",fragment.v,field,count)
