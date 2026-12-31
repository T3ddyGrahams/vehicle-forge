"""Keep fragment physics and damage attachments in the final bind pose.

Only edits private, checked vehicle fragments. The original joints, parent
edges, collision topology, materials, detach thresholds and masks survive.
"""
import struct

import numpy as np

from deformation_lattice import Lattice, NONE
from panels import read_groups, word


def _array(f, at, shape, dtype="<f4"):
    n = int(np.prod(shape))
    if at < 0 or n < 0 or at + n*np.dtype(dtype).itemsize > len(f.v):
        raise ValueError("Truncated physics record")
    return np.frombuffer(f.v, dtype, n, at).reshape(shape)


def frames(f, bones):
    from native_preflight import verify_pose
    sk = f.ptr(f.draw + 24)
    if len(bones) != word(f.v, sk + 108):
        raise ValueError("Invalid physics skeleton count")
    parents = [b["parent"] if b["parent"] is not None else NONE for b in bones]
    return verify_pose(parents, *(_array(f, f.ptr(sk+k), (len(bones), 4, 4))[:, :, :3]
                                  for k in (56, 48)))


def _span(row):
    size, start = map(int, row[2:4])
    return slice(start, start + size)


def _box_cage(points, cells, bounds):
    """Recover the logical axes of a *complete* regular, non-simulated cage.

    Use the original corner order (u=4, v=2, w=1) and connectivity. A positive
    Jacobian alone is insufficient if an axis is reversed on a mirrored lid.
    """
    import itertools
    directions = ((np.arange(8)[:, None] >> [2, 1, 0]) & 1)
    logical = np.full((len(points), 3), np.nan)
    logical[cells[0]] = directions
    for _ in range(len(cells)):
        remaining = np.isnan(logical[:, 0]).sum()
        for row in cells:
            known = np.flatnonzero(np.isfinite(logical[row, 0]))
            if not len(known):
                continue
            origins = logical[row[known]] - directions[known]
            if not (origins == origins[0]).all():
                return None
            logical[row] = origins[0] + directions
        if not np.isnan(logical).any():
            break
        if np.isnan(logical[:, 0]).sum() >= remaining:
            return None
    logical -= logical.min(0)
    size = logical.max(0)
    if (size.prod() != len(cells) or (size+1).prod() != len(points)
            or len(np.unique(logical, axis=0)) != len(points)):
        return None
    basis = (points[cells[:, [4, 2, 1]]] - points[cells[:, :1]]).mean(0)
    basis /= np.maximum(np.linalg.norm(basis, axis=1, keepdims=True), 1.e-12)
    axes = list(max(itertools.permutations(range(3)),
                    key=lambda order: np.abs(basis[list(order), range(3)]).sum()))
    signs = basis[axes, range(3)]
    if (np.abs(signs) < .6).any():
        return None
    unit = (logical/size)[:, axes]
    candidate = bounds[0] + np.where(signs < 0, 1.-unit, unit)*(bounds[1]-bounds[0])
    def orientation(p):
        return np.linalg.det(p[cells[:, [4, 2, 1]]] - p[cells[:, :1]])
    if (orientation(points)*orientation(candidate) > 0).all():
        return candidate


def _independent_region(points, target, delta, elastic, cells):
    # The solver owns the rest lengths of spring-backed panels. Translating
    # their rest pose is safe, rescaling the springs would change the physics.
    if elastic or target is None:
        return points + delta
    # A shallow deck lid and a tall tailgate need different cells. Keep all
    # original corners, connectivity and orientation with a positive affine fit.
    lo, hi = points.min(0), points.max(0)
    lower, upper = np.asarray(target, float)
    if not np.isfinite(target).all() or (upper <= lower).any():
        raise ValueError("Invalid independent damage region")
    bounds = np.array([np.minimum(lo + delta, lower), np.maximum(hi + delta, upper)])
    if (bounds[1]-bounds[0] > hi-lo+1.e-4).any():
        fitted = _box_cage(points, cells, bounds)
        if fitted is not None:
            return fitted
    return points+delta


