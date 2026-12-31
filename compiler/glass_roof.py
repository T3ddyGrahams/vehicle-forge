"""Rigidly seat a set of fixed roof contacts on one closed, solid body skin."""
from collections import defaultdict

import numpy as np

from panels import word


ROOF_PARTS = frozenset(("sunroof_f", "sunroof_r"))


def placeholders(groups, records, skeleton, *, base):
    """Prove a complete set of inactive roof contacts for a single stock tier.

    Group ownership alone is inconclusive. The same names can describe a
    genuine breakable insert, even when an adjacent section is an empty shell.
    A missing Base entry is accepted only with two explicit nearer sentinels.
    """
    import struct

    parents = {b["name"]: skeleton[b["parent"]]["name"] for b in skeleton
               if b["parent"] is not None and 0 <= b["parent"] < len(skeleton)}
    contacts = {}
    for name in sorted(ROOF_PARTS.intersection(groups)):
        group = groups[name]
        parent = parents.get(name)
        if (group.get("parent") != "chassis" or len(group["children"]) != 1
                or not (parent == "chassis" or
                        (parent == name + "_anim" and parents.get(parent) == "chassis"
                         and parent not in groups))):
            return {}
        child, = group["children"]
        record = records.get(child)
        if record is None:
            if not base:
                return {}
        elif len(record) < 78 or struct.unpack_from("<3H", record, 72) != (1, 1, 0):
            return {}
        contacts[name] = child
    return contacts if len(set(contacts.values())) == len(contacts) else {}


def shared(tiers, grid, layout):
    """Keep the original contact partition or leave the entire assembly alone."""
    if len(tiers) != 3 or not tiers[0] or any(t != tiers[0] for t in tiers[1:]):
        return {}
    roots = set(map(int, grid.blocks[:, 6]))
    for joint, (name, parent) in enumerate(layout):
        if name in tiers[0] and (joint in roots or
                                 (layout[parent][0] != "chassis" and parent in roots)):
            return {}
    return tiers[0]


def skin(doc, data, config, ref, materials, rig, shell):
    """Use only the actual, non-articulated painted chassis in the fitted scene."""
    from articulation import _fit_points, options
    from complex_drawable import scene_instances
    from glb_geometry import rows
    from light_assignments import triangles as indices
    from vehicle_glass import GLASS_SHADER

    controls = options(config)
    if (controls.get("mode", "auto") != "auto" or controls.get("collision", "fit") != "fit"
            or "chassis" in controls.get("colliders", {}) or not shell):
        return None
    body = []
    glazing = []
    for node, transform, wheel in scene_instances(doc, config, ref, with_nodes=True):
        if wheel or node in rig.hidden:
            continue
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        index = mesh.get("_source_primitives", range(len(mesh["primitives"])))
        for j, part in zip(index, mesh["primitives"], strict=True):
            key = node, j
            slot = part["material"]
            glass = materials[slot]["shader"] == f"{GLASS_SHADER:08x}"
            if not glass and (slot not in shell or key in rig.selected or key in rig.panes
                              or key in rig.fixed_glass or key in rig.pane_traces):
                continue
            raw = rows(doc, data, part["attributes"]["POSITION"], "VEC3", (5126,))
            xyz = _fit_points(transform, raw)
            tri = xyz[indices(doc, data, part)]
            if glass:
                normal = _normals(tri)
                glazing.append(tri[np.abs(normal[:, 2]) > .9 * np.linalg.norm(normal, axis=1)])
            else:
                if np.linalg.det(np.asarray(transform)[:3, :3]) < 0:
                    tri = tri[:, [0, 2, 1]]
                body.append(tri)
    if not body:
        return None
    return np.concatenate(body), np.concatenate(glazing) if glazing else None


def seat(f, shapes, transforms, contacts, surface, envelope):
    """Fit the same closed sheet to every proven roof child or none of them."""
    from physics_pose import _box

    body, glazing = surface
    panels = {}
    for name, child in contacts.items():
        frame = transforms[child].astype(float)
        faces = triangles(f, shapes[child], frame)
        if faces is None or not len(faces):
            return None
        if glazing is not None and len(glazing):
            lo = faces.min((0, 1)) - [0., 0., .20]
            hi = faces.max((0, 1)) + [0., 0., .02]
            if ((glazing.max(1) >= lo) & (glazing.min(1) <= hi)).all(axis=1).any():
                return None
        panels[name] = faces, _box(f, shapes[child]), frame
    return align(panels, body, envelope)


