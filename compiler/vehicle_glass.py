"""Breakable panes on supported native vehicle drawables. The legacy matcher is retained."""
import struct
from collections import Counter

import numpy as np

from reference_fragment import VIRTUAL


# Phoenix fragment child IDs mapped to skeleton names.
WINDOW_BONES = {34: "windscreen", 35: "windscreen_r", 43: "window_lf", 46: "window_rf"}
GLASS_SHADER = 0xfa9cc069
GLASS_FIELD = 0xf0
HEADER = 0x70


def _directory_size(count):
    # HWGV stores an even number of directory slots and a trailing word.
    # See OpenRage gta6/headerless/fragment_records, VehicleGlass::encode.
    return 16 + 8 * (count + count % 2)


def read_windows(v):
    """Copy full CWGV records including their shatter maps and alignment."""
    link, = struct.unpack_from("<Q", v, GLASS_FIELD)
    if not link:
        return {}
    start = link - VIRTUAL
    if not 0 <= start <= len(v) - 12:
        raise ValueError("Invalid glass table link")
    magic, stride, count, size = struct.unpack_from("<4sHHI", v, start)
    cursor = _directory_size(count)
    if magic != b"HWGV" or stride != HEADER or not cursor <= size <= len(v) - start:
        raise ValueError("Invalid glass table header")
    records = {}
    for i in range(count):
        child, offset = struct.unpack_from("<II", v, start + 12 + 8*i)
        if offset != cursor or offset + HEADER > size or child in records:
            raise ValueError("Invalid glass directory")
        at = start + offset
        tag, key = struct.unpack_from("<4sH", v, at + 0x40)
        length, = struct.unpack_from("<H", v, at + 0x4c)
        cursor += (HEADER + length + 15) & ~15
        if tag != b"CWGV" or key != child or cursor > size:
            raise ValueError("Invalid glass window record")
        records[child] = bytes(v[at:start + cursor])
    if cursor != size:
        raise ValueError("Inconsistent glass table length")
    return records


def breakable_record(record):
    """Some native children use a 1 by 1 sentinel with no fracture cells."""
    return struct.unpack_from("<3H",record,0x48)!=(1,1,0)


def geometry_slot(record):
    return struct.unpack_from("<H", record, 0x46)[0]


def primary_template(f, shaders):
    """Choose by real fracture children, not by draw order or triangle count.

    A single native section can contain many windows. Conversely, an unused
    or decorative windshield can have its own material before that section.
    Only a strict majority of all linked children can resolve the ambiguity.
    """
    from articulation import window_links
    from reference_data import skeleton
    records = read_windows(f.v)
    if not records:
        return None
    links = window_links(f, skeleton(f), records)
    if not links:
        return None
    model = f.ptr(f.ptr(f.ptr(f.draw + 80)))
    count, capacity = struct.unpack_from("<HH", f.v, model + 16)
    table = f.ptr(model + 32)
    if count > capacity or table + count * 2 > len(f.v):
        raise ValueError("Invalid native glass section table")
    votes = Counter()
    for child in links:
        section = geometry_slot(records[child])
        if section >= count:
            continue
        slot, = struct.unpack_from("<H", f.v, table + section * 2)
        if slot < len(shaders) and is_glass(f.v, f.group, slot):
            shader = shaders[slot]
            pointer = f.ptr(f.ptr(f.group + 16) + slot * 8)
            if shader["record_off"] == pointer and shader["name_hash"] == "fa9cc069":
                votes[slot] += 1
    return next((shaders[i] for i, n in votes.items() if n * 2 > len(links)), None)


