"""Calibrate window travel against both skins of the imported door.

The native clip drives the mover's *local* pose. An exterior intersection
cannot be fixed by moving the closed sheet or by rescaling the door hinge.
A passive carrier can redirect the lift. Direct regulators can instead
use a coincident support along the original hinge line, with the lift
and the rest of the closed assembly compensated in world space.
"""
from typing import NamedTuple

import numpy as np


class Guide(NamedTuple):
    carrier: int
    mover: int
    pane: int
    sibling: tuple
    rotation: np.ndarray


def _span_at(triangles, samples):
    """Min/max lateral detail at each (longitudinal, vertical) ray, in metres."""
    low = np.full(len(samples), np.inf)
    high = -low.copy()
    order = np.argsort(samples[:, 0])
    x = samples[order, 0]
    # Only the small range of sorted samples touched by a face can intersect.
    # Bound each batch even for a densely tessellated interior.
    for block in range(0, len(triangles), 512):
        group = triangles[block:block+512]
        left = np.searchsorted(x, group[:, :, 1].min(1))
        right = np.searchsorted(x, group[:, :, 1].max(1), side="right")
        count = right-left
        span = int(count.sum())
        if not span:
            continue
        face = np.repeat(np.arange(len(group)), count)
        sample = order[np.arange(span)+(right-count.cumsum())[face]]
        z = samples[sample, 1]
        cut = (z >= group[:, :, 2].min(1)[face]) & (z <= group[:, :, 2].max(1)[face])
        pick = sample[cut]
        a, b, c = group[face[cut]].transpose(1,0,2)
        u, v = b-a, c-a
        det = u[:,1]*v[:,2]-v[:,1]*u[:,2]
        ok = np.abs(det)>1.e-10
        den = np.where(ok,det,1.)
        s,t = (samples[pick]-a[:,1:]).T
        p = (s*v[:,2]-t*v[:,1])/den
        q = (t*u[:,1]-s*u[:,2])/den
        hit = ok & (p>=-1.e-7) & (q>=-1.e-7) & (p+q<=1.+1.e-7)
        depth = (a[:,0]+p*u[:,0]+q*v[:,0])[hit]
        np.minimum.at(low,pick[hit],depth)
        np.maximum.at(high,pick[hit],depth)
    return low, high


def _sheet(triangles):
    if not len(triangles) or len(triangles)>100000:
        return
    lo = triangles[:,:,1:].min((0,1))
    hi = triangles[:,:,1:].max((0,1))
    if (hi-lo < .10).any():
        return
    uv = (np.indices((36,24)).reshape(2,-1).T+.5)/[36,24]
    locations = lo+uv*(hi-lo)
    low, high = _span_at(triangles,locations)
    use = np.isfinite(low)
    if use.sum()<len(locations)//4 or np.max((high-low)[use])>.02:
        return
    return np.column_stack(((low[use]+high[use])*.5,locations[use]))


def _crossings(sheet, door, delta):
    fractions = np.array([.25,.5,.75,1.])
    travel = np.repeat(fractions,len(sheet))
    at = np.tile(sheet,(len(fractions),1))+travel[:,None]*delta
    low, high = _span_at(door,at[:,1:])
    # Require both surfaces. A single trim polygon cannot constrain an entire lift.
    use = (high-low > .04) & (at[:,2] <= sheet[:,2].min()+.02)
    if use.sum()<len(sheet) or np.count_nonzero(use & (travel==1.))<.70*len(sheet):
        return
    return (at[use,0]-low[use], high[use]-at[use,0], travel[use])


