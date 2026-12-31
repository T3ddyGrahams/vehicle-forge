"""Orient a private convex glass contact in the plane of the imported sheet."""
from typing import NamedTuple

import numpy as np

from vehicle_glass import fit_record


def axes(record):
    frame = np.frombuffer(record, "<f4", 16).reshape(4, 4)[:3, :3].astype(float)
    lengths = np.linalg.norm(frame, axis=0)
    if not np.isfinite(frame).all() or lengths.min() < 1.e-6:
        raise ValueError("Invalid contact plane")
    return frame / lengths


def limits(points):
    return np.array([points.min(axis=0), points.max(axis=0)])


def tangent_axes(basis, factors):
    """Normals transform by the inverse transpose. Keep the UV handedness."""
    u, _, n = basis.T
    x, z = u*factors, n/factors
    x /= np.linalg.norm(x)
    z /= np.linalg.norm(z)
    y = np.sign(np.linalg.det(basis))*np.cross(z, x)
    return np.column_stack((x, y, z))


def _footprint(points):
    """Convex projected outline and its area centroid, independent of tessellation."""
    xy = sorted(set(map(tuple, points[:, :2])))

    def chain(vertices):
        out = []
        for p in vertices:
            while len(out) > 1:
                a, b = out[-2:]
                if (b[0]-a[0])*(p[1]-a[1]) > (b[1]-a[1])*(p[0]-a[0]):
                    break
                out.pop()
            out.append(p)
        return out[:-1]

    loop = np.array(chain(xy) + chain(reversed(xy)))
    if len(loop) < 3:
        return None
    other = np.roll(loop, -1, axis=0)
    weights = loop[:, 0]*other[:, 1] - loop[:, 1]*other[:, 0]
    if weights.sum() <= 1.e-8:
        return None
    return loop, weights @ (loop+other) / (3*weights.sum())


def _sample_sheet(sheet, outline):
    """Use equal-area samples only when one smooth sheet explains the actual points."""
    low, high = limits(sheet[:, :2])
    if len(sheet) < 12 or min(high - low) < .05:
        return None

    def terms(uv):
        u, v = uv.T
        return np.column_stack((np.ones(len(u)), u, v, u*u, u*v, v*v))

    xy = (sheet[:, :2]-low) * (2./(high-low)) - 1.
    design = terms(xy)
    try:
        fit, _, rank, singular = np.linalg.lstsq(design, sheet[:, 2], rcond=None)
    except np.linalg.LinAlgError:
        return None
    residual = design @ fit - sheet[:, 2]
    if (rank != 6 or singular[-1] < .05*singular[0] or np.max(np.abs(residual)) > .010
            or np.mean(residual**2) > .003**2):
        return None
    resolution = 72
    uv = (np.indices((resolution, resolution)).reshape(2, -1).T + .5)/resolution
    samples = low + uv*(high-low)
    inside = np.ones(len(uv), bool)
    for a, b in zip(outline, np.roll(outline, -1, axis=0)):
        x, y = b-a
        inside &= x*(samples[:, 1]-a[1]) >= y*(samples[:, 0]-a[0])
    if inside.sum() < len(uv)//4:
        return None
    return samples[inside], terms(2*uv[inside]-1.) @ fit


def _intersection(triangles, samples):
    """Intersect every projected sample with the actual outer contact triangles."""
    low = np.full(len(samples), np.inf)
    high = np.full(len(samples), -np.inf)
    for a, b, c in triangles:
        edge, side = b-a, c-a
        det = edge[0]*side[1] - edge[1]*side[0]
        if abs(det) < 1.e-10:
            continue
        x, y = (samples - a[:2]).T
        u = (x*side[1]-y*side[0])/det
        v = (y*edge[0]-x*edge[1])/det
        hit = (u >= 0.) & (v >= 0.) & (u+v <= 1.)
        depth = a[2] + u[hit]*edge[2] + v[hit]*side[2]
        low[hit] = np.minimum(low[hit], depth)
        high[hit] = np.maximum(high[hit], depth)
    return low, high