def write_windows(v, records, slots):
    """Retain only resolved children. Never grow into a neighbouring allocation."""
    if not slots:
        # No matching pane. The native damage lookup accepts an absent table.
        struct.pack_into("<Q", v, GLASS_FIELD, 0)
        return
    start = struct.unpack_from("<Q", v, GLASS_FIELD)[0] - VIRTUAL
    if not 0 <= start <= len(v)-12:
        raise ValueError("Invalid glass table link")
    count, capacity = struct.unpack_from("<HI", v, start+6)
    old_header = _directory_size(count)
    if not old_header <= capacity <= len(v)-start:
        raise ValueError("Invalid glass allocation")
    block = bytearray(_directory_size(len(slots)))
    block[-4:] = v[start + old_header - 4:start + old_header]
    for i, child in enumerate(sorted(slots)):
        offset = len(block)
        struct.pack_into("<II", block, 12 + 8*i, child, offset)
        block.extend(records[child])
        struct.pack_into("<H", block, offset + 0x46, slots[child])
    struct.pack_into("<4sHHI", block, 0, b"HWGV", HEADER, len(slots), len(block))
    if len(block) > capacity:
        from reference_fragment import append
        target = append(v, block)
        struct.pack_into("<Q", v, GLASS_FIELD, VIRTUAL+target)
    else:
        v[start:start + len(block)] = block


def is_glass(v, group, material):
    table, count = struct.unpack_from("<QH", v, group + 16)
    table -= VIRTUAL
    if not 0 <= material < count or not 0 <= table <= len(v) - 8*count:
        raise ValueError("Invalid glass material index")
    shader = struct.unpack_from("<Q", v, table + 8*material)[0] - VIRTUAL
    if not 0 <= shader <= len(v) - 4:
        raise ValueError("Invalid glass shader link")
    return struct.unpack_from("<I", v, shader)[0] == GLASS_SHADER


def _components(points, indices, *, weld=True):
    """Connect triangles by index, optionally joining duplicated UV seam positions."""
    parent = list(range(len(points)))
    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if weld:
        seen = {}
        for i, p in enumerate(points):
            parent[i] = seen.setdefault(tuple(p), i)
    for i in range(0, len(indices), 3):
        a, b, c = map(root, indices[i:i+3])
        parent[b] = parent[c] = a
    groups = {}
    for i in indices:
        groups.setdefault(root(i), []).append(i)
    return groups.values()


def _matches(points, record, side):
    # Row-vector fit into the donor shatter map. X and Y are in map cells,
    # Z is distance to the pane in vehicle space. Phoenix side maps are cropped.
    width, height = struct.unpack_from("<HH", record, 0x48)
    if not width or not height:
        return False
    matrix = np.frombuffer(record, "<f4", 16).reshape(4, 4)
    uvz = (points @ matrix[:3, :3] + matrix[3, :3]) / (width, height, 1)
    (x0, y0, z0), (x1, y1, z1) = uvz.min(0), uvz.max(0)
    # Heuristic tolerances exclude small trim, offset lights and multi-pane shells.
    return (-.2 <= z0 <= z1 <= .2 and -.3 <= x0 <= x1 <= 1.3
            and x1-x0 >= .3 and abs((x0+x1)/2 - .5) <= .25
            and (-1.8 if side else -.4) <= y0 <= y1 <= 1.45 and y1-y0 >= .25
            and abs((y0+y1)/2 - .5) <= (.95 if side else .35))


def _subset(item, indices, joint):
    points, normals, uv, _, _, material = item
    local = {old:i for i,old in enumerate(dict.fromkeys(indices))}
    return ([points[i] for i in local], [normals[i] for i in local],
            {key: [values[i] for i in local] for key, values in uv.items()},
            [local[i] for i in indices], joint, material)


def bind_windows(items, fragment, base, bones, records, encode):
    """Return encoded sections in source order and each unique pane's final slot."""
    panes = {child: record for child, record in records.items()
             if WINDOW_BONES.get(child) in bones}
    # Encode ordinary geometry immediately. Hold only glass until competing matches across
    # materials or 16-bit batches are known. A CWGV can target just one section.
    sections = []
    pending = {}
    hits = Counter()
    for item in items:
        pts, _, _, ix, joint, material = item
        if (not panes or joint != bones["chassis"]
                or not is_glass(fragment.v, fragment.group, base + material)):
            sections.append(encode(item))
            continue
        points = np.asarray(pts)
        groups = {}
        for faces in _components(pts, ix):
            component = points[faces]
            matches = [child for child, record in panes.items()
                       if _matches(component, record, WINDOW_BONES[child].startswith("window_"))]
            child = matches[0] if len(matches) == 1 else None
            groups.setdefault(child, []).extend(faces)
        hits.update(groups.keys())
        pending[len(sections)] = item, groups
        sections.append(None)

    output = []
    slots = {}
    for i, section in enumerate(sections):
        if i not in pending:
            output.append(section)
            continue
        item, groups = pending.pop(i)
        remainder = []
        for child, faces in groups.items():
            if child is None or hits[child] != 1:
                remainder.extend(faces)
                continue
            slots[child] = len(output)
            output.append(encode(_subset(item, faces, bones[WINDOW_BONES[child]])))
        if remainder:
            if len(remainder) != len(item[3]):
                item = _subset(item, remainder, item[4])
            output.append(encode(item))
    return output, slots