def tilt(pane, triangles, axis, native):
    """Estimate the stock stroke in glass-map space, then test the imported cavity.

    Never fit a new distance, reflection or shear. Keep the longitudinal
    component and choose the smallest safe reduction in *lateral* motion.
    """
    if not len(triangles) or len(triangles)>100000:
        return
    sheet = _sheet(pane)
    if sheet is None:
        return
    side = np.sign(np.mean(sheet[:,0]))
    mirror = np.array([side,1.,1.])
    sheet *= mirror
    door = triangles*mirror
    axis = np.asarray(axis)*mirror
    if axis[0]<=0 or axis[2]>=-.7 or abs(axis[1])>.1 or np.min(sheet[:,0])<=0:
        return
    delta = axis*np.ptp((native*mirror)@axis)
    height = np.ptp(sheet[:,2])
    if height < .10 or not .65*height < -delta[2] < 1.5*height:
        return
    data = _crossings(sheet,door,delta)
    if data is None:
        return
    inner, outer, fraction = data
    if np.mean(outer<-.005)<.06 or np.mean(inner<-.005)>.02:
        return
    # Scale clearance to usable door depth. Ignore isolated seams and handles.
    margin = .08*np.median(inner+outer)
    limit = delta[0]+np.quantile((outer-margin)/fraction,.02)
    if not 0. < limit < delta[0]:
        return
    length = np.hypot(delta[0],delta[2])
    theta = np.arcsin(delta[0]/length)-np.arcsin(limit/length)
    if not 0 < theta < np.deg2rad(15):
        return
    c,s = np.cos(theta),np.sin(theta)
    corrected = np.array([limit, delta[1],-np.sqrt(length**2-limit**2)])
    check = _crossings(sheet,door,corrected)
    if check is None:
        return
    inside,outside,_ = check
    if (np.mean(outside<0.) > .01 or np.mean(inside<0.) > .02 or
            np.quantile(inside,.03) < 0. or np.quantile(outside,.03)<0.):
        return
    rotation = np.array([[c,0.,-side*s],[0.,1.,0.],[side*s,0.,c]])
    return rotation,dict(strokeEstimate=(delta*mirror).tolist(), guidedStroke=(corrected*mirror).tolist(),
                         beforeOutside=float(np.mean(outer<0.)),afterOutside=float(np.mean(outside<0.)))


def _geometry(doc, data, parts, role, subsets, fixed):
    from light_assignments import triangles

    faces = []
    for (node, index), (_, points) in parts.items():
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        keys = list(mesh.get("_source_primitives",range(len(mesh["primitives"]))))
        part = mesh["primitives"][keys.index(index)]
        n = doc["accessors"][part["attributes"]["POSITION"]]["count"]
        rows = triangles(doc,data,part)
        selection = subsets.get((role,(node,index)))
        if selection is None:
            selection = np.arange(n)
            omit = fixed.get((node,index),{})
            if omit:
                selection = np.delete(selection,sorted(omit))
        if len(selection)!=len(points):
            return
        if n!=len(selection) or (role,(node,index)) in subsets:
            dense = np.full(n,-1,dtype=int)
            dense[selection] = np.arange(len(points))
            rows = dense[rows]
            rows = rows[np.all(rows>=0,axis=1)]
        if len(rows):
            faces.append(points[rows])
    if faces:
        return np.vstack(faces)


def _chain(role, door, rig, skeleton, groups, damage):
    """Only turn a passive, unrendered intermediary. Never turn the door."""
    joints = {b["name"]:b for b in skeleton}
    detail = rig.details.get(role,{})
    door_name = rig.joints.get(door)
    if "liftRest" not in detail or door_name is None:
        return
    carrier = door_name.replace("door_", "doorcard_",1)
    mover = role+"_mover"
    if carrier not in joints or mover not in joints:
        return
    h, k, j, leaf = (joints[n]["index"] for n in (door_name,carrier,mover,role))
    if (carrier in groups or mover in groups or
            any(name in rig.positions or name in rig.targets for name in (carrier,mover)) or
            any(carrier in mapping.values() for mapping in rig.fixed_glass.values()) or
            any(skeleton[i]["parent"]!=p for i,p in ((k,h),(j,k),(leaf,j))) or
            [b["index"] for b in skeleton if b["parent"]==j]!=[leaf]):
        return
    siblings = tuple(b["index"] for b in skeleton if b["parent"]==k and b["index"]!=j)
    for i in siblings:
        lamp = skeleton[i]["name"]
        if lamp!="doorlight_"+role[-2:] or lamp in groups:
            return
        # The courtesy lamp can carry its own passive glass. Compensating
        # the lamp preserves both bind matrices without touching its lens.
        lenses = [b for b in skeleton if b["parent"]==i]
        if len(lenses)>1 or any(b["name"]!=lamp+"_glass" or b["name"] in groups
                                or any(c["parent"]==b["index"] for c in skeleton)
                                for b in lenses):
            return
    grid = damage.grid
    region = damage.regions.get(h)
    if (region is None or not 0<region<len(grid.blocks) or grid.blocks[region,6]!=h or
            any(i in grid.blocks[:,6] for i in (j,k,*siblings)) or
            any(tuple(map(int,grid.bones[i,2:4])) != (region,0xffff)
                for i in (j,k,*siblings))):
        return
    for i in (h,k,j,leaf,*siblings):
        matrix = np.asarray(skeleton[i]["bind_matrix"]).reshape(4,4)
        if not np.allclose(matrix[:3,:3],np.eye(3),atol=2.e-5):
            return
    return k, j, leaf, siblings