def _supported_cage(grid, native, fitted, cells):
    """Attach the panel's rest corners where the body can represent them.

    Independent cages may be wider or taller than a curved parent surface.
    Storing the box but clipping just the attachment weights lets the two
    disagree as soon as the opening articulates. Keep both linked copies
    on the same decoded points. Leave intentional native offsets alone.
    """
    def supported(xyz):
        return grid.decode(grid.project(0,xyz))

    bound = supported(fitted)
    if np.allclose(bound, fitted, atol=1.e-4, rtol=0):
        return fitted
    if not np.allclose(supported(native), native, atol=1.e-4, rtol=0):
        return fitted

    # A very short parent could map both edges onto the same face. Reject
    # collapsed or inverted cells at every corner, including mirrored cages.
    def volume(xyz):
        p = xyz[cells]
        corners = np.arange(8)
        adjacent = corners[:,None] ^ np.array([4,2,1])
        return np.linalg.det(p[:,adjacent]-p[:,:,None])

    quantized = bound.astype("<f4").astype(float)
    old, new = volume(native), volume(quantized)
    if ((np.ptp(quantized[cells],axis=1) < 1.e-7).any()
            or (old*new <= 0).any() or (np.abs(new) < 1.e-5*np.abs(old)).any()):
        return native
    return quantized


def adjusted_grid(grid, original, world, regions=None, *, limits=None):
    """Adapt separate cages in pairs. A shared body corner must remain identical."""
    offsets = world[:, 3, :3] - original[:, 3, :3]
    blocks = grid.blocks
    points = grid.points.copy()
    body = grid.points[_span(blocks[0])]
    moved = set()
    inherited = {}
    for i, block in enumerate(blocks[1:], 1):
        joint, other = int(block[6]), int(block[10])
        target = (regions or {}).get(joint)
        if other <= i or (np.linalg.norm(offsets[joint]) < 3.e-6 and target is None):
            continue
        primary = _span(block)
        a = grid.points[primary]
        if other == NONE:
            if block[8] == NONE:
                parent = int(block[7])
                if (target is None and 0 < parent < len(blocks)
                        and tuple(grid.bones[joint, 1:4]) == (blocks[parent, 6], parent, i)
                        and np.allclose(original[joint, :3, :3], world[joint, :3, :3], atol=2.e-6, rtol=0)):
                    inherited.setdefault(parent, []).append(i)
                continue
            pair = (i,)
        else:
            if other >= len(blocks) or blocks[other, 10] != i or blocks[other, 6] != joint:
                raise ValueError("Invalid linked deformation pair")
            b = grid.points[_span(blocks[other])]
            if a.shape != b.shape or not np.allclose(a, b, atol=2.e-6, rtol=0):
                continue
            pair = (i, other)
        if (np.max(np.abs(a[:, None] - body), axis=2) < 2.e-6).any():
            continue
        local = grid.indices[grid.owner == i] - primary.start
        elastic = any(blocks[j, 8] != NONE for j in pair)
        fitted = _independent_region(a, target, offsets[joint], elastic, local)
        if (len(pair) == 2 and not elastic and all(blocks[j, 7] == 0 for j in pair)
                and not np.allclose(fitted, a, rtol=0, atol=1.e-6)):
            supported = _supported_cage(grid, a, fitted, local)
            if limits is not None and supported is not fitted:
                displacement = np.linalg.norm(supported - fitted, axis=1)
                limits[joint] = dict(retainedNative=supported is a,
                                     maxAdjustmentMetres=round(float(displacement.max()), 6))
            fitted = supported
        if np.allclose(fitted, a, rtol=0, atol=1.e-6):
            continue
        for j in pair:
            points[_span(blocks[j])] = fitted
            moved.add(j)
    # A passive child (for example a splitter on a moving bumper) may have
    # a separate cage with no spring solver or paired block. Its validated
    # parent links remain valid under a common translation only. Check the
    # actual fitted corners, independent of block order and nesting depth.
    pending = list(moved)
    while pending:
        parent = pending.pop()
        section = _span(blocks[parent])
        for child in inherited.pop(parent, ()):
            delta = offsets[blocks[child, 6]]
            if not np.allclose(points[section] - grid.points[section], delta, atol=2.e-6, rtol=0):
                continue
            span = _span(blocks[child])
            native = grid.points[span]
            if ((np.max(np.abs(native[:, None] - body), axis=2) < 2.e-6).any()
                    or not np.allclose(grid.decode(grid.project(parent, native)), native, atol=1.e-4, rtol=0)):
                continue
            points[span] = native + delta
            moved.add(child)
            pending.append(child)
    if not moved:
        return grid
    result = Lattice(blocks, points.astype("<f4"), grid.indices)
    result.bones = grid.bones
    result.changed = moved
    return result