def fitted_plane(xyz, matrix, *, horizontal=False):
    """Use the template's handedness on the imported sheet's plane."""
    if len(xyz)<3:
        raise ValueError("Glass is not an isolated pane")
    # Keep donor-facing UV and normal signs, including the opposite side.
    # A two-sided glass sheet has cancelling vertex normals.
    centre = xyz.mean(axis=0)
    _, sigma, axes = np.linalg.svd(xyz-centre, full_matrices=False)
    if sigma[1] <= 1.e-6 or sigma[2] > sigma[1]*.55:
        raise ValueError("Glass is not an isolated pane")
    normal = axes[-1]
    if normal @ matrix[:3, 2] < 0:
        normal = -normal
    u = matrix[:3, 0].astype(float)
    u -= normal*(normal @ u)
    if horizontal:
        # The native side and windshield maps run horizontally across
        # the sheet. Project a lateral axis for nearly horizontal roofs.
        axis = np.cross((0., 0., 1.), normal)
        if abs(normal[2]) > .99:
            axis = np.array([1.,0.,0.])-normal*normal[0]
        u = axis if axis @ u >= 0 else -axis
    if np.linalg.norm(u) <= 1.e-6:
        raise ValueError("Incompatible glass-plane normal")
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    if v @ matrix[:3, 1] < 0:
        v = -v
    return centre, np.column_stack((u, v, normal))


def fit_record(record, points):
    """Fit the native shatter-map axes to a pane without changing its break data."""
    width, height = struct.unpack_from("<HH", record, 0x48)
    xyz = np.asarray(points, dtype=float)
    if not width or not height or xyz.ndim != 2 or xyz.shape[1] != 3 or len(xyz) < 3 or not np.isfinite(xyz).all():
        raise ValueError("Invalid native pane or fitted glass coordinates")
    matrix = np.frombuffer(record, "<f4", 16).reshape(4, 4).copy()
    if not np.isfinite(matrix[:, :3]).all():
        raise ValueError("Invalid native window basis")
    centre, plane = fitted_plane(xyz, matrix)
    projected = (xyz - centre) @ plane
    low, high = projected.min(axis=0), projected.max(axis=0)
    if min((high-low)[:2]) <= 1.e-6:
        raise ValueError("Pane has no measurable surface")
    scale = np.r_[np.array([width, height])/(high-low)[:2], 1.]
    matrix[:3, :3] = plane*scale
    matrix[3, :3] = -centre @ matrix[:3, :3] - np.r_[low[:2], (low[2]+high[2])*.5]*scale
    return matrix.tobytes() + record[64:]


def verify_glass_fit(record, points):
    """Validate the actual serialized shatter transform against the packed vertices."""
    matrix = np.frombuffer(record, "<f4", 16).reshape(4, 4)[:, :3].astype(float)
    expected = struct.unpack_from("<HH", record, 0x48)
    if not min(expected) or not np.isfinite(matrix).all():
        raise ValueError("Invalid glass map transform")
    axes = matrix[:3]
    normalised = axes / np.maximum(np.linalg.norm(axes, axis=0), 1.e-12)
    if not np.allclose(normalised.T @ normalised, np.eye(3), atol=1.e-5):
        raise ValueError("Degenerate glass map basis")
    projected = np.asarray(points, float) @ axes + matrix[3]
    if (not np.allclose(projected[:, :2].min(0), 0., atol=.02) or
            not np.allclose(projected[:, :2].max(0), expected, atol=.02) or
            abs(projected[:, 2].min()+projected[:, 2].max()) > .0002):
        raise ValueError("Glass break map does not match the compiled pane")


