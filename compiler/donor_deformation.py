"""Transfer opaque slot 17 records for fitted 1.0.2.1 shells.

The first donor vertex can belong to a door. Its record is unsuitable as a
default for unrelated parts. Keep all eight bytes together and only sample
rigid vertices on the corresponding part of this donor level.
"""
import numpy as np
from panels import JOINTS, PANELS, word
from position_buffer import decode_positions
from reference_fragment import PHYSICAL


def records(v, p, decl, offset, length, count):
    header = word(p, offset + 17*4, "I")
    start = (header >> 8)*2
    if (header & 255 != 0x42 or v[decl+208+33] != 8 or v[decl+260+33] != 16
            or word(v, decl+33*4, "I") != start or not 128 <= start <= length-8*count):
        raise ValueError("Invalid deformation stream")
    return np.frombuffer(p, "<u8", count, offset+start)


def _single_owner(f, decl, offset, length, count, ids, values, wheels):
    """Prove a rigid sample inside a four-influence native vertex stream."""
    weights = word(f.v,decl+16*4,"I")
    expected = ((16,6,4,0x26,28), (20,8,8,0x4a,12))
    for channel,slot,width,codec,fmt in expected:
        header = word(f.p,offset+slot*4,"I")
        start = (header >> 8)*2
        if (header & 255 != codec or word(f.v,decl+channel*4,"I") != start
                or f.v[decl+208+channel] != width or f.v[decl+260+channel] != fmt
                or not 128 <= start <= length-width*count):
            raise ValueError("Invalid native four-influence joint or weight stream")
    lanes = np.frombuffer(f.p,"u1",count*4,offset+weights).reshape(count,4)
    # This stream can include flexible body sections whose damage cell
    # follows a different joint. Inspect exactly the requested wheel vertices.
    selected = np.isin(values & 0xffff, [0x8000|j for j in wheels])
    if not np.array_equal(selected, (np.isin(ids,list(wheels)) & (lanes!=0)).any(axis=1)):
        raise ValueError("Weighted wheel and deformation membership disagree")
    if not np.all((lanes[selected] == (255,0,0,0)).all(axis=1)
                  & (ids[selected,0] == (values[selected] & 0x7fff))):
        raise ValueError("Incompatible rigid owner in the weighted joint stream")
    return selected


def rigid_samples(f, lod, *, weighted_wheels=()):
    level = f.ptr(f.draw+80+8*lod)
    for model in range(word(f.v, level+8)):
        m = f.ptr(f.ptr(level)+8*model)
        for section in range(word(f.v, m+16)):
            geom = f.ptr(f.ptr(m+8)+8*section)
            vb = f.ptr(geom+8)
            decl = f.ptr(vb+64)
            width = f.v[decl+208+20]
            if width not in (1, 2) and not (weighted_wheels and width==8):
                continue
            offset = word(f.v, vb+24, "Q") - PHYSICAL
            length = 4*word(f.v, vb+8, "I")
            count = word(f.v, decl+312, "Q") >> 10
            start = word(f.v, decl+20*4, "I")
            if (not 0 <= offset <= len(f.p)-length or not count
                    or not 128 <= start <= length-width*count):
                raise ValueError("Invalid donor joint stream")
            values = records(f.v, f.p, decl, offset, length, count)
            if width==8:
                ids = np.frombuffer(f.p,"<u2",count*4,offset+start).reshape(count,4)
                selected = _single_owner(f,decl,offset,length,count,ids,values,weighted_wheels)
                if not selected.any():
                    continue
            else:
                ids = np.frombuffer(f.p, "<u"+str(width), count, offset+start)
            if word(f.p,offset,"I") & 255 == 0x63:
                # A native detail section may carry explicit XYZ float32
                # positions instead of the usual 8-byte packed triples.
                pos = (word(f.p,offset,"I")>>8)*2
                if (pos!=96 or pos+12*count>length or word(f.v,decl,"I")!=pos
                        or f.v[decl+208]!=12 or f.v[decl+260]!=6):
                    raise ValueError("Invalid float position descriptor")
                xyz = np.frombuffer(f.p,"<f4",count*3,offset+pos).reshape(-1,3)
                if not np.isfinite(xyz).all():
                    raise ValueError("Non-finite native geometry")
            else:
                xyz = decode_positions(f.p, offset, length, count)
            if width==8:
                yield ids[selected,0], xyz[selected], values[selected]
            else:
                yield ids, xyz, values


