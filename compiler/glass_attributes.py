"""Sample glass-specific vertex data on the corresponding native pane.

The three byte-vector streams are a matched set. They encode region,
surface and side information and are not ordinary RGB/opacity colours.
Positions, normal frames and source texture coordinates remain imported.
"""
from collections import defaultdict
from typing import NamedTuple

import numpy as np

from panels import word
from position_buffer import decode_positions
from reference_fragment import PHYSICAL
from vehicle_glass import is_glass


# Logical header slot -> native vertex declaration channel.
CHANNELS = {1:24, 12:25, 13:26}
# Version 1 covered the single shatter slot only. Version 2 also covers
# the remaining pane skins and accessory glass, even without a glass table.
# Version 3 transfers sheet regions by connected geometry across all levels.
# Version 4 derives CWGV and its contour from each packed indexed sheet.
# Version 5 models the native seal allowance and an exposed upper edge.
# Version 6 calibrates overlapping seals on small framed glass.
STREAM_REVISION = 6
_FIXED = np.frombuffer(bytes.fromhex("3fffffff ffff0000 408000ff"),"u1").reshape(3,4)


class Pane(NamedTuple):
    axes: np.ndarray
    positions: np.ndarray
    normals: np.ndarray
    attributes: np.ndarray


def read_stream(v, p, decl, offset, length, count, slot, channel, codec, width, fmt):
    """Both the graphics buffer header and the system declaration must agree."""
    header = word(p,offset+slot*4,"I")
    start = (header >> 8)*2
    if (header & 255 != codec or v[decl+208+channel] != width or
            v[decl+260+channel] != fmt or word(v,decl+channel*4,"I") != start or
            not 0 <= offset <= len(p)-length or count<=0 or
            not 96 <= start <= length-width*count):
        raise ValueError(f"Invalid native pane vertex stream {slot}")
    return np.frombuffer(p,"u1",count*width,offset+start).reshape(count,width)


def read_attributes(v, p, decl, offset, length, count, *, fixed=False):
    data = np.stack([read_stream(v,p,decl,offset,length,count,slot,ch,0x26,4,28)
                     for slot,ch in CHANNELS.items()],axis=1)
    if fixed and ((data[:,0] != _FIXED[0]).any() or (data[:,2] != _FIXED[2]).any()
                  or (data[:,1,:3] != _FIXED[1,:3]).any() or (data[:,1,3] > 1).any()):
        raise ValueError("Invalid fixed glass surface attributes")
    return data


def normals(packed):
    """Unfold the same 10+10 bit octahedral encoding used by normal_word."""
    x,y = [(packed >> shift & 1023)/511.5-1. for shift in (0,10)]
    z = 1.-np.abs(x)-np.abs(y)
    result = np.column_stack((x-np.copysign(np.maximum(0.,-z),x),
                              y-np.copysign(np.maximum(0.,-z),y),z))
    return result/np.linalg.norm(result,axis=1)[:,None]


def samples(f, lod, records, links, bones):
    """Read the actual glass shader sections of this unmodified donor level."""
    wanted = {bones[name]:child for child,name in links.items()}
    if not wanted:
        return {}
    v,p = f.v,f.p
    result = defaultdict(list)
    level = f.ptr(f.draw+80+8*lod)
    for i in range(word(v,level+8)):
        model = f.ptr(f.ptr(level)+8*i)
        slots = f.ptr(model+32)
        for j in range(word(v,model+16)):
            if not is_glass(v,f.group,word(v,slots+2*j)):
                continue
            geom = f.ptr(f.ptr(model+8)+8*j)
            vb = f.ptr(geom+8)
            decl = f.ptr(vb+64)
            width = v[decl+208+20]
            if width not in (1,2):
                # Skinned trim is not a rigid shatter-map owner.
                continue
            offset = word(v,vb+24,"Q")-PHYSICAL
            length = 4*word(v,vb+8,"I")
            count = word(v,decl+312,"Q") >> 10
            args = v,p,decl,offset,length,count
            ids = read_stream(*args,8,20,0,width,62 if width==1 else 57)
            ids = ids.view("<u"+str(width)).reshape(-1)
            owners = set(np.unique(ids)) & wanted.keys()
            if not owners:
                continue
            if word(p,offset,"I") & 255 == 0x63:
                xyz = read_stream(*args,0,0,0x63,12,6).view("<f4")
            else:
                xyz = decode_positions(p,offset,length,count)
            packed = read_stream(*args,2,4,0x21,4,41).view("<u4").reshape(-1)
            ns = normals(packed)
            data = read_attributes(*args)
            for joint in owners:
                mask = ids==joint
                result[int(joint)].append((xyz[mask],ns[mask],data[mask]))
    matched = {}
    for joint, chunks in result.items():
        record = records[wanted[joint]]
        axes = np.frombuffer(record,"<f4",16).reshape(4,4)[:3,:2].astype(float)
        sizes = np.linalg.norm(axes,axis=0)
        if not np.isfinite(axes).all() or min(sizes)<=1.e-6:
            raise ValueError("Invalid native pane axes")
        matched[joint] = Pane(axes/sizes, *(np.concatenate(rows) for rows in zip(*chunks)))
    return matched