def _arc_clearance(points, solid, stroke, pivot, angle, *, ceiling=None):
    """Sweep both skins on a circular path about the local longitudinal axis."""
    def turn(theta):
        s, c = np.sin(theta), np.cos(theta)
        return np.array([[c,0.,s], [0.,1.,0.], [-s,0.,c]])

    # Choose the arc through the midpoint-rule endpoint d (I + R)/2.
    # The guide is free to translate longitudinally, hence the pseudo-inverse.
    final = turn(angle)
    arm = .5 * stroke @ (np.eye(3) + final) @ np.linalg.pinv(np.eye(3) - final)
    low_limit = points[:,:,2].min() + .02 if ceiling is None else ceiling
    outer, inner = [], []
    for t in np.linspace(.1, 1., 10):
        r = turn(t * angle)
        delta = arm @ (np.eye(3) - r)
        delta[1] = stroke[1] * t
        current = (points - pivot) @ r + pivot + delta
        lo, hi = _span_at(solid, current[:,:,1:].reshape(-1,2))
        lo, hi = lo.reshape(2,-1), hi.reshape(2,-1)
        valid = np.all((hi-lo>.04) & (current[:,:,2] <= low_limit), axis=0)
        if np.mean(valid) < .70*t:
            return
        inner.append(current[0,valid,0] - lo[0,valid])
        outer.append(hi[1,valid] - current[1,valid,0])
    return np.concatenate(outer).min(), np.concatenate(inner).min(), max(np.count_nonzero(a<-.005) for a in outer)


def _direct_candidate(pane, solid, axis, native, pivot):
    """Bound the support height from the imported contour and native stroke.

    This is a geometric test for a direct, curved regulator, not an animation
    decoder. A straight or weakly constrained descent must not be refitted.
    """
    if not len(solid) or len(solid)>100000 or not len(native):
        return
    centre = _sheet(pane)
    if centre is None:
        return
    mirror = np.array([np.sign(np.mean(centre[:,0])),1.,1.])
    d = axis * np.ptp(native @ axis) * mirror
    height = np.ptp(centre[:,2])
    if (not np.isfinite(d).all() or np.min(centre[:,0]*mirror[0])<=0 or axis[2]>=-.7 or
            d[0]<=0 or abs(d[1])>-.1*d[2] or height<.1 or not .65*height < -d[2] < 1.5*height):
        return
    theta = np.arctan2(d[0], -d[2])
    if theta>=np.pi/4:
        return
    # In a mirrored cross-section, a point at arm L gains lateral extent
    # Lz sin(a) - Lx (1 - cos(a)). The maximum compensating axial rise
    # over 0 < a <= theta follows from (1 - cos(a))/sin(a) = tan(a/2).
    arm = (pane.reshape(-1,3) - pivot) * mirror + d * .5
    rise = float((arm[:,2]+np.maximum(0.,-arm[:,0])*np.tan(.5*theta)).max())
    if not 0 < rise < -d[2]:
        return
    yz = centre[:,1:]
    a, b = _span_at(pane*mirror, yz)
    points = np.stack([np.column_stack([x,yz]) for x in (a,b)])
    start, cavity = pivot * mirror, solid * mirror
    move = np.array([0.,0.,rise])
    metrics = []
    # Check an interval of plausible curves relative to the stock guide.
    # Reject isolated trim contacts, an ambiguous exit or an inner strike.
    for angle in -np.linspace(.25,.75,5)*theta:
        before = _arc_clearance(points, cavity, d, start, angle)
        if before is None or before[2]<3 or before[1]<-.005:
            return
        after = _arc_clearance(points, cavity, d, start+move, angle)
        if after is None or min(after[:2])<-.005:
            return
        metrics.append(dict(angleDegrees=float(np.degrees(angle)),
                            beforeMetres=list(map(float,before[:2])), afterMetres=list(map(float,after[:2]))))
    return move, metrics


