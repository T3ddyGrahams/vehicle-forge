"""Lightweight, original articulated seating mannequin for the Studio viewport.

Use the same oriented source positions as fit_scene and occupant_pose. This
is a visual envelope for the given joints, not a native character model.
"""
from functools import lru_cache

import numpy as np

from mannequin_geometry import part


DEFAULT_HEIGHT = 1.75
# Metres relative to the head centre at DEFAULT_HEIGHT, before the seat yaw.
EYE_OFFSET = (0., .012, -.091)
CROWN_OFFSET = (0., .115, 0.)


def _unit(a):
    length = float(np.sqrt(a @ a))
    if length > 1.e-7:
        return a/length
    return None


def _basis(along, across, basis):
    """Right-handed local axes. Never reflect a panel with negative scale."""
    y = _unit(along)
    if y is None:
        return basis
    x = _unit(across - (across @ y)*y)
    if x is None:
        # Pick an axis in the seat frame, so even a fully outstretched elbow
        # follows a rotated seat rather than an arbitrary scene direction.
        across = basis[:, np.argmin(abs(y @ basis))]
        x = _unit(across - (across @ y)*y)
    z = np.array((x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0]))
    return np.stack((x, y, z), axis=1)


def _waist(points, base, neck):
    """Bend between two rigid panels following any supplied spine points."""
    spine = neck-base
    length = spine @ spine
    t = .19/(.19+.325)
    low, high = (0., base), (1., neck)
    for i in range(4):
        p = points.get("SKEL_Spine" + str(i))
        if p is None:
            continue
        u = (p-base) @ spine / length
        if low[0] < u < t:
            low = (u, p)
        elif t <= u < high[0]:
            high = (u, p)
    return low[1] + (high[1]-low[1])*((t-low[0])/(high[0]-low[0]))


def _foot(ankle, toe, basis, size):
    right, up, back = basis.T
    if toe is None or _unit(toe-ankle) is None:
        return np.stack((right, -back, up), axis=1), size
    # Toe0 is the ball of the foot, offset forwards *and* below the
    # ankle. A horizontal shoe should not tilt again for that height.
    target = toe-ankle
    reference = np.hypot(.154, .041)
    x, y, z = _basis(target, right, basis).T
    a, b = .154/reference, .041/reference
    frame = np.stack((x, a*y+b*z, a*z-b*y), axis=1)
    return frame, np.linalg.norm(target)/reference


def _hand(points, prefix, closed, scale, basis):
    wrist = points[prefix+"Hand"]
    contact = points.get(prefix+"Grip") if closed else None
    along = wrist - points[prefix+"Forearm"]
    hint = basis[:, 1 if closed else 0]
    length = scale
    if contact is not None and _unit(contact-wrist) is not None:
        along = contact-wrist
        length = np.linalg.norm(along)/.076
    else:
        # Native guide samples can supply the knuckles. Keep the metacarpal
        # axis and use the cross-palm orientation when it is unambiguous.
        finger = [points.get(prefix+"Finger"+str(i)+"1") for i in range(1, 5)]
        knuckles = [p for p in finger if p is not None]
        if knuckles:
            aim = np.mean(knuckles, axis=0)-wrist
            if _unit(aim) is not None:
                along = aim
        if len(knuckles) >= 2:
            width = knuckles[0] - knuckles[-1]
            if _unit(width) is not None:
                hint = width if width @ hint >= 0 else -width
    return _basis(along, hint, basis), length