def _exterior(pane):
    # Sides 0/1 are the outer/inner sheets, 2/3 are the two edges of
    # roll-up glass. Edge normals can point slightly into either sheet.
    side = pane.attributes[:, 1, 3]
    if (side > 3).any() or not (side==0).any() or not (side==1).any():
        return None
    outside = pane.normals[side==0].mean(axis=0)
    inside = pane.normals[side==1].mean(axis=0)
    if outside @ inside < 0:
        direction = outside - inside
        return direction / np.linalg.norm(direction)
    return None


def _matching_axis(pane, direction):
    """Orient this pane's own plane only if it agrees with a trusted normal."""
    axis = np.cross(*pane.axes.T)
    if not np.isclose(axis @ axis, 1., atol=1.e-4):
        return None
    agreement = axis @ direction
    if abs(agreement) >= .98:
        return axis if agreement > 0 else -axis
    return None


def high_directions(panes):
    """Keep only well-supported High directions. Never transfer its vertex data."""
    result = {}
    for joint, pane in panes.items():
        direction = _exterior(pane)
        if direction is None or _matching_axis(pane, direction) is None:
            continue
        side = pane.attributes[:, 1, 3]
        if all((side == i).sum() >= 3 and (pane.normals[side == i] @ normal).mean() >= .75
               for i, normal in ((0, direction), (1, -direction))):
            result[joint] = direction
    return result


def exterior_directions(panes, *, high=None):
    """Determine the outward-facing side from each native two-skin pane."""
    result = {}
    for joint, pane in panes.items():
        direction = _exterior(pane)
        reference = high.get(joint) if high else None
        # Some reduced levels have cancelled or reversed normals. An extra
        # rim code (4) supplies no evidence. Both face codes must still exist
        # here and only the High direction may disambiguate their orientation.
        if reference is not None and (direction is None or direction @ reference <= -.98):
            side = pane.attributes[:, 1, 3]
            if not (side > 4).any() and min((side == 0).sum(), (side == 1).sum()) >= 3:
                axis = _matching_axis(pane, reference)
                if axis is not None:
                    direction = axis
        if direction is not None:
            result[joint] = direction
    return result


def _aligned(pane, positions, ns):
    """Compare local normals at the same inclination as the donor glass."""
    from vehicle_glass import fitted_plane
    axis = np.cross(*pane.axes.T)
    if not np.isclose(axis @ axis, 1., atol=1.e-4):
        return pane.axes, ns
    frame = np.column_stack((pane.axes, axis))
    try:
        _, target = fitted_plane(np.asarray(positions,float),frame)
    except ValueError:
        # A narrow trim strip or a partial batch may have no unique plane.
        return pane.axes, ns
    return target[:,:2], ns @ target @ frame.T


def coordinates(positions, axes):
    uv = np.asarray(positions)@axes
    lo = uv.min(axis=0)
    return (uv-lo)/np.maximum(uv.max(axis=0)-lo,1.e-6)


def fixed_streams(positions, ns):
    """Use the native accessory glass layout without a breakable pane ID.

    The first rigid body vertex can contain unrelated paint and damage
    masks. These paired values were measured on fixed mirror and lid glass.
    In vehicle space, opposed source normals on coincident skins identify
    the inside without changing winding or adding a second surface.
    """
    count = len(positions)
    sides = np.tile(_FIXED[1],(count,1))
    sides[:,3] = np.einsum("ij,ij->i",positions,ns)<0
    return {1:_FIXED[0].tobytes()*count,12:sides.tobytes(),13:_FIXED[2].tobytes()*count}


def _sheet_code(pane, src, face):
    """Recognize a flat inset code at a duplicated native rim seam."""
    mask = pane.attributes[:, 1, 3] == face
    data = pane.attributes[mask]
    z = data[:, 1, 2]
    if not len(z) or not (z == 0).any():
        return None
    code = z.max()
    if code not in (254, 255) or not np.all((z == 0) | (z == code)):
        return None
    uv = src[mask]
    inset = uv[z == code]
    if (np.any(inset.min(0) <= uv.min(0)) or np.any(inset.max(0) >= uv.max(0))
            or np.any((np.abs(uv[z == 0] - .5) < .25).all(axis=1))):
        return None
    # Require the exact same position and all eleven other bytes on both
    # sides of a broad seam. Gradients or unmatched decals give no evidence.
    xyz = pane.positions[mask]
    edge = {(tuple(p), bytes(row)) for p, row in zip(xyz[z == 0], data[z == 0])}
    centre = data[z == code]
    centre[:, 1, 2] = 0
    seam = {tuple(q) for p, row, q in zip(xyz[z == code], centre, inset)
            if (tuple(p), bytes(row)) in edge}
    if len(seam) < 4:
        return None
    points = np.array(list(seam))
    if np.ptp(points, axis=0).min() >= .5 and np.linalg.matrix_rank(points - points[0]) == 2:
        return code
    return None