def _spring_parent(grid, child, links):
    """The spring solver can be attached above its immediate cage parent."""
    if not len(links) or (links[:,0] >= len(grid.owner)).any():
        raise ValueError("Invalid spring attachment cell")
    owners = grid.owner[links[:,0]]
    if np.any(owners!=owners[0]):
        raise ValueError("Ambiguous native spring attachment region")
    region = int(owners[0])
    seen = {child}
    parent = int(grid.blocks[child,7])
    while 0 <= parent < len(grid.blocks) and parent not in seen:
        if parent == region:
            return region
        seen.add(parent)
        parent = int(grid.blocks[parent,7])
    raise ValueError("Native spring attachment is not on an ancestor")


def _rest_pose(f, base, original, grid):
    """Move independent spring sets and preserve their offsets to the parent."""
    moved = set()
    for i in sorted(grid.changed):
        block = grid.blocks[i]
        solver = int(block[8])
        if solver == NONE:
            continue
        if not 0 < solver < word(f.v, base+0xf8) or solver in moved:
            raise ValueError("Invalid independent deformation solver")
        moved.add(solver)
        at = f.ptr(base+0xf0) + solver*360
        count, capacity = struct.unpack_from("<HH", f.v, at+8)
        if not 0 < count <= capacity or count > block[2]:
            raise ValueError("Invalid rest point count")
        points = _array(f, f.ptr(at), (count, 4))
        delta = grid.points[_span(block)] - original.points[_span(block)]
        if (not np.isfinite(points).all() or not np.allclose(delta, delta[0], atol=1.e-6, rtol=0)):
            raise ValueError("Unsupported change to spring lengths")
        points[:, :3] += delta[0]
        if word(f.v, base+0x130) != len(grid.blocks):
            raise ValueError("Inconsistent spring attachment count")
        table = f.ptr(base+0x128) + i*120
        size, capacity = struct.unpack_from("<II", f.v, table)
        if size:
            if size > capacity or size < count:
                raise ValueError("Invalid spring attachment size")
            links = _array(f, f.ptr(table+8), (size, 4), "<u2")
            # Some edge constraints intentionally attach inside the body.
            # Do not snap these anchors onto the visible outer skin.
            parent = _spring_parent(original, i, links)
            _attach(grid, links, original.decode(links) + delta[0], parent)
    return len(moved)


def _table(f, base, field, cols, n=None):
    count, capacity = struct.unpack_from("<HH", f.v, base+field+8)
    if not count or count > capacity or n is not None and count != n:
        raise ValueError("Inconsistent damage attachment table")
    return _array(f, f.ptr(base+field), (count, cols), "<u2")


def _attach(grid, rows, xyz, region):
    if (rows[:, 0] >= len(grid.owner)).any() or not (grid.owner[rows[:, 0]] == region).all():
        raise ValueError("Damage attachment leaves its original parent")
    rows[:] = grid.project(region, xyz)
    return float(np.max(np.linalg.norm(grid.decode(rows) - xyz, axis=1), initial=0.))


def update_grid(f, grid, world, moved):
    base = f.ptr(0xa0)
    changed = grid.changed
    if changed:
        n = len(grid.owner)
        pts = _array(f, f.ptr(base+0x40), grid.points.shape)
        box = _array(f, f.ptr(base+0xd0), (n, 2, 4))
        count = int(grid.blocks[0, 2])
        links = _table(f, base, 0x70, 4, len(pts)-count)
        for i, block in enumerate(grid.blocks[1:], 1):
            section = _span(block)
            parent = int(block[7])
            if i in changed:
                pts[section] = grid.points[section]
                mask = grid.owner == i
                box[mask, 0] = grid.lo[mask][:, [0, 1, 2, 0]]
                box[mask, 1] = grid.hi[mask][:, [0, 1, 2, 0]]
            if i in changed or parent in changed:
                rows = links[section.start-count:section.stop-count]
                _attach(grid, rows, pts[section], parent)
    bones = _table(f, base, 0x20, 24, len(grid.bones))
    if not np.allclose(bones[:, 8:16].view("<f4")[:, :3], world[:, 3, :3], atol=5.e-6, rtol=0):
        raise ValueError("Native damage joint does not follow the current skeleton")
    worst = 0.
    updated = 0
    for i, bone in enumerate(bones):
        block = int(bone[2])
        if bone[4] != NONE and (moved[i] or block in changed):
            error = _attach(grid, bones[i:i+1, 4:8], world[i:i+1, 3, :3], block)
            worst = max(worst, error)
            updated += 1
    return {"attachedJoints": updated, "independentBlocks": len(changed),
            "maxAnchorOutsideMetres": round(worst, 6)}


