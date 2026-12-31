"""Private CWGV fracture fields generated from the final indexed glass surface.

Each row starts with one inclusive byte interval, followed by either 0xff
or a second interval. A single 0xff denotes an empty row. Outside cells
are absent, the full-strength plateau between two intervals is implicit.
"""
import struct

import numpy as np

from glass_attributes import STREAM_REVISION
from vehicle_glass import HEADER, fitted_plane

# Stock projections measure >= 40 cells/m in both directions. Quantise up,
# never truncate a fractional edge. The native row sentinel reserves x=255.
CELLS_PER_METRE = 40
EDGE_CELLS = 5
SUBPIXELS = 4


def unpack(record):
    """Expand an aligned row table. Keep exterior (-1) separate from strength 0."""
    width, height, size = struct.unpack_from("<3H", record, 72)
    data = record[HEADER:HEADER+size]
    if (not 0 < width <= 255 or not 0 < height <= 255 or
            len(data) != size or size < 3*height):
        raise ValueError("Invalid glass fracture field dimensions")
    starts = list(struct.unpack_from(f"<{height}H", data)) + [size-2*height]
    if starts[0] or any(a >= b for a, b in zip(starts, starts[1:])):
        raise ValueError("Invalid glass fracture row offsets")
    result = np.full((height, width), -1, np.int16)
    for y, start in enumerate(starts[:-1]):
        row = data[2*height+start:2*height+starts[y+1]]
        prev = -1
        for part in range(2):
            if row == b"\xff":
                row = b""
                break
            if len(row) < 3:
                raise ValueError("Truncated glass fracture row")
            a, b = row[:2]
            length = b - a + 1
            if not prev < a <= b < width or len(row) < 2+length:
                raise ValueError("Invalid glass fracture interval")
            if part:
                result[y, prev+1:a] = 255
            result[y, a:b+1] = np.frombuffer(row, "u1", length, 2)
            prev = b
            row = row[2+length:]
        if row:
            raise ValueError("Trailing glass fracture row data")
    return result


def pack(field):
    """Store up to two edge runs. A concavity within a row has zero strength."""
    height, width = field.shape
    if not (0 < height <= 255 and 0 < width <= 255) or field.min() < -1 or field.max() > 255:
        raise ValueError("Unrepresentable glass fracture field")
    rows = bytearray()
    starts = []
    for row in field:
        starts.append(len(rows))
        included = np.flatnonzero(row >= 0)
        if not len(included):
            rows.append(255)
            continue
        low, high = map(int, included[[0,-1]])
        # No implicit plateau may straddle an opening or a second island.
        full = row == 255
        full[low] = full[high] = False
        edges = np.flatnonzero(np.diff(np.r_[False, full, False])).reshape(-1, 2)
        ends = [(low, high)]
        if len(edges):
            first, last = edges[(edges[:,1]-edges[:,0]).argmax()]
            if last-first > 1:
                ends = [(low, first-1), (last, high)]
        for a, b in ends:
            rows.extend((a, b))
            rows.extend(np.maximum(row[a:b+1], 0).astype("u1").tobytes())
        if len(ends) == 1:
            rows.append(255)
    if len(rows)+height*2 > 65535:
        raise ValueError("Glass fracture map exceeds the native byte count")
    return struct.pack(f"<{height}H", *starts) + rows


def _coverage(uv, faces, width, height):
    """Union projected triangles at subcell centres, regardless of winding.

    Half-open scanlines join split UV seams, thin trim and coincident skins
    without introducing internal fracture boundaries or filling a convex hull.
    """
    s = SUBPIXELS
    w, h = width*s, height*s
    field = np.zeros((h, w+1), np.int32)
    # Bound temporary edge storage independently of input triangulation.
    for begin in range(0, len(faces), 256):
        tri = uv[faces[begin:begin+256]]*s
        a, b = tri, np.roll(tri, -1, axis=1)
        bottom = np.ceil(tri[:,:,1].min(axis=1)-.5).astype(int).clip(0, h)
        top = np.ceil(tri[:,:,1].max(axis=1)-.5).astype(int).clip(0, h)
        count = top-bottom
        if not count.sum():
            continue
        ids = np.repeat(np.arange(len(tri)), count)
        y = np.arange(len(ids)) + np.repeat(bottom-(np.cumsum(count)-count), count)
        x0, y0 = a[ids].transpose(2,0,1)
        x1, y1 = b[ids].transpose(2,0,1)
        v = y[:,None]+.5
        crosses = (y0 <= v) != (y1 <= v)
        t = np.divide(v-y0, y1-y0, out=np.zeros_like(y0), where=crosses)
        x = np.ceil(x0+t*(x1-x0)-.5).astype(int).clip(0,w)
        np.add.at(field, (y, np.where(crosses,x,w).min(axis=1)), 1)
        np.add.at(field, (y, np.where(crosses,x,0).max(axis=1)), -1)
    return field[:,:w].cumsum(axis=1, dtype=np.int32)>0