class _Contact(NamedTuple):
    coverage: float
    near: float
    mean: float
    p95: float
    peak: float
    bias: float


def _seat(points, contact, faces, goal, local, pose, frame, envelope, before):
    """Translate both native hulls together. Never change their relative shape."""
    faces = np.asarray(faces)
    if (np.linalg.det(pose) <= 0. or faces.ndim != 2 or faces.shape[1] != 3
            or not len(faces) or faces.dtype.kind not in "iu"
            or faces.min() < 0 or faces.max() >= len(contact)):
        return None
    target = _footprint(points)
    footprint = _footprint(contact)
    if target is None or footprint is None:
        return None
    sheet = _sample_sheet(points, target[0])
    if sheet is None:
        return None
    samples, heights = sheet
    triangles = contact[faces]

    def evaluate(shift):
        low, high = _intersection(triangles, samples-shift[:2])
        covered = np.isfinite(low)
        if covered.mean() < .6 or np.mean(high[covered]-low[covered] > .0005) < .75:
            return None
        left = heights[covered]-shift[2]-low[covered]
        right = high[covered]+shift[2]-heights[covered]
        gap = np.maximum(0., -np.minimum(left, right))
        # Uncovered samples count against the share within 20 mm. Guard the
        # whole gap distribution so moving off the edge cannot win by itself.
        return _Contact(covered.mean(), (gap <= .020).sum()/len(covered), gap.mean(),
                        np.percentile(gap, 95), gap.max(), np.median((left-right)*.5))

    initial = evaluate(np.zeros(3))
    if initial is None or (initial.coverage >= .8 and initial.mean < .006):
        return None
    # A thin, well-seated but tapered pane needs only an in-plane correction.
    # Limit the centre shift to 5% of each span and one contact tolerance in depth.
    limit = .05*np.ptp(points[:, :2], axis=0)
    tangent = np.clip(target[1]-footprint[1], -limit, limit)
    normal = np.clip(initial.bias, -.020, .020)
    centre = local.mean(0) @ pose + frame[3]
    extent = (local[1]-local[0]) * .5 @ np.abs(pose)
    room = envelope - centre + np.array([extent, -extent])
    if (room[0]+2.e-6 >= room[1]).any():
        return None
    residual = limits(contact) - limits(points)
    bound = before * .95
    lo, hi = -bound-residual.min(0), bound-residual.max(0)
    if (lo > hi).any():
        return None
    best, result = initial.near, None
    for depth in ((1., .5, .25, .125) if initial.mean >= .006 else (0.,)):
        change = np.clip(np.r_[tangent, normal*depth], lo, hi)
        world = np.clip(change @ goal.T, room[0]+1.e-6, room[1]-1.e-6)
        local_shift = world @ pose.T
        movement = local_shift @ pose
        if (movement < room[0]).any() or (movement > room[1]).any():
            continue
        shift = movement @ goal
        error = float(np.max(np.abs(residual+shift)))
        if error >= before-1.e-5:
            continue
        trial = evaluate(shift)
        # Reject marginal coverage gains or gains bought with larger misses.
        if (trial is None or trial.coverage < initial.coverage-.005
                or trial.near < initial.near+.015 or trial.near <= best
                or trial.mean > initial.mean+.00025 or trial.p95 > initial.p95+.001
                or trial.peak > initial.peak+.002):
            continue
        best = trial.near
        result = local + local_shift, pose, before, error
    return result