def _world_box(box, frame):
    centre = box.mean(axis=0) @ frame[:3] + frame[3]
    radius = (box[1] - box[0]) * .5 @ np.abs(frame[:3])
    return np.array([centre - radius, centre + radius])


def _box(f, at):
    return np.array([_array(f, at+offset, (3,)) for offset in (48, 32)], float)


def _store(f, at, value):
    if not np.isfinite(value).all():
        raise ValueError("Invalid physics bounds")
    struct.pack_into("<3f", f.v, at, *value)


def _tree_bounds(nodes, boxes):
    """Refit a preorder tree in place, keeping all signed indices and split order."""
    if len(nodes) != 2 * len(boxes) - 1:
        raise ValueError("Unexpected native collision tree size")
    stack = []
    used = set()
    for i in reversed(range(len(nodes))):
        node = nodes[i]
        index, leaf = map(int, node[6:])
        if leaf == 1 and 0 <= index < len(boxes) and index not in used:
            node[:6] = boxes[index].ravel()
            used.add(index)
            stack.append(1)
        elif leaf == 0 and len(stack) >= 2:
            left, right = stack.pop(), stack.pop()
            if index != 1 + left + right:
                raise ValueError("Invalid native collision subtree size")
            a, b = nodes[i+1], nodes[i+1+left]
            node[:3] = np.minimum(a[:3], b[:3])
            node[3:6] = np.maximum(a[3:6], b[3:6])
            stack.append(index)
        else:
            raise ValueError("Duplicate or corrupt native collision leaf")
    if stack != [len(nodes)] or len(used) != len(boxes):
        raise ValueError("Disconnected native collision tree")


def _refit_tree(f, root, shapes, transforms):
    bounds = np.asarray([_world_box(_box(f, shape), mat)
                         for shape, mat in zip(shapes, transforms, strict=True)])
    lo, hi = bounds[:, 0].min(axis=0), bounds[:, 1].max(axis=0)
    centre, radius = (hi + lo) / 2, (hi - lo) / 2
    if not (radius > 0).all():
        raise ValueError("Empty collision composite")
    tree = f.ptr(root + 0xa0)
    count, capacity = struct.unpack_from("<II", f.v, tree+88)
    if count > capacity:
        raise ValueError("Invalid collision tree capacity")
    nodes = _array(f, f.ptr(tree+80), (count, 8), "<i2")
    scale = 32767. / radius
    quantized = (bounds-centre) * scale
    quantized[:, 0] = np.floor(quantized[:, 0])
    quantized[:, 1] = np.ceil(quantized[:, 1])
    _tree_bounds(nodes, np.clip(quantized, -32768, 32767))
    for k, vector in enumerate((lo, hi, centre, scale, 1. / scale)):
        _store(f, tree+16*k, vector)
    for k, vector in enumerate((hi, lo, centre)):
        _store(f, root+32+16*k, vector)
    struct.pack_into("<f", f.v, root+20, np.linalg.norm(radius))


def _mesh(f, shape, mat, count, field):
    if word(f.v, shape + (208 if field == 176 else 132), "I") != count:
        raise ValueError("Inconsistent collision vertex count")
    raw = _array(f, f.ptr(shape + field), (count, 3), "<i2")
    local = raw.astype(float)*_array(f, shape+144, (3,)) + _array(f, shape+160, (3,))
    return local @ mat[:3] + mat[3]