def bindings(f, lod, donor, skeleton, *, panel_roles=None):
    from vehicle_lighting import is_lamp_joint
    bones = {b["name"]: b["index"] for b in skeleton}
    samples = list(rigid_samples(f, lod))
    if not samples:
        raise ValueError(f"No rigid donor geometry at LOD {lod}")
    ids, points, values = (np.concatenate(rows) for rows in zip(*samples))
    result = {}
    roles = JOINTS if panel_roles is None else panel_roles
    for name in ("chassis", *(JOINTS[role] for role in roles)):
        joint = bones[name]
        selected = ids == joint
        # The base Deviant stores its lids on bonnet and boot directly.
        if donor == "deviant" and name in ("bonnet_mesh", "boot_mesh") and not selected.any():
            selected = ids == bones[PANELS[name]]
        if not selected.any():
            raise ValueError(f"No donor deformation samples for {name} at LOD {lod}")
        result[joint] = points[selected], values[selected]
    if panel_roles is not None:
        return result
    # A lamp surface split out of a panel belongs to the lamp. Only use
    # records on that exact joint at this level, never the enclosing panel.
    for name, joint in bones.items():
        if is_lamp_joint(name):
            selected = ids == joint
            if selected.any():
                result[joint] = points[selected], values[selected]
    return result


def fixed_bindings(f, lod, donor, skeleton):
    """Fixed shells must never inherit the first vertex's door record."""
    from vehicle_lighting import is_lamp_joint
    from vehicle_glass import WINDOW_BONES

    def collect(fragment, level, targets):
        rows = list(rigid_samples(fragment, level))
        if not rows:
            raise ValueError(f"No rigid {donor} samples at LOD {level}")
        ids, points, values = (np.concatenate(column) for column in zip(*rows))
        found = {}
        for bone in targets:
            joint = bone["index"]
            selected = ids == joint
            if selected.any():
                found[joint] = points[selected], values[selected]
        return found

    targets = [b for b in skeleton if b["name"]=="chassis" or is_lamp_joint(b["name"])
               or b["name"] in WINDOW_BONES.values()]
    samples = collect(f, lod, targets)
    missing = [b for b in targets if b["index"] not in samples]
    if missing:
        # Coarse stock LODs can omit individual emitters and covers. Imported
        # geometry retains them. Only borrow the same joint in the high tier.
        from reference_fragment import ReferenceFragment
        from reference_data import reference
        path, ref = reference(donor+"_hi.zft")
        high = {b["name"]: b for b in ref["drawable"]["skeleton"]}
        for bone in missing:
            name = bone["name"]
            src = high.get(name)
            if (not is_lamp_joint(name) or src is None or src["index"] != bone["index"]
                    or src["parent"] != bone["parent"]
                    or not np.allclose(src["bind_matrix"], bone["bind_matrix"], rtol=0, atol=3e-6)):
                raise ValueError(f"Incompatible {name} deformation samples at LOD {lod}")
        samples.update(collect(ReferenceFragment(path), 0, missing))
        if len(samples) != len(targets):
            raise ValueError(f"Missing native lamp deformation samples for {donor}")
    return samples