def outer_indices(f, shape):
    """Read type-4 outer indices in contact vertex order, never the inner bevel."""
    from physics_pose import _array

    if f.v[shape + 16] != 4:
        return None
    count = word(f.v, shape + 208, "I")
    faces = word(f.v, shape + 212, "I")
    if not count or not faces or count != word(f.v, shape + 132):
        return None
    records = _array(f, f.ptr(shape + 136), (faces, 8), "<u2")
    indices = records[:, 2:5]
    if (records[:, 1] >> 8).any() or indices.max() >= count:
        return None
    return indices


def triangles(f, shape, frame):
    """Read the actual type-4 outer faces in vehicle space, without changing either hull."""
    from physics_pose import _mesh

    indices = outer_indices(f, shape)
    if indices is None:
        return None
    points = _mesh(f, shape, frame, word(f.v, shape + 208, "I"), 176)
    return points[indices]


def _normals(faces):
    return np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])


def _upper(faces):
    # Only exterior, upward-facing metal. This also separates the two contact skins.
    normals = _normals(faces)
    return faces[normals[:, 2] > .75 * np.linalg.norm(normals, axis=1)]


def _surface(body, lo, hi):
    """Find one continuous surface over the whole rectangle, including between samples.

    Every internal edge must have a reverse mate at the same XYZ coordinates.
    With upward winding, the projected coverage cannot change inside a region
    without a boundary edge. The overlap calculation checks its multiplicity.
    """
    nearby = ((body.max(1) >= lo) & (body.min(1) <= hi)).all(axis=1)
    faces = _upper(body[nearby])
    if not len(faces):
        return None
    points, ids = np.unique(faces.reshape(-1, 3), axis=0, return_inverse=True)
    links = defaultdict(list)
    for i, (a, b, c) in enumerate(ids.reshape(-1, 3)):
        for x, y in ((a, b), (b, c), (c, a)):
            links[min(x, y), max(x, y)].append((i, x < y))
    neighbors = [set() for _ in faces]
    boundary = set()
    for (a, b), rows in links.items():
        if len(rows) == 2 and rows[0][1] != rows[1][1]:
            i, j = rows[0][0], rows[1][0]
            neighbors[i].add(j)
            neighbors[j].add(i)
        elif ((np.maximum(points[a], points[b])[:2] > lo[:2]).all()
              and (np.minimum(points[a], points[b])[:2] < hi[:2]).all()):
            boundary.update(i for i, _ in rows)
    found = None
    unseen = set(range(len(faces)))
    while unseen:
        stack = [unseen.pop()]
        group = set(stack)
        while stack:
            for i in neighbors[stack.pop()] & unseen:
                unseen.remove(i)
                group.add(i)
                stack.append(i)
        patch = faces[sorted(group)]
        if (patch.min((0, 1))[:2] > lo[:2]).any() or (patch.max((0, 1))[:2] < hi[:2]).any():
            continue
        if found is not None or group & boundary:
            return None
        found = patch
    return found


def _clip(face, skin):
    """Intersect the two projected triangles, retaining the contact heights."""
    polygon = list(face)
    for start, end in zip(skin, skin[[1, 2, 0]]):
        dx, dy = (end - start)[:2]
        distances = [dx * (p[1] - start[1]) - dy * (p[0] - start[0]) for p in polygon]
        kept = []
        for j, (point, d) in enumerate(zip(polygon, distances)):
            prev = distances[j - 1]
            if (prev < 0.) != (d < 0.):
                kept.append(point + (polygon[j - 1] - point) * (d / (d - prev)))
            if d >= 0.:
                kept.append(point)
        if len(kept) < 3:
            return []
        polygon = kept
    return [(polygon[0], a, b) for a, b in zip(polygon[1:], polygon[2:])]


def _overlay(mesh, skin):
    # On a clipped triangle both heights are affine. All extrema of their gap
    # occur at these vertices, even along a narrow crease between the panels.
    low, high = skin.min(1)[:, :2], skin.max(1)[:, :2]
    fragments, owners = [], []
    for face in mesh:
        hits = ((low < face.max(0)[:2]) & (high > face.min(0)[:2])).all(1)
        for i in np.flatnonzero(hits):
            clipped = _clip(face, skin[i])
            fragments.extend(clipped)
            owners.extend([i] * len(clipped))
    if not fragments:
        return None
    source = np.asarray(fragments)
    areas = _normals(source)[:, 2]
    if not np.isclose(areas.sum(), _normals(mesh)[:, 2].sum(), rtol=1.e-7, atol=1.e-10):
        return None
    normals = _normals(skin)[owners]
    target = source.copy()
    delta = source - skin[owners, :1]
    target[:, :, 2] -= np.einsum("ijk,ik->ij", delta, normals) / normals[:, 2, None]
    return source, target, areas