def _collision_links(f, grid, shapes, transforms, modified):
    base = f.ptr(0xa0)
    index = _table(f, base, 0xc0, 1, len(shapes))
    descriptors = _table(f, base, 0x90, 24)
    full = _table(f, base, 0xa0, 4)
    inner = _table(f, base, 0xb0, 4, len(full))
    worst = 0.
    updated = 0
    used = np.zeros(len(full), bool)
    for i, desc in enumerate(descriptors):
        child = int(desc[6])
        if child >= len(shapes) or index[child, 0] != i:
            raise ValueError("Inconsistent collision damage owner")
        shape = shapes[child]
        if f.v[shape + 16] != 4:
            continue
        count, start = map(int, desc[16:18])
        span = slice(start, start + count)
        if not count or start+count > len(full) or used[span].any():
            raise ValueError("Overlapping collision damage ranges")
        used[span] = True
        for rows, field in ((full[span], 176), (inner[span], 120)):
            if (rows[:, 0] >= len(grid.owner)).any():
                raise ValueError("Invalid collision damage cell")
            region = int(grid.owner[rows[0, 0]])
            if child in modified or region in grid.changed:
                xyz = _mesh(f, shape, transforms[child], count, field)
                worst = max(worst, _attach(grid, rows, xyz, region))
                updated += count
    return dict(collisionVertices=updated, maxCollisionOutsideMetres=round(worst, 6))


def _physical_parts(f, bones):
    from collision_fit import read_envelope
    count, envelope, _ = read_envelope(f)
    root = f.ptr(f.ptr(16)+32)
    if f.ptr(root+120) != f.ptr(root+128):
        raise ValueError("Unsupported split native physics transforms")
    transforms = _array(f, f.ptr(root+120), (count, 4, 4))[:, :, :3]
    shapes = [f.ptr(f.ptr(root+112)+i*8) for i in range(count)]
    if len(set(shapes)) != count:
        raise ValueError("Shared native collision shapes cannot be independently fitted")
    groups = read_groups(f, bones)
    return root, envelope, transforms, shapes, groups


def _child_frame(f, child, world):
    """The fragment child stores a rigid local pose in addition to the composite."""
    from vehicle_scene import affine
    start = f.ptr(40) + child*80
    q, position = _array(f, start, (2,4)).astype(float)
    if not np.isfinite(q).all() or not np.isfinite(position[:3]).all():
        raise ValueError("Non-finite local collision pose")
    frame = np.array(affine(dict(rotation=q.tolist(), translation=position[:3].tolist()))).T
    return (frame @ world)[:,:3]


def _write_child_frame(f, child, world, target):
    """Convert the final contact frame back into its joint's local frame."""
    from joint_pose import rotation_quaternion
    frame = np.eye(4)
    frame[:,:3] = target
    local = frame @ np.linalg.inv(world)
    start = f.ptr(40) + child*80
    q = rotation_quaternion(local[:3,:3])
    if q @ _array(f, start, (4,)) < 0:
        q = -q
    struct.pack_into("<4f", f.v, start, *q)
    _store(f, start+16, local[3,:3])
    if not np.allclose(_child_frame(f, child, world), target, atol=3.e-5, rtol=0.):
        raise ValueError("Could not reconcile local and composite collision poses")


def verify_child_frames(f, bones, world):
    """A refit must survive the native reconstruction from the child table."""
    _, _, transforms, _, groups = _physical_parts(f, bones)
    for bone in bones:
        name = bone["name"]
        if name not in groups:
            continue
        for child in groups[name]["children"]:
            actual = _child_frame(f, child, world[bone["index"]])
            if not np.allclose(actual, transforms[child], atol=3.e-5, rtol=0.):
                raise ValueError(f"{name} has inconsistent local and composite collision poses")


def _fit_mesh(f, shape, child, old, target):
    """Fit a native convex hull without changing its indices, faces or margin.

    For a positive diagonal map, scaling the quantization steps transforms
    both the full and margin vertex arrays identically. Transform the moments
    about the mass centre using the same fixed child mass.
    """
    child_record = f.ptr(40) + child*80
    factors = (target[1] - target[0]) / (old[1] - old[0])
    if not np.isfinite(factors).all() or (factors <= 0.).any():
        raise ValueError("Invalid collision mesh scale")
    inertia = _array(f, shape+96, (4,)).astype(float)
    part = _array(f, child_record+32, (4,)).astype(float)
    if not np.allclose(part[:3], part[3]*inertia[:3], atol=2.e-5):
        raise ValueError("Incompatible native child inertia")
    centre = _array(f, shape+64, (3,)).astype(float)
    half = (target[1]-target[0]) / 2
    for field in (64, 80, 160):
        point = _array(f, shape+field, (3,)).astype(float)
        _store(f, shape+field, target[0]+(point-old[0])*factors)
    _store(f, shape+144, _array(f, shape+144, (3,))*factors)
    _store(f, shape+48, target[0])
    _store(f, shape+32, target[1])
    radius = np.linalg.norm(half + np.abs(centre-old.mean(0))*factors)
    struct.pack_into("<f", f.v, shape+20, radius)
    moments = (inertia[:3].sum() / 2 - inertia[:3]) * factors**2
    fitted = moments.sum() - moments
    if (fitted < -1.e-6).any():
        raise ValueError("Invalid fitted collision inertia")
    _store(f, shape+96, fitted)
    _store(f, child_record+32, fitted * part[3])
    struct.pack_into("<f", f.v, shape+108, inertia[3] * factors.prod())


