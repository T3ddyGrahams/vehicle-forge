"""Intact vehicle envelope only. A box cannot establish exact contact or running clearance."""
import struct

import numpy as np

# Native coordinates are lateral, forward, up. Read the stored row-vector transforms.
FACES = ("left", "rear", "bottom", "right", "front", "top")


def read_envelope(fragment):
    """Check a single-set composite against its children, without changing the resource.

    Layout checked against OpenRage 5f5c0d5 headerless/{bound,fragment}.rs.
    """
    data = fragment.v

    def link(field, size):
        if not 0 <= field <= len(data)-8:
            raise ValueError("Truncated collision link")
        try:
            pos = fragment.ptr(field)
        except ValueError as exc:
            raise ValueError("Missing or invalid collision dependency") from exc
        if pos + size > len(data):
            raise ValueError("Truncated collision dependency")
        return pos

    def vector(pos):
        return struct.unpack_from("<3f", data, pos)

    def box(pos):
        return vector(pos+48), vector(pos+32)

    if len(data) < 56:
        raise ValueError("Truncated collision header")
    comp = link(link(16, 40)+32, 0xA8)
    count, capacity = struct.unpack_from("<HH", data, comp+0x98)
    sets, roots, groups, total = struct.unpack_from("<4H", data, 48)
    if (data[comp+16] != 6 or sets != 1 or roots != 1 or not groups
            or not count or count != capacity or count != total):
        raise ValueError("Inconsistent inherited collision composite or child count")
    children = link(40, count*80)
    shapes = link(comp+0x70, count*8)
    transforms = link(comp+0x78, count*64)
    local = np.empty((count, 2, 3))
    for i in range(count):
        record = children + i*80
        owner, slot = struct.unpack_from("<HH", data, record+72)
        shape = link(shapes+i*8, 64)
        if owner >= groups or slot != i or shape != link(record+48, 64):
            raise ValueError(f"Collision child {i} disagrees with its group or shape")
        local[i] = box(shape)
    frames = np.frombuffer(data, "<f4", count*16, transforms).reshape(count,4,4)[:,:,:3].astype(float)
    basis = frames[:,:3]
    if (not np.isfinite(local).all() or (local[:,0] > local[:,1]).any()
            or not np.isfinite(frames).all()
            or not np.allclose(basis @ basis.swapaxes(1,2), np.eye(3), atol=1e-5, rtol=0)):
        raise ValueError("Invalid collision child bounds or rigid transform")
    # Transform the centre and project half extents. Rotating two corners alone is insufficient.
    centres = np.einsum("ni,nij->nj", local.mean(axis=1), basis) + frames[:,3]
    radii = np.einsum("ni,nij->nj", (local[:,1]-local[:,0])/2, np.abs(basis))
    extent = np.array([(centres-radii).min(axis=0), (centres+radii).max(axis=0)])
    if not np.allclose(extent, box(comp), atol=1e-5, rtol=0) or (extent[0] >= extent[1]).any():
        raise ValueError("Inherited collision extent disagrees with its transformed children")
    draw = link(24, 76)
    visible = np.array([vector(draw+48), vector(draw+64)])
    if not np.isfinite(visible).all() or (visible[0] >= visible[1]).any():
        raise ValueError("Invalid drawable envelope for collision comparison")
    return count, extent, visible


def include_catalogue_tyres(level, mounts, positions):
    """Estimate the parked visual envelope with separately streamed tyres.

    A fragment may only contain the body and its brakes. Project a cylinder
    around each actual bind centre, using that wheel's full width and radius
    and the direction between paired mounts. This deliberately does not
    predict camber, deformation under load or suspension travel.
    """
    count, extent, visible = level
    combined = visible.copy()
    for corner, mount in mounts.items():
        name = "wheel_"+corner
        other = "wheel_"+("r" if corner[0] == "l" else "l")+corner[1:]
        if name not in positions or other not in positions:
            raise ValueError(f"Missing paired wheel centre for {name}")
        centre = np.asarray(positions[name], dtype=float)
        across = centre - positions[other]
        track = np.linalg.norm(across)
        if not np.isfinite(track) or track < 1.e-6:
            raise ValueError(f"Invalid axle for {name}")
        axis = np.abs(across/track)
        half = axis*(mount.wheel_width*.5) + np.sqrt(np.maximum(0., 1.-axis**2))*mount.wheel_radius
        combined[0] = np.minimum(combined[0], centre-half)
        combined[1] = np.maximum(combined[1], centre+half)
    return count, extent, combined


def offsets(collision, visible):
    """Positive metres mean the inherited box extends beyond the visual box."""
    delta = (collision-visible) * np.array([[-1], [1]])
    return dict(zip(FACES, delta.ravel().tolist()))


def compare_levels(levels):
    count, extent, _ = levels[0]
    if any(n != count or not np.allclose(extent, other, atol=1e-5, rtol=0)
           for n, other, _ in levels[1:]):
        raise ValueError("Inconsistent inherited collision envelopes across detail levels")
    return [offsets(extent, visible) for _, _, visible in levels]


def describe(row):
    face = max(row, key=lambda key: abs(row[key]))
    who = "collision" if row[face] > 0 else "visual"
    if abs(row[face]) < 0.0005:
        return "Envelope differences below 1 mm."
    return f"Largest difference at {face} · {who} box extends {abs(row[face])*100:.1f} cm farther."