def _exposed(mask):
    """Distance from the lower retainer for a roll-up sheet without an upper frame."""
    s = SUBPIXELS
    h, w = mask.shape
    # Positive map y points down. Only the bottom seal holds shards. Extend
    # the distance field upwards past the free edge and across narrow seams.
    bottom = h - np.argmax(mask[::-1],axis=0)
    valid = np.flatnonzero(mask.any(axis=0))
    line = np.interp(np.arange(w), valid, bottom[valid])
    x = s*(np.arange(w//s)+.5)
    y = s*(np.arange(h//s)+.5)
    radius = EDGE_CELLS*s
    # Compute nearest boundary over a bounded horizontal range, including
    # slopes. A column's lower edge is usually between two horizontal samples.
    squared = np.full((len(y),len(x)),float(radius*radius))
    for k in range(-radius,radius):
        sub = x.astype(int)+k
        dz = np.maximum(0.,line[sub.clip(0,w-1)][None,:]-y[:,None])
        d = dz*dz + (k+.5)**2
        np.minimum(squared,d,out=squared)
    return np.sqrt(squared)

def _compact(mask, covered):
    """Fit a full centre and a tapered rim where opposite seals overlap.

    A sample of 918 original side panes has a full centre even on 3x3 maps.
    Very narrow openings never reach that centre with the usual edge distance.
    Integrate the actual silhouette at the scale of the native five-cell ramp.
    """
    def weights(count):
        centres = SUBPIXELS * (np.arange(count)[:, None] + .5)
        offsets = np.arange(count * SUBPIXELS) + .5 - centres
        sigma = SUBPIXELS * EDGE_CELLS / 2
        # Integral weights keep both products exact in doubles across BLAS
        # implementations, including at the native limit of 255 cells.
        return np.rint(32768 * np.exp(-.5 * (offsets / sigma)**2))

    height, width = covered.shape
    signal = (weights(height) @ mask @ weights(width).T)[covered]
    signal -= signal.min()
    peak = signal.max()
    if not peak:
        return np.full(signal.shape, 255, dtype=np.int16)
    return np.rint(255 * signal / peak).astype(np.int16)


def _strength(mask, *, frameless=False, legacy=False, compact=True):
    """Model the break contour, preserving holes in the projected pane."""
    s = SUBPIXELS
    h, w = mask.shape
    covered = mask.reshape(h//s,s,w//s,s).any(axis=(1,3))
    if not covered.any():
        raise ValueError("Empty projected glass contour")
    distance = _exposed(mask) if frameless else _enclosed(mask, covered.shape)
    if legacy:
        # Revision 4 remains reproducible when opening an existing installation.
        field = np.rint(255*distance/max(1.,float(distance.max()))).astype(np.int16)
    else:
        # A stock fracture ramp starts OUTSIDE the visible mesh, in the seal.
        # Fitted to the rigid glass sections of 751 native maps and checked
        # on 235 held-out maps. Express the allowance in subcells, without
        # inflating the opening or using a donor's baked outline.
        allowance = 2*s if frameless else 7*s/4
        field = np.rint(255*np.minimum(1., (distance + allowance)/(s*EDGE_CELLS))).astype(np.int16)
        if compact and not frameless and field[covered].max() < 255:
            field[covered] = _compact(mask, covered)
    field[~covered] = -1
    return field


def _enclosed(mask, shape):
    s = SUBPIXELS
    h, w = mask.shape
    # Horizontal distance to the nearest missing subcell from each cell centre.
    # End caps model exterior beyond the fitted pane, even for rectangular glass.
    x = np.arange(w, dtype=np.int32)
    left = np.maximum.accumulate(np.where(mask, -1, x), axis=1)[:, s//2-1::s]
    right = np.minimum.accumulate(np.where(mask, w, x)[:,::-1], axis=1)[:,::-1][:, s//2::s]
    centre = x[s//2::s]
    dx = np.minimum(centre-left-1, right-centre)
    # Only the strip within one full-strength ramp can affect this pixel.
    width = s*EDGE_CELLS
    dx2 = np.pad(dx*dx, ((width,width),(0,0)))
    squared = np.full(shape, width*width, np.int32)
    for k in range(width):
        y = width+s//2
        nearest = np.minimum(dx2[y+k:y+k+h:s], dx2[y-1-k:y-1-k+h:s])
        np.minimum(squared, nearest+k*k, out=squared)
    return np.sqrt(squared)


def _grid(points, template):
    """The native template supplies the handedness only, never pane extents."""
    centre, frame = fitted_plane(points, template, horizontal=True)
    local = (points-centre) @ frame
    low, high = local.min(axis=0), local.max(axis=0)
    span = (high-low)[:2]
    if min(span) <= 1.e-6:
        raise ValueError("Pane has no measurable surface")
    # Keep unusually long panes addressable at uniform reduced resolution.
    density = min(CELLS_PER_METRE, 255./span.max())
    cells = np.ceil(span*density).astype(int).clip(3,255)
    scale = np.r_[cells/span, 1.]
    matrix = template.copy()
    matrix[:3,:3] = frame*scale
    matrix[3,:3] = -centre @ (frame*scale) - np.r_[low[:2], (low[2]+high[2])*.5]*scale
    return matrix, tuple(map(int, cells))


def _field(points, faces, matrix, width, height, *, frameless=False, legacy=False, compact=True):
    coords = points @ matrix[:3,:2] + matrix[3,:2]
    if not np.isfinite(coords).all() or np.max(np.abs(coords)) > 256:
        raise ValueError("Invalid projected glass surface")
    mask = _coverage(coords, faces, width, height)
    if frameless and not legacy and abs(matrix[2,1]) > 1.e-5:
        if matrix[2,1] > 0:
            return _strength(mask[::-1], frameless=True)[::-1]
        return _strength(mask, frameless=True)
    return _strength(mask, legacy=legacy, compact=compact)


def rebuild(record, points, faces, *, framed=None):
    """Retain the native ownership, flags and response parameters, replace the surface."""
    template = np.frombuffer(record, "<f4", 16).reshape(4,4)
    if not np.isfinite(template[:,:3]).all() or not np.isfinite(points).all():
        raise ValueError("Non-finite glass surface")
    matrix, (width, height) = _grid(points, template)
    result = bytearray(record[:HEADER])
    # Preserve unrelated fields. Only recognised 0/1 edge modes on a
    # verified source opening may replace the native structural default.
    mode, = struct.unpack_from("<H", record, 96)
    if framed is not None and mode in (0, 1):
        mode = int(not framed)
        struct.pack_into("<H", result, 96, mode)
    data = pack(_field(points, faces, matrix, width, height, frameless=mode == 1))
    result[:64] = matrix.tobytes()
    struct.pack_into("<3H", result, 72, width, height, len(data))
    result.extend(data)
    result.extend(bytes(-len(result)%16))
    return bytes(result)


def verify(record, points, faces, *, revision=STREAM_REVISION):
    """Replay the contour from the packed mesh, including cut-outs and sloping edges."""
    width, height, size = struct.unpack_from("<3H", record, 72)
    matrix = np.frombuffer(record, "<f4", 16).reshape(4,4)
    if not np.isfinite(points).all():
        raise ValueError("Invalid packed glass surface")
    expected, grid = _grid(points, matrix)
    if (grid != (width, height) or
            not np.allclose(expected[:,:3], matrix[:,:3], rtol=0., atol=.0002)):
        raise ValueError("Glass projection does not follow the packed surface")
    unpack(record)
    mode, = struct.unpack_from("<H", record, 96)
    data = pack(_field(points, faces, matrix, width, height, frameless=mode == 1,
                       legacy=revision == 4, compact=revision >= 6))
    if data != record[HEADER:HEADER+size]:
        raise ValueError("Glass fracture field disagrees with the indexed surface")


def from_section(fragment, record, section, *, framed=None):
    """Read the exact vertex and triangle streams submitted to the GPU."""
    from meshlet_buffer import decode_triangles
    from position_buffer import decode_positions
    from reference_fragment import PHYSICAL, VIRTUAL
    f = fragment
    geom = section[0]-VIRTUAL
    vb = f.ptr(geom+8)
    ib = f.ptr(f.ptr(geom+64))
    count = struct.unpack_from("<Q", f.v, f.ptr(vb+64)+312)[0] >> 10

    def stream(offset):
        length = 4*struct.unpack_from("<I", f.v, offset+8)[0]
        address = struct.unpack_from("<Q", f.v, offset+24)[0]-PHYSICAL
        if not 0 <= address <= len(f.p)-length:
            raise ValueError("Invalid packed glass allocation")
        return address, length

    start, size = stream(ib)
    faces = decode_triangles(f.p[start:start+size], count)
    points = decode_positions(f.p, *stream(vb), count)
    return rebuild(record, points, faces, framed=framed)