def opening_score(points, normals, indices, exterior):
    """Rank the visible surface of a pane over an oversized inward-facing skin."""
    faces = np.asarray(indices).reshape(-1, 3)
    tri = points[faces]
    areas = np.linalg.norm(np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]), axis=1)
    if exterior is None:
        return 0.,float(areas.sum())
    # Interior and exterior faces can also share the same primitive.
    facing = (np.asarray(normals) @ exterior)[faces].sum(axis=1)
    return float(areas[facing>0].sum()),float(areas.sum())


def planned_windows(items, fragment, base, bones, records, encode, links, *, fallback=True, outward=None, excluded=(), traces=None):
    """One shatter-map section per child. Keep both glass skins on its joint."""
    children = {bones[name]: child for child, name in links.items()}
    ranked = {}
    traced = set()
    sections = []
    remaining = {}
    # Geometry is already partitioned by source material. For a two-material
    # pane, use the outer, larger sheet for the break map, and retain both
    # materials on the movable child so no interior layer stays on the door.
    for item in items:
        pts, normals, _, ix, joint, material = item
        child = children.get(joint)
        glass = is_glass(fragment.v, fragment.group, base + material)
        if child is not None:
            if not glass:
                # A verified, projected conductor moves with the glass. It
                # can never take the sheet's one native shatter-map slot.
                source = item[2].get("_origin")
                if not (traces and source and traces.get(source[0][:2])==links[child]
                        and source[0][2]==material):
                    raise ValueError("A movable pane has a non-glass surface")
                traced.add(child)
                sections.append(encode(item))
                continue
            xyz = np.asarray(pts)
            score = opening_score(xyz, normals, ix, (outward or {}).get(joint))
            if child not in ranked or score > ranked[child][0]:
                ranked[child] = (score, len(sections), xyz)
        elif fallback and glass and joint == bones["chassis"]:
            remaining[len(sections)] = item
            sections.append(None)
            continue
        sections.append(encode(item))
    slots = {}
    if traced - ranked.keys():
        raise ValueError("Missing glass sheet for printed traces")
    for child, (_, slot, xyz) in ranked.items():
        records[child] = fit_record(records[child], xyz)
        slots[child] = slot
    # Keep the existing component matcher for unnamed glass. Never let a
    # second surface claim an already resolved pane or its directory slot.
    if remaining:
        unresolved = {child: record for child, record in records.items()
                      if child not in slots and child in links and links[child] not in excluded}
        grouped = {}
        hits = Counter()
        for index, item in remaining.items():
            groups = {}
            points = np.asarray(item[0])
            fixed = item[2].get("_stationaryGlass")
            for faces in _components(item[0], item[3]):
                if fixed and any(fixed[v] for v in faces):
                    groups.setdefault(None, []).extend(faces)
                    continue
                matches = [child for child, record in unresolved.items()
                           if _matches(points[faces], record, links[child].startswith("window_"))]
                child = matches[0] if len(matches) == 1 else None
                groups.setdefault(child, []).extend(faces)
            grouped[index] = groups
            hits.update(groups.keys())
        for index, item in remaining.items():
            rest = []
            extras = []
            for child, faces in grouped[index].items():
                if child is None or hits[child] != 1:
                    rest.extend(faces)
                    continue
                pane = _subset(item, faces, bones[links[child]])
                try:
                    record = fit_record(records[child], pane[0])
                except ValueError:
                    rest.extend(faces)
                    continue
                records[child] = record
                extras.append((child, encode(pane)))
            if rest:
                sections[index] = encode(_subset(item, rest, item[4]))
            else:
                child, sections[index] = extras.pop(0)
                slots[child] = index
            for child, section in extras:
                slots[child] = len(sections)
                sections.append(section)
    return sections, slots