def _fit(source, target, weights):
    # Three equal-weight quadrature points per triangle integrate the first
    # and second moments exactly. Tessellation density cannot bias the fit.
    sample = np.eye(3) * .5 + 1. / 6.
    a = (sample @ source).reshape(-1, 3)
    b = (sample @ target).reshape(-1, 3)
    weights = np.repeat(weights / (3. * weights.sum()), 3)
    centre = weights @ a
    goal = weights @ b
    u, _, vt = np.linalg.svd((a - centre).T @ ((b - goal) * weights[:, None]))
    u[:, -1] *= np.sign(np.linalg.det(u @ vt))
    rotation = u @ vt
    return rotation, goal - centre @ rotation, goal[2] - centre[2]


def _faces(data):
    array = np.asarray(data, dtype=float)
    if array.ndim != 3 or array.shape[1:] != (3, 3) or not np.isfinite(array).all():
        return None
    return array


def align(panels, body, envelope):
    """Propose new world poses together or leave the complete set unchanged.

    The caller supplies only private static roof children without a source
    pane, break map or independent damage region, and opaque rigid chassis
    triangles. Each value is (world triangles, local box, world frame).
    All coordinates use metres and row vectors. No input is modified.
    """
    if not panels or not set(panels) <= {"sunroof_f", "sunroof_r"}:
        return None
    body = _faces(body)
    envelope = np.asarray(envelope, dtype=float)
    if (body is None or envelope.shape != (2, 3) or not np.isfinite(envelope).all()
            or (envelope[0] >= envelope[1]).any()):
        return None
    pieces, frames = [], {}
    for name in sorted(panels):
        faces, box, frame = panels[name]
        mesh = _faces(faces)
        box, frame = np.asarray(box, float), np.asarray(frame, float)
        if (mesh is None or box.shape != (2, 3) or frame.shape != (4, 3)
                or not np.isfinite(box).all() or not np.isfinite(frame).all()
                or (box[1] <= box[0]).any() or np.linalg.det(frame[:3]) <= 0.
                or not np.allclose(frame[:3] @ frame[:3].T, np.eye(3), atol=1.e-5)):
            return None
        local = (mesh - frame[3]) @ frame[:3].T
        if (local < box[0] - 1.e-4).any() or (local > box[1] + 1.e-4).any():
            return None
        top = _upper(mesh)
        if not len(top):
            return None
        pieces.append(top)
        frames[name] = (box, frame)
    contact = np.concatenate(pieces)
    lo, hi = contact.min((0, 1)), contact.max((0, 1))
    span = hi - lo
    if (span[:2].min() < .10 or span[2] > .20 or hi[2] < envelope[1, 2] - .25
            or _normals(contact)[:, 2].sum() < span[0] * span[1]):
        return None
    lo[2] -= .20
    hi[2] += .02
    skin = _surface(body, lo, hi)
    if skin is None:
        return None
    pair = _overlay(contact, skin)
    if pair is None:
        return None
    separation = pair[0][:, :, 2] - pair[1][:, :, 2]
    # Only lower raised, static contacts onto a nearby roof. Avoid lifting a
    # buried contact or disturbing an already seated panel.
    if separation.min() < .020 or separation.max() > .180:
        return None
    rotation, delta, shift = _fit(*pair)
    angle = float(np.degrees(np.arccos(np.clip((np.trace(rotation) - 1.) * .5, -1., 1.))))
    if angle > 8.:
        return None
    moved = contact @ rotation + delta
    lower = np.minimum(lo, moved.min((0, 1)))
    upper = np.maximum(hi, moved.max((0, 1)))
    final = _surface(body, lower, upper)
    if final is None or not np.array_equal(skin, final):
        return None
    result = _overlay(moved, skin)
    if result is None:
        return None
    worst = float(np.abs(result[0][:, :, 2] - result[1][:, :, 2]).max())
    if worst > .020 or worst >= separation.min():
        return None
    poses = {}
    for name, (box, frame) in frames.items():
        pose = frame @ rotation
        pose[3] += delta
        centre = box.mean(0) @ pose[:3] + pose[3]
        extent = (box[1] - box[0]) * .5 @ np.abs(pose[:3])
        if (centre - extent < envelope[0]).any() or (centre + extent > envelope[1]).any():
            return None
        poses[name] = pose
    report = dict(panels=sorted(poses), rotationDegrees=angle, verticalShiftMetres=float(shift),
                  beforeMetres=float(separation.max()), afterMetres=worst)
    return poses, report