def align(record, hull, frame, box, points, envelope, regular=None, *, faces=None):
    """Return a positive local scale and proper rotation, or keep the regular fit.

    The native child stores a full and an inset hull in one local frame. Both
    must keep the same vertex indices, face order and contact relationships.
    A world-axis box fit alone can leave a horizontal collision surface behind
    a vertical pane, or collapse the useful length of a sloped rear screen.
    Optional triangle indices allow a second, bounded translation of the
    fitted shape. Without them the original extrema fit is unchanged.
    """
    if (len(hull) < 4 or len(points) < 3 or not np.isfinite(points).all()
            or not np.isfinite(hull).all() or (box[1] <= box[0]).any()):
        return None
    rotation = frame[:3].astype(float)
    if not np.allclose(rotation @ rotation.T, np.eye(3), atol=1.e-5):
        return None
    try:
        # Use the same signed directions as the actual break map.
        initial = rotation @ axes(record)
        goal = axes(fit_record(record, points))
    except ValueError:
        return None
    if not np.allclose(initial.T @ initial, np.eye(3), atol=1.e-4):
        return None
    size = np.ptp(hull @ initial, axis=0)[:2]
    target = limits(points @ goal)
    if size.min() <= 1.e-6:
        return None
    ratios = (target[1]-target[0])[:2]/size
    if not np.isfinite(ratios).all() or ratios.min() <= 0.:
        return None
    # The minor dimension of a convex pane is contact thickness, not the
    # (often zero) thickness of the visual skin. Don't inflate the margin.
    factors = np.linalg.norm(initial * np.r_[ratios, min(1., ratios.min())], axis=1)
    basis = tangent_axes(initial, factors)
    pose = basis @ goal.T
    if not np.allclose(pose @ pose.T, np.eye(3), atol=1.e-5) or np.linalg.det(pose) <= 0:
        return None
    contact = limits((hull * factors) @ basis)
    offset = (target.mean(0) - contact.mean(0)) @ goal.T
    # Keep the native pivot and frame origin. Translation lives in the same
    # local bounds as the centre of mass and both sets of quantized vertices.
    local = box*factors + (offset - frame[3]) @ pose.T
    centre = local.mean(0) @ pose + frame[3]
    extent = (local[1]-local[0]) * .5 @ np.abs(pose)
    allowed = not ((centre-extent < envelope[0]).any() or (centre+extent > envelope[1]).any())
    # Only replace an ordinary fit when the six contact extrema are closer
    # to the sheet. Use the actual vertices, not a rotated bounding box.
    fallback = box if regular is None else regular
    baseline = (hull-box[0]) * ((fallback[1]-fallback[0]) / (box[1]-box[0])) + fallback[0]
    previous = limits((baseline @ rotation + frame[3]) @ goal)
    proposed = contact + offset @ goal
    error = float(np.max(np.abs(proposed-target)))
    before = float(np.max(np.abs(previous-target)))
    accepted = allowed and error < before - 1.e-5
    if faces is not None and before > 1.e-5 and (accepted or regular is not None):
        start, transform = (local, pose) if accepted else (regular, rotation)
        fitted = (hull-box[0]) * ((start[1]-start[0]) / (box[1]-box[0])) + start[0]
        actual = (fitted @ transform + frame[3]) @ goal
        result = _seat(points @ goal, actual, faces, goal, start, transform, frame, envelope, before)
        if result is not None:
            return result
    return (local, pose, before, error) if accepted else None


def _fixed_footprint_area(boundary):
    return float((boundary[:,0]@np.roll(boundary[:,1],-1)-boundary[:,1]@np.roll(boundary[:,0],-1))*.5)


def _fixed_rotation(angle):
    a=np.deg2rad(angle)
    c,s=np.cos(a),np.sin(a)
    return np.array([[c,s,0],[-s,c,0],[0,0,1.]])


def _fixed_inside(points,outline):
    edges=np.roll(outline,-1,axis=0)-outline
    norm=np.column_stack((-edges[:,1],edges[:,0]))/np.linalg.norm(edges,axis=1)[:,None]
    return np.min(points[:,:2]@norm.T-(outline*norm).sum(1),axis=1)


def _fixed_sampled_rays(section):
    loop,_=section
    lo,hi=limits(loop)
    query=lo+((np.indices((36,36)).reshape(2,-1).T+.5)/36)*(hi-lo)
    kept=query[_fixed_inside(query,loop)>=0]
    return kept