def _direct_chain(role, door, rig, skeleton, groups, damage, *, paired=False):
    """Require a source hinge, co-located native carrier and known attachments."""
    detail = rig.details.get(role,{})
    panel = rig.details.get(door,{})
    name, anchor = panel.get("joint"), panel.get("anchor")
    mover = role + "_mover"
    if (not name or anchor != name.replace("door_", "door_droop_", 1)
            or panel.get("basis") != "Source hinge" or panel.get("collision") != "Source collision bounds"
            or detail.get("collision") != "Imported pane surface" or detail.get("anchor") != mover
            or "liftRest" not in detail or anchor not in rig.positions
            or name in rig.positions or mover in rig.positions or role not in rig.positions
            or role in rig.static_panes or name not in rig.targets or mover in groups):
        return
    joints = {q["name"]:q["index"] for q in skeleton}
    if not {name,anchor,role,mover}.issubset(joints):
        return
    for part, parent in ((name,anchor), (role,name)):
        if (part not in groups or groups[part]["parent"] != parent or len(groups[part]["children"])!=1):
            return
    p, h, j, leaf = (joints[q] for q in (anchor,name,mover,role))
    if (any(skeleton[i]["parent"]!=parent for i,parent in ((h,p),(j,h),(leaf,j)))
            or [b["index"] for b in skeleton if b["parent"]==j]!=[leaf]
            or not np.allclose(skeleton[h]["translation"],0,atol=1.e-6,rtol=0.)):
        return
    for i in (p,h,j,leaf):
        matrix = np.asarray(skeleton[i]["bind_matrix"]).reshape(4,4)
        if not np.allclose(matrix[:3,:3],np.eye(3),atol=2.e-5,rtol=0):
            return
    siblings = tuple(q["index"] for q in skeleton if q["parent"]==h and q["index"]!=j)
    allowed = {name.replace("door_",prefix,1) for prefix in ("doorcard_", "handle_")}
    if not paired and any(skeleton[i]["name"] not in allowed or skeleton[i]["name"] in groups
                          for i in siblings):
        return
    # The physical child and its pane must stay in their original coupled
    # damage cells. Never move a grid, especially a shared body corner.
    grid = damage.grid
    parent_region, region = int(grid.bones[h,2]), int(grid.bones[j,2])
    if (not 0 < parent_region < len(grid.blocks) or not 0 < region < len(grid.blocks)
            or grid.bones[p,2]!=0 or grid.bones[p,4]==0xffff or grid.bones[h,4]==0xffff
            or grid.bones[j,4]==0xffff or j in grid.blocks[:,6] or grid.bones[leaf,4]!=0xffff
            or damage.regions.get(h)!=region or grid.blocks[parent_region,6]!=p
            or tuple(grid.blocks[region,6:8])!=(h,parent_region)
            or tuple(grid.bones[j,1:4])!=(h,region,0xffff)):
        return
    if paired:
        if not _supported_siblings(siblings,skeleton,groups,grid,h,region,role):
            return
    elif any(tuple(grid.bones[i,1:4])!=(h,region,0xffff) for i in siblings):
        return
    # A translated, independent cage would also carry its damage points.
    # Require both directions of each linkage to share body anchors, as
    # expected by physics_pose.adjusted_grid for an immovable lattice.
    from physics_pose import _span
    body = grid.points[_span(grid.blocks[0])]
    for joint, block in ((p,parent_region),(h,region)):
        linked = int(grid.bones[joint,3])
        if (not 0 < linked < len(grid.blocks) or linked == block
                or grid.blocks[block,10]!=linked or grid.blocks[linked,10]!=block
                or grid.blocks[linked,6]!=joint):
            return
        for row in (grid.blocks[block],grid.blocks[linked]):
            points = grid.points[_span(row)]
            if (row[8]!=0xffff or not len(points) or
                    not np.all(np.any(np.max(abs(points[:,None]-body), axis=2)<2.e-6, axis=1))):
                return
    return p, h, j, leaf, siblings


