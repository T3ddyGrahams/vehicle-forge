"""Show an imported underside through an open lid without creating a new floor."""
import numpy as np


def _overlap(triangles, projected, start, end):
    """Signed underside coverage below the measured opening, including cut edges."""
    if np.any(end[:2] <= start[:2]):
        return False
    low, high = triangles.min(1), triangles.max(1)
    inside = (low[:, :2] >= start[:2]).all(1) & (high <= end).all(1)
    crossing = ((high[:, :2] > start[:2]).all(1) & (low < end).all(1)
                & ~inside & (projected != 0))
    area = -projected[inside].sum()
    # Clip only for the coverage test. No cut vertices enter the drawable.
    for triangle in triangles[crossing]:
        polygon = triangle
        for axis, side, edge in ((0,1,start[0]),(1,1,start[1]),
                                 (0,-1,end[0]),(1,-1,end[1]),(2,-1,end[2])):
            before = polygon[-1]
            clipped = []
            for point in polygon:
                a = side * (before[axis] - edge)
                b = side * (point[axis] - edge)
                if (a < 0) != (b < 0):
                    clipped.append(before + (point - before) * (a / (a - b)))
                if b >= 0:
                    clipped.append(point)
                before = point
            polygon = clipped
            if len(polygon) < 3:
                break
        if len(polygon) >= 3:
            u = np.asarray(polygon[1:]) - polygon[0]
            area -= .5 * np.cross(u[:-1], u[1:])[:, 2].sum()
    return area >= .5 * np.prod((end - start)[:2])


def _unpaired(triangles, normals):
    """Keep only faces without an opposing coplanar surface, even across UV seams."""
    lengths = np.linalg.norm(normals, axis=1)
    live = lengths > 0
    unit = np.zeros_like(normals, dtype=float)
    unit[live] = normals[live] / lengths[live, None]
    axes = np.abs(unit).argmax(1)
    flipped = unit[np.arange(len(unit)), axes] < 0
    unit[flipped] *= -1
    distance = np.einsum("ij,ij->i", unit, triangles[:, 0])
    planes = {}
    for i, key in enumerate(np.column_stack((unit, distance)).round(8)):
        if live[i]:
            planes.setdefault(tuple(key), ([], []))[int(flipped[i])].append(i)
    for left, right in planes.values():
        if not left or not right:
            continue
        # A quad's front and back may use different diagonals. Use strict
        # triangle overlap in the dominant plane. Shared edges do not count.
        uv = np.delete(triangles, axes[left[0]], axis=2)
        low, high = uv.min(1), uv.max(1)
        for i in left:
            meets = (high[right] > low[i]).all(1) & (low[right] < high[i]).all(1)
            for j in np.asarray(right)[meets]:
                pair = uv[[i,j]]
                edges = (pair[:, [1,2,0]] - pair).reshape(-1, 2)
                projection = pair @ (edges[:, ::-1] * [-1, 1]).T
                overlap = projection.max(1).min(0) - projection.min(1).max(0)
                if np.all(overlap > 1e-12):
                    live[i] = live[j] = False
    return live


def _exposed(points, faces, rig):
    from vehicle_glass import _components
    bounds = getattr(rig, "targets", {})
    if "chassis" not in bounds:
        return
    low, high = np.asarray(bounds["chassis"])
    span = high - low
    xyz = np.asarray(points)
    lo, hi = xyz.min(0), xyz.max(0)
    # A single broad, low, continuous shell, not a grille, badge, upper
    # body skin or a collection of unrelated trim sharing a material.
    if (np.any(span <= 0) or np.any((hi - lo)[:2] < .65 * span[:2])
            or hi[2] > low[2] + .55 * span[2]
            or len(_components(points, faces)) != 1):
        return
    triangles = np.asarray(faces).reshape(-1, 3)
    vertices = xyz[triangles]
    a, b, c = vertices.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    projected = .5 * normals[:, 2]
    down = -projected[projected < 0].sum()
    # Closed, already double-sided and ambiguous floors fail these tests.
    if down < .5 * np.prod(span[:2]) or projected[projected > 0].sum() > .05 * down:
        return
    for role in ("hood", "trunk"):
        panel = rig.details.get(role, {})
        anchor = panel.get("anchor")
        if (role not in rig.joints or panel.get("joint") != rig.joints[role]
                or anchor not in bounds or not panel.get("primitives")):
            continue
        # The opening qualifies the connected shell once. Clipping the
        # output to the lid box would cut teeth in the arches, discard
        # vertical walls and leave large triangles missing at lower LODs.
        if _overlap(vertices, projected, *np.asarray(bounds[anchor])):
            yield from triangles[_unpaired(vertices, normals)]
            return


def expose(item, rig, limit):
    """Reuse the fitted shell, original winding, material and all stream IDs.

    The native opaque draw is culled. Its back needs the opposite winding
    and normal. Keep both in the same section and rebuild tangents normally.
    """
    points, normals, streams, indices, joint, slot = item
    back = list(_exposed(points, indices, rig))
    if not back or len(indices) + 3 * len(back) > limit:
        return item
    extra = {}
    winding = [extra.setdefault(int(i), len(points) + len(extra))
               for a, b, c in back for i in (a, c, b)]
    expanded = {key: values + [values[i] for i in extra] for key, values in streams.items()}
    if "_origin" in streams:
        expanded["_undertrayBack"] = [False] * len(points) + [True] * len(extra)
    return (points + [points[i] for i in extra],
            normals + [tuple(-v for v in normals[i]) for i in extra],
            expanded, indices + winding, joint, slot)


def verified_backs(points, normals, indices, mask):
    """Count only reversed copies proven against the same source section."""
    from collections import Counter
    if len(mask) != len(points) or len(indices) % 3:
        raise ValueError("Invalid undertray trace")
    faces, backs = Counter(), Counter()
    for pos in range(0, len(indices), 3):
        a,b,c = indices[pos:pos+3]
        if mask[a] != mask[b] or mask[b] != mask[c]:
            raise ValueError("Mixed undertray face")
        if mask[a]:
            backs[tuple((tuple(points[i]), tuple(-v for v in normals[i])) for i in (a,c,b))] += 1
        else:
            faces[tuple((tuple(points[i]), tuple(normals[i])) for i in (a,b,c))] += 1
    if backs - faces:
        raise ValueError("Unmatched undertray backface")
    return sum(backs.values())