def seat_insert(record, hull, frame, box, points, envelope, regular, faces, baseline, adjacent):
    """Match a tapered fixed contact in its own plane if the standard fit is short.

    The native child keeps its indices, both skins, local origin and handedness.
    Never rotate a sliding leaf or use this as a fallback for a missing contact.
    The indexed surfaces on both sides are checked separately after fitting.
    """
    from glass_fracture import CELLS_PER_METRE
    if faces is None or regular is None or adjacent is None:
        return baseline
    initial=frame[:3].astype(float)@axes(record)
    goal=axes(fit_record(record,points))
    origin=points.mean(0)
    target=(points-origin)@goal
    stock=hull@initial
    base=_footprint(stock)
    fit=_footprint(target)
    if base is None or fit is None:
        return baseline
    src_area=_fixed_footprint_area(base[0])
    goal_area=_fixed_footprint_area(fit[0])
    if min(src_area,goal_area)<.004 or not .1<goal_area/src_area<5:
        return baseline
    probes=_fixed_sampled_rays(fit)
    walls=limits(target)
    span=np.ptp(stock,axis=0)[:2]
    base_shift=(frame[3]-origin)@goal
    shape = _footprint((adjacent-origin)@goal)
    if shape is None or span.min() < 1.e-6 or not len(probes):
        return baseline
    other = _fixed_sampled_rays(shape)
    if not len(other):
        return baseline

    def judge(local,pose):
        centre=local.mean(0)@pose+frame[3]
        extent=(local[1]-local[0])*.5@np.abs(pose)
        if ((centre-extent<envelope[0]).any() or (centre+extent>envelope[1]).any()
                or not np.allclose(pose@pose.T,np.eye(3),atol=1.e-5) or np.linalg.det(pose)<=0.):
            return
        trial=(hull-box[0])*(np.ptp(local,axis=0)/np.ptp(box,axis=0))+local[0]
        surface=(trial@pose)@goal+base_shift
        section=_footprint(surface)
        if section is None:
            return
        polygon=section[0]
        coverage=float((_fixed_inside(probes,polygon)>=0.).mean())
        precision=coverage*goal_area/_fixed_footprint_area(polygon)
        overrun=max(0.,-float(_fixed_inside(polygon,fit[0]).min()))
        overlap=float((_fixed_inside(other,polygon)>=0.).mean())
        error=float(abs(limits(surface)-walls).max())
        return dict(coverage=coverage,precision=precision,overrun=overrun,
                    adjacent=overlap,error=error,score=min(coverage,precision))
    default = (regular,frame[:3].astype(float)) if baseline is None else baseline[:2]
    first=judge(*default)
    if not first:
        return baseline
    if first["coverage"]>=.8:
        return baseline
    # A rigid in-plane rotation and positive local scales keep the same
    # native faces, inset and child. Require better precision and recall.
    best,choice=first,None
    for theta in range(-180,180,5):
        rot=_fixed_rotation(theta)
        ratio=np.ptp(target@rot.T,axis=0)[:2]/span
        areas=np.sqrt(goal_area/src_area)
        for dims in (np.array((areas,areas)),ratio,ratio*areas/np.sqrt(np.prod(ratio))):
            if dims.min()<.3 or dims.max()>2.2:
                continue
            factors=np.linalg.norm(initial*np.r_[dims,min(1.,dims.min())],axis=1)
            basis=tangent_axes(initial,factors)@rot
            pose=basis@goal.T
            mapped=(hull*factors)@basis
            info=_footprint(mapped)
            if info is None:
                continue
            move=np.r_[fit[1]-info[1],walls[:,2].mean()-limits(mapped)[:,2].mean()]
            shift=(move-base_shift)@basis.T
            local=box*factors+shift
            score=judge(local,pose)
            if (not score or score['score']<=best['score'] or score['coverage']<first['coverage']+.02
                    or score['overrun']>min(1./CELLS_PER_METRE,first["overrun"])
                    or score['adjacent']>first["adjacent"]
                    or score['precision']<max(.85,first["precision"]) or score["error"]>.020):
                continue
            best,choice=score,(local,pose,first["error"],score["error"])
    return choice if choice is not None else baseline