def _fit_dummy(f, shape, index, frame, old, target):
    """Refit an axis-aligned box and retain its original mass and contact flags."""
    if (not np.allclose(frame[:3], np.eye(3), atol=1.e-6)
            or not np.allclose(old.mean(0), 0., atol=1.e-6)
            or not np.allclose(_array(f, shape+64, (2, 4))[:, :3], 0., atol=1.e-6)):
        return False
    half = (target[1]-target[0]) / 2
    if not np.isfinite(half).all() or (half <= 0.).any():
        raise ValueError("Invalid fitted collision box")
    inertia = _array(f, shape+96, (4,))
    child = _array(f, f.ptr(40)+index*80+32, (4,))
    if not np.allclose(child[:3], child[3]*inertia[:3], atol=2.e-5):
        raise ValueError("Incompatible box inertia")
    frame[3] = target.mean(0)
    _store(f, shape+48, -half)
    _store(f, shape+32, half)
    struct.pack_into("<f", f.v, shape+20, np.linalg.norm(half))
    inertia[:3] = (half @ half - half**2) / 3.
    inertia[3] = 8. * half.prod()
    child[:3] = inertia[:3]*child[3]
    return True


def _fit_target(box, frame, target, envelope):
    # A rotated contact hull must fit into the target even when projecting
    # the world AABB onto local axes would make it much wider.
    target = np.asarray(target, float)
    if target.shape != (2, 3) or not np.isfinite(target).all() or (target[1] <= target[0]).any():
        raise ValueError("Invalid fitted part bounds")
    lo, hi = np.maximum(envelope[0], target[0]), np.minimum(envelope[1], target[1])
    if (hi <= lo).any():
        return None
    local = (box[1]-box[0]) / 2
    if (local <= 0.).any():
        return None
    wanted = (hi-lo) / 2
    basis = frame[:3]
    scale = wanted / (local @ np.abs(basis))
    # Limit aspect changes for thin moving panes and inward-facing trim.
    factor = np.clip(np.abs(basis) @ scale, .5, 1.65)
    factor *= min(1., (wanted / ((local * factor) @ np.abs(basis))).min())
    if (factor < .35).any():
        return None
    centre = ((lo+hi) / 2 - frame[3]) @ basis.T
    return np.array([centre-local*factor, centre+local*factor])


