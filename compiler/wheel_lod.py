"""Topology-aware rigid mesh reduction, in hub space for wheels and object space for panels."""
import numpy as np


def components(original, a, b):
    remap = original.copy()
    while True:
        left, right = remap[a], remap[b]
        if np.array_equal(left, right):
            break
        np.minimum.at(remap, np.maximum(left, right), np.minimum(left, right))
        remap = remap[remap]
    while not np.array_equal(remap, remap[remap]):
        remap = remap[remap]

    return remap


def _envelope_faces(xyz, faces):
    """One real source triangle per support plane of the visible shell."""
    a, b, c = faces.T
    valid = faces[(a != b) & (b != c) & (c != a)]
    # Only referenced points belong to this primitive. A shared buffer can
    # include guides and other joints outside its actual rendered extent.
    coords = xyz[valid.ravel()].T.copy()
    at = np.concatenate((coords.argmin(axis=1), coords.argmax(axis=1)))
    limits = coords[np.tile(np.arange(3), 2), at]
    return limits, valid[at // 3]


def simplify(points, normals, uv, indices, pivot, grid, *, keep_small=True, locked=None):
    # Work per source primitive. Only an edge in the original topology can
    # join two vertices, so a nearby spoke, split UV or brake is not a target.
    faces = np.asarray(indices, dtype=np.intp).reshape(-1, 3)
    if not len(faces):
        return indices
    xyz = np.asarray(points, dtype=float)
    wheel = pivot is not None
    if wheel:
        xyz = xyz - pivot
    ns = np.asarray(normals, dtype=float)
    cells = np.rint(xyz / grid)
    a, b = faces.ravel(), faces[:, [1, 2, 0]].ravel()
    shared = (cells[a] == cells[b]).all(axis=1)
    if locked is not None:
        shared &= ~(locked[a] | locked[b])
    if wheel:
        # Keep the separate faces of spokes and rims in hub space.
        axis = np.argmax(abs(ns), axis=1)
        side = np.sign(ns[np.arange(len(ns)), axis]) * (axis + 1)
        shared &= side[a] == side[b]
    a, b = a[shared], b[shared]
    original = np.arange(len(points))
    remap = components(original, a, b)

    if not wheel:
        # For a body surface, use the actual corner nearest each cluster's
        # centre. Averaging attributes here would smear texture boundaries.
        total = np.zeros_like(xyz)
        np.add.at(total, remap, xyz)
        center = total[remap] / np.bincount(remap)[remap, None]
        distance = ((xyz-center)**2).sum(axis=1)
        nearest = np.full(len(points), np.inf)
        np.minimum.at(nearest, remap, distance)
        candidates = distance == nearest[remap]
        chosen = np.full(len(points), len(points), dtype=np.intp)
        np.minimum.at(chosen, remap[candidates], original[candidates])
        remap = chosen[remap]

    def face_vectors(tris):
        x, y, z = xyz[tris].transpose(1, 0, 2)
        return np.cross(y-x, z-x)

    def signed_uv(tris):
        x, y, z = tex[tris].transpose(1, 0, 2)
        u, v = (y-x).T
        s, t = (z-x).T
        return u*t - s*v

    if uv is not None:
        tex = np.asarray(uv, dtype=float)
    reduced = len(a) > 0
    supports = None
    # Split the clusters responsible for inverted triangles. This preserves
    # winding under culling and retains the original tangent handedness.
    while True:
        mapped = remap[faces]
        a, b, c = mapped.T
        keep = (a != b) & (b != c) & (a != c)
        if not keep.any():
            return indices if keep_small else []
        moved = keep & (mapped != faces).any(axis=1)
        before, after = faces[moved], mapped[moved]
        new = face_vectors(after)
        bad = (new * face_vectors(before)).sum(axis=1) <= 0
        bad |= (new * ns[after].sum(axis=1)).sum(axis=1) < 0
        if uv is not None:
            previous = signed_uv(before)
            # A zero area loses the tangent basis just as a flip changes it.
            bad |= (previous != 0) & (previous * signed_uv(after) <= 0)
        if not bad.any():
            # A surviving body face can mask a fully collapsed island of trim
            # in the same primitive. Restore only islands with no faces left.
            if not keep.all():
                labels = components(original, faces.ravel(), faces[:, [1, 2, 0]].ravel())
                islands = labels[faces[:, 0]]
                valid = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
                lost = valid & ~np.isin(islands, islands[keep])
                mapped[lost] = faces[lost]
                keep |= lost
            result = mapped[keep]
            if not wheel and reduced:
                # The same collision cage serves all body detail levels.
                # If an extremum disappeared, restore one incident face
                # with its own attributes and recheck all affected faces.
                if supports is None:
                    supports = _envelope_faces(xyz, faces)
                limits, source = supports
                coords = xyz[result.ravel()].T
                lost = np.concatenate((coords.min(axis=1), coords.max(axis=1))) != limits
                if lost.any():
                    if not np.isfinite(limits).all():
                        raise ValueError("Invalid shell support")
                    split = source[lost]
                    remap[split] = original[split]
                    continue
            return result.ravel().tolist()
        # A dense body cluster may contain thousands of source vertices.
        # Restore just the offending corners, consistently in every face
        # using them. Each iteration fixes at least one moved vertex.
        split = np.isin(remap, after[bad]) if wheel else before[bad]
        remap[split] = original[split]