def _guide_direct(role, direct, rig, skeleton, grid, glass, solid, stock, *, paired=None):
    """Slide the pivot along its own axis while retaining the lift's local pose."""
    p, h, j, _, siblings = direct
    detail = rig.details[role]
    rest = np.asarray(detail["liftRest"])
    hinge = np.asarray(rig.positions[skeleton[p]["name"]])
    if not np.allclose(rest, hinge+np.asarray(skeleton[j]["translation"]),atol=1.e-6,rtol=0.):
        return
    result = paired or _direct_candidate(glass, solid, stock.axes[:,1], stock.positions, rest)
    if result is None:
        return
    move, metrics = result
    if paired is not None:
        # Keep each co-mounted part exactly representable. The old local
        # transform and the new lift height are both stored as float32.
        offsets = np.array([skeleton[i]["translation"][2] for i in siblings])
        step = float(np.max(np.abs(np.spacing(offsets.astype(np.float32)))))
        z = round(move[2]/step)*step
        if abs(z-move[2]) > 1.e-6 or not np.array_equal(
                (offsets-z).astype(np.float32).astype(float)+float(z), offsets):
            return
        move = np.array([0.,0.,float(z)])

    def error(index, xyz):
        section = int(grid.bones[index,2])
        got = grid.decode(grid.project(section,xyz[None]))[0]
        return float(np.linalg.norm(got-xyz))

    before = error(h,hinge)
    after = error(h,hinge+move)
    rest_error = error(j,rest+move)
    if not (error(p,hinge)<=.001 and (after<=.001 or after<before) and rest_error<=.001):
        return
    # Explicit targets already use world coordinates. Pin the remaining
    # siblings to the unmodified world frame so their descendants follow.
    for i in siblings:
        q = skeleton[i]
        if q["name"] in rig.positions:
            continue
        if paired is not None:
            # Mirror cages and lamp children are indexed by their original
            # world anchors. Avoid reconstructing them through local sums.
            inherited = hinge - np.asarray(skeleton[h]["pivot"])
            rig.positions[q["name"]] = np.asarray(q["pivot"])+inherited
        else:
            rig.positions[q["name"]] = hinge+np.asarray(q["translation"])
    rig.positions[skeleton[h]["name"]] = hinge+move
    detail["liftGuide"] = dict(kind="axial",restAnchor=(rest+move).tolist(),
                               displacement=move.tolist(),beforeMetres=before,afterMetres=after,
                               moverErrorMetres=rest_error,clearance=metrics)



def _supported_siblings(siblings, skeleton, groups, grid, h, region, role):
    """Allow a verified independent mirror only for the paired guide path."""
    door = skeleton[h]["name"]
    mirror = "mirror_" + role.split("_")[-1][0]
    found = False
    for i in siblings:
        name = skeleton[i]["name"]
        if tuple(grid.bones[i,1:3]) != (h, region):
            return False
        linked = int(grid.bones[i,3])
        if name != mirror:
            if linked != 0xffff or name in groups or not name.startswith(
                    ("doorcard_", "handle_", "mirror_cable_", "siren_side_")):
                return False
            continue
        data = groups.get(name)
        if (found or not data or data["parent"] != door or len(data["children"]) != 1
                or not 0 < linked < len(grid.blocks) or grid.blocks[linked,6] != i):
            return False
        partner = int(grid.blocks[linked,10])
        if (not 0 < partner < len(grid.blocks) or grid.blocks[partner,10] != linked
                or tuple(grid.blocks[partner,6:8]) != (i, region)):
            return False
        found = True
    return found


def _paired_profile(glass, solid, stock, pivot, side):
    if not len(solid) or len(solid) > 100000 or not len(stock.positions):
        return
    m = np.array([side, 1., 1.])
    sheet = _sheet(glass)
    if sheet is None or np.ptp(sheet[:,2]) < .10 or np.min(sheet[:,0]*side) <= 0.:
        return
    axis = stock.axes[:,1]
    d = axis * np.ptp(stock.positions @ axis) * m
    theta = np.arctan2(d[0], -d[2])
    if (not 0. < theta < np.pi/4 or axis[2] >= -.7 or abs(d[1]) > -.1*d[2]
            or not .65 < -d[2] / np.ptp(sheet[:,2]) < 1.5):
        return
    pane, cavity = glass*m, solid*m
    # The lift turns around the longitudinal axis. These are exactly the
    # triangles that can cover a ray below the aperture during its stroke.
    y0 = np.min(pane[:,:,1]) + min(0., d[1])
    y1 = np.max(pane[:,:,1]) + max(0., d[1])
    cavity = cavity[(np.min(cavity[:,:,2],axis=1) <= np.min(pane[:,:,2]))
                    & (np.min(cavity[:,:,1],axis=1) <= y1)
                    & (np.max(cavity[:,:,1],axis=1) >= y0)]
    if not len(cavity):
        return
    arm = pane.reshape(-1,3) - pivot*m + .5*d
    support = np.max(arm[:,2] + np.maximum(0., -arm[:,0])*np.tan(.5*theta))
    lo, hi = _span_at(pane, sheet[:,1:])
    points = np.stack([np.column_stack([x,sheet[:,1:]]) for x in (lo,hi)])
    return points, cavity, d, pivot*m, theta, support, pane