def sync(f, bones, grid, *, targets=None, panes=None, roof=None, pane_fit=None, lamp_fit=None, inserts=()):
    """Run after all pose changes and before packing each private fragment."""
    original = np.array([b["bind_matrix"] for b in bones], float).reshape(-1, 4, 4)
    world = frames(f, bones)
    moved = np.max(np.abs(world - original), axis=(1, 2)) > 3.e-6
    root, envelope, transforms, shapes, groups = _physical_parts(f, bones)
    changed = set()
    fitted, skipped = [], []
    targets = targets or {}
    oriented = {}
    if panes:
        from vehicle_glass import read_windows
        from glass_contact import align
        from glass_roof import outer_indices
        windows = read_windows(f.v)
        insert_for = {s.child:s for s in inserts}
        for s in inserts:
            if s.absent and s.child not in windows:
                # A contact template only. Its Medium geometry slot is never written to Base.
                windows[s.child] = s.medium_record
    by_name = {b["name"]: b["index"] for b in bones}
    regions = {by_name[name]: target for name, target in targets.items() if name in by_name}
    limits = {}
    adjusted = adjusted_grid(grid, original, world, regions, limits=limits)
    chassis = targets.get("chassis")
    for name, group in groups.items():
        joint = by_name[name]
        for index in group["children"]:
            shape = shapes[index]
            mat = transforms[index]
            old = _box(f, shape)
            before = _world_box(old, mat)
            if moved[joint]:
                # Retain any intentional local offset in a child shape.
                frame = np.eye(4)
                frame[:, :3] = mat
                mat[:] = (frame @ np.linalg.inv(original[joint]) @ world[joint])[:, :3]
                changed.add(index)
            kind = f.v[shape+16]
            if kind != 4 and not (kind == 3 and name == "chassis_dummy"):
                continue
            target = targets.get(name)
            if chassis is not None and name in ("chassis", "chassis_lowlod", "chassis_dummy"):
                # Keep the native partition of the shell. Its underside must
                # not follow the tyres or a low exhaust into the road.
                span = (chassis[1]-chassis[0])/(envelope[1]-envelope[0])
                target = chassis[0] + (before - envelope[0])*span
                target[:, 2] = before[:, 2]
            sheet = panes.get(name) if panes and index in windows and len(group["children"]) == 1 else None
            if target is None and (sheet is None or kind != 4):
                continue
            if kind == 3:
                if _fit_dummy(f, shape, index, mat, old, target):
                    _write_child_frame(f, index, world[joint], mat)
                    fitted.append(name)
                    changed.add(index)
                else:
                    skipped.append(name)
                continue
            local = _fit_target(old, mat.astype(float), target, envelope) if target is not None else None
            if sheet is not None:
                hull = _mesh(f, shape, np.eye(4)[:, :3], word(f.v, shape+208, "I"), 176)
                result = align(windows[index], hull, mat, old, sheet, envelope, local,
                               faces=outer_indices(f, shape))
                if index in insert_for and insert_for[index].anchor is not None:
                    from glass_contact import seat_insert
                    slot = insert_for[index]
                    if name != slot.name or slot.anchor not in panes:
                        raise ValueError("Fixed glass no longer matches its door")
                    result = seat_insert(windows[index], hull, mat, old, sheet, envelope, local,
                                         outer_indices(f, shape), result, panes[slot.anchor])
                if result is not None:
                    local, pose, baseline, error = result
                    mat[:3] = pose
                    _write_child_frame(f, index, world[joint], mat)
                    changed.add(index)
                    oriented[name] = dict(boxErrorMetres=baseline, surfaceErrorMetres=error)
            if local is None:
                skipped.append(name)
            elif not np.allclose(old, local, rtol=0, atol=1.e-5):
                _fit_mesh(f, shape, index, old, local)
                fitted.append(name)
                changed.add(index)
    roof_report = None
    if roof:
        from glass_roof import seat
        contacts, surface = roof
        if contacts and all(name in groups and tuple(groups[name]["children"]) == (index,)
                            and index not in changed and name not in targets for name, index in contacts.items()):
            result = seat(f, shapes, transforms, contacts, surface, envelope)
            if result is not None:
                poses, roof_report = result
                for name, pose in poses.items():
                    index = contacts[name]
                    transforms[index] = pose
                    _write_child_frame(f, index, world[by_name[name]], transforms[index])
                    changed.add(index)
    if changed:
        _refit_tree(f, root, shapes, transforms.astype(float))
    report = dict(physicsParts=len(changed), hullsFitted=fitted, retainedHulls=skipped)
    if roof_report:
        report["roofContacts"] = roof_report
    if limits:
        report["bodyLimitedCages"] = {bones[j]["name"]: entry for j, entry in limits.items()}
    if oriented:
        report["orientedPanes"] = oriented
    if pane_fit is not None:
        adjusted = pane_fit.apply(adjusted, f, groups, shapes, transforms)
        report["glassSupport"] = {str(k): v for k,v in pane_fit.report.items()}
    if lamp_fit:
        import lamp_support
        adjusted, light_report = lamp_support.apply(adjusted, world, lamp_fit)
        if light_report:
            report["lampSupport"] = light_report
    if word(f.v, 0xa0, "Q"):
        report["translatedSpringSets"] = _rest_pose(f, f.ptr(0xa0), grid, adjusted)
        report.update(update_grid(f, adjusted, world, moved))
        report.update(_collision_links(f, adjusted, shapes, transforms, changed))
    return adjusted, report