def _rig(points, height, width, yaw, grip):
    angle = np.deg2rad(yaw)
    c, s = np.cos(angle), np.sin(angle)
    basis = np.array(((c, 0., s), (0., 1., 0.), (-s, 0., c)))
    right, up, _ = basis.T
    scale = height / DEFAULT_HEIGHT
    radius = scale*width
    depth = scale*np.sqrt(width)
    sizes = (radius, scale, depth)
    bones = []

    def segment(name, side, start, end, length, lateral, girth=radius):
        if start is None or end is None:
            return
        along = end-start
        distance = np.linalg.norm(along)
        if distance < 1.e-6:
            return
        frame = _basis(along, lateral, basis)
        bones.append(((name, side), start, frame, (girth, distance/length, depth)))

    def across(joint):
        left = points.get("SKEL_L_" + joint)
        other = points.get("SKEL_R_" + joint)
        if left is not None and other is not None:
            hint = _unit(other-left)
            if hint is not None:
                return hint
        return right

    shoulders, hips = across("UpperArm"), across("Thigh")
    root = points.get("SKEL_Pelvis")
    head = points.get("SKEL_Head")
    neck = points.get("SKEL_Neck_1")
    if head is not None:
        bones.append((("head", 0), head, basis, (depth, scale, scale)))
        if neck is None:
            neck = head - up*(scale*.14)
        segment("neck", 0, neck, head, .14, shoulders, depth)
    if root is not None:
        bones.append((("hips", 0), root, _basis(up, hips, basis), sizes))
        if neck is not None and np.linalg.norm(neck-root) > 1.e-6:
            waist = _waist(points, root, neck)
            segment("abdomen", 0, root, waist, .19, hips+shoulders)
            segment("chest", 0, waist, neck, .325, shoulders)
    for side, prefix, closed in zip((-1, 1), ("SKEL_L_", "SKEL_R_"), grip):
        shoulder = points.get(prefix+"UpperArm")
        elbow = points.get(prefix+"Forearm")
        wrist = points.get(prefix+"Hand")
        thigh = points.get(prefix+"Thigh")
        knee = points.get(prefix+"Calf")
        ankle = points.get(prefix+"Foot")
        segment("arm", side, shoulder, elbow, .29, shoulders, depth)
        segment("forearm", side, elbow, wrist, .26, shoulders, depth)
        if elbow is not None and wrist is not None:
            frame, length = _hand(points, prefix, closed, scale, basis)
            bones.append((("grip" if closed else "palm", side), wrist, frame, (depth, length, depth)))
        segment("thigh", side, thigh, knee, .41, hips)
        segment("shin", side, knee, ankle, .415, hips, depth)
        if ankle is not None:
            frame, size = _foot(ankle, points.get(prefix+"Toe0"), basis, scale)
            bones.append((("shoe", side), ankle, frame, (depth, size, size)))
    return bones


@lru_cache(maxsize=8)
def _layout(parts):
    """Reuse the index and colour streams when only the pose changes."""
    n = 0
    slices, colors, indices = [], [], []
    for key in parts:
        pos, normal, rgb, tri = part(*key)
        slices.append((slice(n, n+len(pos)), pos, normal))
        colors.append(rgb)
        indices.append(tri+n)
        n += len(pos)
    return slices, np.vstack(colors), np.vstack(indices)


def mesh(joints, *, height=DEFAULT_HEIGHT, width=1., units=1., grip=False, yaw=0.):
    """Return C-contiguous (xyz, normals, rgb, triangles) for one pose.

    The first three arrays are N×3 float32, RGB in [0, 1]. Triangles are M×3
    uint32 CCW. Positions are in oriented source units (+X right, +Y up, -Z
    forward). Apply (xyz-mid)@basis just as for seat guides, and rotate the
    normals by that basis and renormalize them. Units per metre can be scalar
    or a positive XYZ vector. The usual inverse scale is applied to normals.

    The torso follows SKEL_Pelvis, optional SKEL_Spine0..3, SKEL_Neck_1 and
    SKEL_Head (head centre). Supply both SKEL_{L,R}_{UpperArm,Forearm,Hand,
    Thigh,Calf,Foot,Toe0} chains as available. Pass grip=True or a (left,right)
    pair for closed hands. SKEL_Hand is the wrist, optional SKEL_{L,R}_Grip
    the exact wheel contact. Seat yaw in degrees orients the upright head
    and local fallbacks. Input positions must already include the seat yaw.

    Height in metres and the dimensionless width control panel proportions.
    They never move joint anchors. Missing chains are omitted. No source
    model, guide, or cached mesh is mutated by the caller's returned arrays.
    """
    units = np.broadcast_to(np.asarray(units, dtype=float), (3,))
    if (not np.isfinite(units).all() or np.any(units <= 0.) or height <= 0. or width <= 0.
            or not np.isfinite((height, width, yaw)).all()):
        raise ValueError("Expected finite seat yaw and positive mannequin height, width and scene units.")
    grip = np.broadcast_to(np.asarray(grip, dtype=bool), (2,))
    points = {}
    for key, point in joints.items():
        if point is None or not key.startswith("SKEL_"):
            continue
        point = np.asarray(point, dtype=float)
        if point.shape == (3,) and np.isfinite(point).all():
            points[key] = point/units
    bones = _rig(points, height, width, yaw, grip)
    if not bones:
        return tuple(np.empty((0, 3), dtype=t) for t in (np.float32,)*3 + (np.uint32,))
    sections, colors, indices = _layout(tuple(b[0] for b in bones))
    xyz = np.empty_like(colors)
    normals = np.empty_like(colors)
    for (out, pos, normal), (_, origin, frame, size) in zip(sections, bones):
        xyz[out] = pos @ (units[:, None]*frame*size).T + origin*units
        normals[out] = normal @ (frame/units[:, None]/size).T
    normals /= np.sqrt(np.einsum("ij,ij->i", normals, normals))[:, None]
    return xyz, normals, colors.copy(), indices.copy()