def _paired_candidate(low, high):
    """Match *only* fully mirrored apertures with non-mirrored support heights.

    This path moves the lower lift along the original vertical hinge line.
    Keep the higher side if it already agrees with its own contour. Match
    its clearance inside both door skins without extending either stroke.
    """
    if low is None or high is None:
        return
    points, cavity, d, pivot, theta, support, pane = low
    ref, door, stroke, top, angle, other, glass = high
    rise = top[2] - pivot[2]
    if (np.max(abs(d-stroke)) > .002 or np.max(abs(pivot[:2]-top[:2])) > .01
            or not 0. < rise < -d[2] or rise*np.sin(theta*.25) <= .005
            or abs(other) > .005 or abs(support-rise) > .005):
        return
    for op in (np.min, np.max):
        if np.max(abs(op(pane,axis=(0,1))-op(glass,axis=(0,1)))) > .002:
            return
    # Compare both directions. A missing patch or a second different skin
    # disqualifies this as a reference even when bounding boxes agree.
    for sample, peer in ((points,glass),(ref,pane)):
        x = np.stack(_span_at(peer,sample[0,:,1:]))
        good = np.max(abs(x-sample[:,:,0]),axis=0) <= .002
        if np.mean(good) < .99:
            return
    move = np.array([0.,0.,rise])
    metrics = []
    observed = False
    for fraction in (.25, .375, .5, .75, 1.):
        # Stay below the actual bottom of the sheet. Above that line a
        # mirror rather than the door cavity can cover the entire ray.
        def contact(arc, xyz):
            p, shell, delta, _, a, _, mesh = arc
            return _arc_clearance(p, shell, delta, xyz, -a*fraction, ceiling=np.min(mesh[:,:,2]))

        before = contact(low, pivot)
        after = contact(low, pivot+move)
        other = contact(high, top)
        if (before is None or after is None or other is None or min(before[1],after[1],other[1]) < .005
                or after[0] < before[0] or after[2] > before[2]
                or np.max(abs(np.subtract(after[:2],other[:2]))) > .002):
            return
        observed |= before[2] >= 3 and before[2] > after[2] and before[0]+.005 < after[0]
        metrics.append(dict(angleDegrees=float(-np.degrees(theta*fraction)),
                            beforeMetres=list(map(float,before[:2])), afterMetres=list(map(float,after[:2])),
                            oppositeMetres=list(map(float,other[:2]))))
    if observed:
        return move, metrics


def _paired_guide(candidates, rig, skeleton, grid):
    if len(candidates) != 2:
        return
    pair = sorted(candidates, key=lambda x: rig.details[x[0]]["liftRest"][2])
    if (rig.details[pair[1][0]]["liftRest"][2] - rig.details[pair[0][0]]["liftRest"][2]) <= .005:
        return
    profiles, stock_origins = [], []
    for _, direct, _, _, _, side in pair:
        stock_origins.append(np.asarray(skeleton[direct[2]]["pivot"])*[side,1.,1.])
    if abs(stock_origins[0]-stock_origins[1]).max() > .001:
        return
    for role, _, glass, solid, stock, side in pair:
        support = np.asarray(rig.details[role]["liftRest"])
        profiles.append(_paired_profile(glass,solid,stock,support,side))
    paired = _paired_candidate(*profiles)
    if paired is not None:
        role,direct,glass,solid,stock,_ = pair[0]
        _guide_direct(role,direct,rig,skeleton,grid,glass,solid,stock,paired=paired)