def _sheet_regions(pane, src, positions, axes, target, indices, facing, result):
    """Keep 12.z constant across a continuous source sheet without a rim split."""
    from vehicle_glass import _components
    codes = [_sheet_code(pane, src, face) for face in (0, 1)]
    for face, direction in ((0, facing), (1, -facing)):
        valid = (result[:, 1, 3] == face) & (direction > .5)
        if not valid.any() or not (result[valid, 1, 2] == 0).any():
            continue
        code = codes[face]
        if code is None:
            continue
        # A separate strip can fill its own normalized UV box. Require
        # comparable dimensions in the actual pane plane as well.
        span = np.ptp(pane.positions @ pane.axes, axis=0)
        if np.any(np.ptp(np.asarray(positions)[valid] @ axes, axis=0) < .5 * span):
            continue
        # Work on complete indexed components. Filtering individual faces
        # first would cut a new seam where a curved sheet turns edge-on.
        # Both native skins must agree before including those weak normals.
        eligible = valid.copy()
        if codes[1-face] == code:
            eligible |= (np.abs(facing) <= .5) & (result[:, 1, 3] <= 1)
        groups = _components(positions, np.asarray(indices).ravel().tolist(), weld=False)
        parts = [part for part in groups
                 if eligible[part].all() and np.count_nonzero(valid[part])*2 > len(part)]
        broad = []
        for part in parts:
            # Signed areas about the window centre distinguish a genuine
            # covering surface from a ring, even when the ring is wide.
            uv = target[part].reshape(-1, 3, 2) - .5
            other = np.roll(uv, -1, axis=1)
            cross = uv[:, :, 0]*other[:, :, 1] - uv[:, :, 1]*other[:, :, 0]
            area = .5 * np.abs(cross.sum(axis=1))
            covers = (cross.min(axis=1) >= 0) | (cross.max(axis=1) <= 0)
            if area.sum() > .5 and np.any(covers & (area > 0)):
                broad.append(part)
        if len(broad) != 1:
            continue
        # A tiny UV island can duplicate an entire triangle of points.
        # Keep independent perimeter geometry separate, even at a shared seam.
        surface = {tuple(positions[i]) for i in broad[0]}
        for part in parts:
            if all(tuple(positions[i]) in surface for i in part):
                result[part, 1, 2] = code


def transferred(pane, positions, ns, *, exterior=None, indices=None):
    """Find the closest native location on the same side of this window.

    Never interpolate a part ID, or look up a similar vertex on a different
    pane. Bound temporary storage even for dense, double-sided glass.
    """
    src = coordinates(pane.positions,pane.axes)
    axes, ns = _aligned(pane,positions,np.asarray(ns,float))
    target = coordinates(positions,axes)
    if exterior is None:
        exterior = _exterior(pane)
    side = pane.attributes[:,1,3]
    result = np.empty((len(target),len(CHANNELS),4),dtype="u1")
    step = max(1,262144//len(src))
    for start in range(0,len(target),step):
        region = slice(start,start+step)
        diff = target[region,None,:]-src[None,:,:]
        distance = np.einsum("ijk,ijk->ij",diff,diff)
        # Reversed faces can have exactly the same texture coordinates.
        # Rank opposite normals behind every same-facing point on a unit square.
        alignment = np.einsum("ij,kj->ik",ns[region],pane.normals)
        # Coincident inner/edge samples at a seam may have different
        # attributes. Prefer the actual normal even at identical UVs.
        distance += (1.-alignment)*np.finfo(np.float32).eps
        if exterior is not None:
            # Resolve broad faces before the nearest-point lookup. Slightly
            # inclined edges can be nearer in map space and still have a
            # positive dot product with a perfectly flat sheet.
            facing = ns[region] @ exterior
            distance[np.ix_(facing > .5, side != 0)] = np.inf
            distance[np.ix_(facing < -.5, side != 1)] = np.inf
        same = (alignment >= 0) & np.isfinite(distance)
        distance[(alignment<0) & same.any(axis=1)[:,None]] = np.inf
        result[region] = pane.attributes[np.argmin(distance,axis=1)]
    if indices is not None and exterior is not None:
        _sheet_regions(pane, src, positions, axes, target, indices, ns @ exterior, result)
    return {slot:result[:,i,:].tobytes() for i,slot in enumerate(CHANNELS)}