def steering_binding(f,lod,donor,skeleton):
    """Use native steering-wheel records, including a matching higher tier if absent."""
    from reference_fragment import ReferenceFragment
    from reference_data import reference
    bone,=(b for b in skeleton if b["name"]=="steeringwheel")
    joint=bone["index"]
    def collect(fragment,level):
        rows=[(points[ids==joint],values[ids==joint]) for ids,points,values in rigid_samples(fragment,level) if (ids==joint).any()]
        if not rows:return None
        points,values=(np.concatenate(items) for items in zip(*rows))
        if not np.all((values&0xffff)==(0x8000|joint)):
            raise ValueError("Invalid native steering deformation owner")
        return points,values
    result=collect(f,lod)
    if result is None:
        # Stock base tiers can omit the cabin wheel. Verified high-tier geometry
        # uses the same named joint, bind matrix and per-vertex owner encoding.
        path,ref=reference(donor+"_hi.zft")
        candidate,=(b for b in ref["drawable"]["skeleton"] if b["name"]=="steeringwheel")
        if candidate["index"]!=joint or not np.allclose(candidate["bind_matrix"],bone["bind_matrix"],atol=3e-6):
            raise ValueError("Incompatible steering joint across donor tiers")
        result=collect(ReferenceFragment(path),0)
    if result is None:raise ValueError("No native deformation samples for the steering wheel")
    return {joint:result}


def wheel_bindings(donor, skeleton, render_joints=None):
    """Use the base wheel skin for the rolling and non-rolling corner joints."""
    from reference_fragment import ReferenceFragment
    from reference_data import reference
    target = {b["name"]: b for b in skeleton}
    path, ref = reference(donor + ".zft")
    bones = {b["name"]: b for b in ref["drawable"]["skeleton"]}
    from wheel_assembly import brake_carriers
    carriers = brake_carriers(list(bones.values()))
    fragment = ReferenceFragment(path)
    rows = list(rigid_samples(fragment, 0))
    owners = {bones["wheel_"+c]["index"] for c in carriers}
    if not owners.issubset({int(j) for ids,_,_ in rows for j in np.unique(ids)}):
        rows = list(rigid_samples(fragment,0,weighted_wheels=owners))
    if not rows:
        raise ValueError(f"No native wheel samples for {donor}")
    ids, points, values = (np.concatenate(col) for col in zip(*rows))
    samples = {}
    for corner in ("lf", "rf", "lr", "rr"):
        wheel, caliper = "wheel_"+corner, carriers[corner]
        visual = render_joints[corner] if render_joints else wheel
        for name in (wheel,caliper,visual):
            if name not in target or name not in bones:
                raise ValueError(f"Missing native assembly joint {name}")
            bone = bones[name]
            if (bone["index"] != target[name]["index"] or bone["parent"] != target[name]["parent"]
                    or not np.allclose(bone["bind_matrix"], target[name]["bind_matrix"], rtol=0, atol=3e-6)):
                raise ValueError(f"Incompatible {name} across donor tiers")
        if bones[visual]["parent"] != bones[wheel]["parent"]:
            carrier = ref["drawable"]["skeleton"][bones[wheel]["parent"]]
            parent = ref["drawable"]["skeleton"][bones[visual]["parent"]]
            if (carrier["parent"]!=parent["index"] or parent["name"]!="spacer_sus_"+corner
                    or visual!="spacer_wheel_"+corner):
                raise ValueError(f"Visual wheel outside its suspension at {corner}")
        joint = bones[wheel]["index"]
        fixed = bones[caliper]["index"]
        selected = ids == joint
        records = values[selected]
        if not len(records) or not np.all((records & 0xffff) == (0x8000 | joint)):
            raise ValueError(f"Missing or incompatible native owner for {wheel}")
        xyz = points[selected]
        samples[joint] = xyz, records
        # The remaining 48 bits are spatial deformation samples. Keep them
        # from this corner and replace only the rigid owner in slot 17.
        for owner in (fixed, bones[visual]["index"]):
            if owner != joint:
                samples[owner] = xyz, (records & np.uint64(0xffffffffffff0000)) | np.uint64(0x8000 | owner)
    return samples


def transfer(samples, bone, points):
    if bone not in samples:
        raise ValueError(f"No deformation binding for joint {bone}")
    source, values = samples[bone]
    # Limit temporary distance arrays even for a large imported mesh.
    result = np.empty(len(points), dtype="<u8")
    for i in range(0, len(points), 64):
        batch = np.asarray(points[i:i+64], dtype=float)
        distance = (batch[:, None, 0] - source[:, 0])**2
        for axis in (1, 2):
            distance += (batch[:, None, axis] - source[:, axis])**2
        result[i:i+len(batch)] = values[distance.argmin(axis=1)]
    return result.tobytes()