def plan(doc, data, fragment, skeleton, rig, groups, damage, parts, subsets, windows):
    """One guide for every native detail tier, based on the actual source surfaces."""
    from glass_attributes import samples
    from vehicle_glass import read_windows
    pairs = {"f": [], "r": []}
    for role,door in (("window_lf","door_left"), ("window_rf","door_right"),
                      ("window_lr","door_left_rear"), ("window_rr","door_right_rear")):
        if role not in parts or door not in parts or role not in windows:
            continue
        chain = _chain(role,door,rig,skeleton,groups,damage)
        if chain is None:
            direct = _direct_chain(role,door,rig,skeleton,groups,damage)
            paired = direct is None
            if paired:
                direct = _direct_chain(role,door,rig,skeleton,groups,damage,paired=True)
                if direct is None:
                    continue
            leaf = direct[3]
        else:
            k, j, leaf, siblings = chain
        stock = samples(fragment,0,read_windows(fragment.v),{windows[role]:role},{role:leaf}).get(leaf)
        if stock is None:
            continue
        glass = _geometry(doc,data,parts[role],role,subsets,rig.fixed_glass)
        solid = _geometry(doc,data,parts[door],door,subsets,rig.static_vertices)
        if glass is None or solid is None:
            continue
        if chain is None:
            if paired:
                pairs[role[-1]].append((role,direct,glass,solid,stock,-1 if role[-2]=="l" else 1))
            else:
                _guide_direct(role,direct,rig,skeleton,damage.grid,glass,solid,stock)
            continue
        result = tilt(glass,solid,stock.axes[:,1],stock.positions)
        if result is None:
            continue
        rotation, metrics = result
        # The carrier origin and clip local transform both stay put. Make
        # sure the resulting mover still has a valid independent damage cell.
        detail = rig.details[role]
        rest = np.asarray(detail["liftRest"])
        arm = np.asarray(skeleton[j]["pivot"])-skeleton[k]["pivot"]
        new_rest = rest + arm@rotation - arm
        grid = damage.grid
        region = int(grid.bones[j,2])
        if np.linalg.norm(grid.decode(grid.project(region,new_rest[None]))[0]-new_rest)>.001:
            continue
        rig.guides.append(Guide(k,j,leaf,siblings,rotation))
        detail["liftGuide"] = dict(**metrics,restAnchor=new_rest.tolist())
    for candidates in pairs.values():
        _paired_guide(candidates,rig,skeleton,damage.grid)


def apply(f, skeleton, guides):
    """Rebase children in the closed pose while keeping the clip bytes intact."""
    from joint_pose import rotation_quaternion
    from panels import word
    from physics_pose import _array, frames
    from vehicle_scene import affine

    world = frames(f,skeleton)
    sk = f.ptr(f.draw+24)
    descriptors, inverse, local = (f.ptr(sk+field) for field in (40,48,56))
    grid = f.ptr(f.ptr(160)+32) if word(f.v,160,"Q") else None
    target = world.copy()
    pending = []

    def queue_quaternion(at, before, after):
        q = _array(f,at,(4,))
        if not np.allclose(np.asarray(affine({"rotation":q.tolist()}))[:3,:3].T,before,atol=3.e-5):
            raise ValueError("Incompatible window carrier orientation")
        pending.append((q,rotation_quaternion(after)))

    def queue_position(at, before, after):
        dest = _array(f,at,(3,))
        if not np.allclose(dest,before,rtol=0,atol=5.e-6):
            raise ValueError("Incompatible window carrier translation")
        pending.append((dest,after))

    for k,j,leaf,siblings,rotation in guides:
        if not np.allclose(world[k,:3,:3],np.eye(3),atol=3.e-5):
            raise ValueError("Unexpected window carrier transform")
        target[k,:3,:3] = rotation
        target[j] = world[j]@np.linalg.inv(world[k])@target[k]
        for i in (k,j,leaf,*siblings):
            if i!=j:
                p = skeleton[i]["parent"]
                before = world[i]@np.linalg.inv(world[p])
                after = target[i]@np.linalg.inv(target[p])
                queue_quaternion(descriptors+80*i,before[:3,:3],after[:3,:3])
                queue_position(descriptors+80*i+16,before[3,:3],after[3,:3])
                pending.append((_array(f,local+64*i,(4,4))[:,:3],after[:,:3]))
            if i in (k,j):
                pending.append((_array(f,inverse+64*i,(4,4))[:,:3],np.linalg.inv(target[i])[:,:3]))
                if grid is not None:
                    queue_quaternion(grid+48*i+32,world[i,:3,:3],target[i,:3,:3])
                    queue_position(grid+48*i+16,world[i,3,:3],target[i,3,:3])
    for dest,values in pending:
        dest[:] = values
    if not np.allclose(frames(f,skeleton),target,rtol=0.,atol=5.e-6):
        raise ValueError("Window guide changed a closed component pose")
