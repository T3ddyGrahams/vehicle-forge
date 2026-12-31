"""Read back wheel bind frames and analyse independent motion samples.

This module never animates a vehicle. Bind probes can reject a bad conversion,
but only an observed sequence can establish native rotation direction.
"""
import math
import struct

import numpy as np

from native_preflight import verify_pose
from wheel_assembly import CORNERS


def _unit(vector):
    length = np.linalg.norm(vector)
    if not np.isfinite(length) or length < 1e-8:
        raise ValueError("Degenerate wheel frame")
    return vector / length


def _frame(centres):
    # Derive handedness from the actual mounts, independently of mesh axes.
    front = centres["lf"] + centres["rf"]
    rear = centres["lr"] + centres["rr"]
    right = _unit(centres["rf"] - centres["lf"] + centres["rr"] - centres["lr"])
    up = _unit(np.cross(right, front - rear))
    if up[2] <= 0:
        raise ValueError("Wheel mounts disagree with native Z-up orientation")
    return right, np.cross(up, right), up


def _probe(bind, inverse, scale, frame):
    """Probe a unit tread point using the native row-vector inverse bind.

    Scale precedes local rotation. Back it out of the rotation frame so a
    paired sign on a rim socket cannot reverse the dynamic quaternion axis.
    An authored mirror is already baked into vertex positions.
    """
    right, forward, up = frame
    if not np.isfinite(scale).all() or np.any(scale == 0):
        raise ValueError("Invalid wheel socket scale")
    basis = bind[:3,:3] / scale[:,None]
    if (not np.allclose(basis @ basis.T, np.eye(3), atol=1e-4)
            or np.linalg.det(basis) <= 0):
        raise ValueError("Incompatible wheel rotation frame")
    index = int(np.argmax(np.abs(basis @ right)))
    axis = _unit(basis[index])
    if abs(axis @ right) < math.sqrt(.5):
        raise ValueError("Ambiguous native wheel axle")
    top = _unit(up - axis * (axis @ up))
    # dR/dtheta at rest, in the wheel's own quaternion space. Measure
    # positive angular velocity against vehicle forward, per corner.
    def tangent(point):
        local = np.r_[point, 1.] @ inverse
        return np.cross(np.eye(3)[index],local[:3] * scale) @ basis
    pivot = bind[3,:3]
    speed = tangent(pivot + top) @ forward
    if abs(speed) < .5 or np.linalg.norm(tangent(pivot)) > .001:
        raise ValueError("Invalid native wheel pivot or angular response")
    sign = 1 if speed > 0 else -1
    contact = sign * tangent(pivot - top)
    if contact @ forward >= 0:
        raise ValueError("Unexpected wheel contact direction")
    return dict(localAxis=index, axis=axis.tolist(), forwardSign=sign, reverseSign=-sign,
                contactForwardProjection=float(contact @ forward))


def verify_kinematics(fragment, reference, assembly, *, exact_retained=False, imported_components=None):
    """Compare the final serialized native joints with their donor, per tier."""
    f = fragment
    sk = f.ptr(f.draw + 24)
    descriptors = f.ptr(sk + 40)
    count, = struct.unpack_from("<H", f.v, sk + 108)
    bones = reference["drawable"]["skeleton"]
    if count != len(bones):
        raise ValueError("Wheel skeleton differs from the donor")
    parents = [struct.unpack_from("<H", f.v, descriptors + 80*i + 70)[0] for i in range(count)]
    local, inverse = (np.frombuffer(f.v, "<f4", count*16, f.ptr(sk+field)).reshape(count,4,4)[:,:,:3]
                      for field in (56,48))
    world = verify_pose(parents,local,inverse)
    stock = {b["name"]: b for b in bones}
    # A correct inverse bind can coexist with a stale quaternion in the
    # animation descriptor or the optional cached world transforms.
    from vehicle_scene import affine
    cache = f.ptr(f.ptr(160)+32) if struct.unpack_from("<Q",f.v,160)[0] else None
    scales = {}
    def check_chain(i):
        while i not in scales:
            at = descriptors+80*i
            name = f.ptr(at+48)
            joint = bones[i]["name"]
            expected = joint.encode("ascii") + b"\0"
            if f.v[name:name+len(expected)] != expected or (i and parents[i] != bones[i]["parent"]):
                raise ValueError(f"{joint}: changed wheel hierarchy")
            scale = np.array(struct.unpack_from("<3f",f.v,at+32))
            q = struct.unpack_from("<4f",f.v,at)
            t = struct.unpack_from("<3f",f.v,at+16)
            pose = np.asarray(affine(dict(rotation=q,translation=t,scale=scale))).T
            if not np.allclose(pose[:,:3],local[i],rtol=0,atol=1e-5):
                raise ValueError(f"{joint}: animation descriptor differs from the local bind")
            if cache is not None:
                q = struct.unpack_from("<4f",f.v,cache+48*i+32)
                t = struct.unpack_from("<3f",f.v,cache+48*i+16)
                cumulative=scale
                if joint.startswith("tempbrakedisc_") and i:
                    parent=descriptors+80*parents[i]
                    cumulative=scale*np.asarray(struct.unpack_from("<3f",f.v,parent+32))
                pose = np.asarray(affine(dict(rotation=q,translation=t,scale=cumulative))).T
                if not np.allclose(pose,world[i],rtol=0,atol=1e-5):
                    raise ValueError(f"{joint}: cached world transform differs from the bind")
            scales[i] = scale
            if not i:
                break
            i = parents[i]

    centres = {c:world[stock["wheel_"+c]["index"],3,:3] for c in CORNERS}
    frame = _frame(centres)
    from wheel_topology import from_skeleton
    corners = from_skeleton(bones)
    if assembly:
        imported_components=assembly.components
    if imported_components is not None and len(corners)!=4:
        raise ValueError("Incomplete imported wheel set for the native axle topology")
    if exact_retained and imported_components is not None:
        raise ValueError("Expected entirely native wheel assemblies")
    if exact_retained or (assembly is None and imported_components is not None):
        # Paired tyres share hubs and some native brakes have an authored
        # radial offset. Prove the complete mechanical chain is unchanged.
        for b in bones:
            if b["name"].lower().startswith(("wheel_", "spacer_wheel_", "hub_", "brakedisc", "tempbrakedisc_", "caliper", "suspension")):
                check_chain(b["index"])
        allowed = set()
        if not exact_retained:
            # Only retained brake leaves may shrink. Never apply the
            # generic coaxial tolerance to a measured native offset.
            for family,prefixes in (("brakediscs",("brakedisc","brakedisc_guard")),
                                    ("calipers",("caliper",))):
                if family not in imported_components:
                    allowed.update(p+"_"+c for p in prefixes for c in CORNERS)
        from vehicle_fit import brake_auxiliary
        names = [b["name"] for b in bones]
        for i,scale in scales.items():
            original = np.asarray(bones[i]["bind_matrix"]).reshape(4,4)
            if (names[i] in allowed and 0 < scale[0] < 1 and np.all(scale==scale[0])):
                aux=brake_auxiliary(names,parents,i)
                if aux is not None and not np.allclose(scales[aux]*scale,1.,rtol=0,atol=1.e-6):
                    raise ValueError("Uncompensated auxiliary brake mount")
                original[:3,:3]*=scale[0]
            if not np.allclose(original,world[i],rtol=0,atol=1e-5):
                raise ValueError(bones[i]["name"]+": modified native wheel or suspension transform")
    from wheel_assembly import brake_carriers
    carriers = brake_carriers(bones) if imported_components is not None else {}
    rows = {}
    for c in sorted(corners):
        wheel, caliper = "wheel_"+c, carriers.get(c,"caliper_"+c)
        w = stock[wheel]["index"]
        k = stock.get(caliper,{}).get("index")
        d = stock.get("brakedisc_"+c,{}).get("index")
        for i in (w,k,d):
            if i is not None:
                check_chain(i)
        ancestor = parents[k] if k is not None else 65535
        while ancestor != 65535:
            if ancestor in (w,d) or (imported_components is not None and bones[ancestor]["name"]=="hub_"+c):
                raise ValueError(f"{c}: caliper inherits axle rotation")
            ancestor = parents[ancestor]
        scale = scales[w]
        original = np.asarray(bones[w]["bind_matrix"]).reshape(4,4)
        if not np.allclose(original,world[w],rtol=0,atol=1e-5):
            raise ValueError(f"{c}: wheel socket scale, frame or pivot differs from the native donor")
        check = _probe(world[w],inverse[w],scale,frame)
        visual = wheel
        if assembly and assembly.render_joints:
            from wheel_assembly import rolling_joints
            visual = rolling_joints(stock)[c]
            if assembly.render_joints[c] != visual:
                raise ValueError(f"{c}: inconsistent visual wheel joint")
            check_chain(stock[visual]["index"])
        owner = stock[visual]["index"]
        parts = (assembly.diagnostics[c]["primitives"] if assembly else ())
        for part in parts:
            key = part["node"],part["primitive"]
            if key not in assembly.bindings:
                continue
            expected = caliper if "calipers" in part["families"] else visual
            if part["joint"] != expected or assembly.bindings[key]+"_"+c != expected:
                raise ValueError(f"{c}: incompatible wheel or caliper spin ownership")
        rows[c] = dict(parent=bones[parents[w]]["name"],wheel=w,caliper=k,
                       visualWheel=owner,disc=owner if assembly and "brakediscs" in assembly.components else d,
                       caliperParent=bones[parents[k]]["name"] if k is not None else None,
                       socketScale=scale.tolist(),**check)
    return dict(method="Static inverse-bind probe. Runtime motion requires observations.",
                corners=rows)


def _motion(times, deltas, travel, repeats, max_omega, phase_error):
    """Bound unwrapping per actual frame interval including measurement error."""
    times = np.asarray(times,dtype=float)
    travel = np.asarray(travel,dtype=float)
    if (times.ndim != 1 or len(times)<2 or travel.shape!=times.shape
            or deltas.shape!=(len(times)-1,) or not np.isfinite(times).all()
            or not np.isfinite(travel).all() or not np.isfinite(deltas).all()
            or np.any(np.diff(times)<=0) or type(repeats) is not int or repeats<1
            or not math.isfinite(phase_error) or phase_error<0
            or (max_omega is not None and (not math.isfinite(max_omega) or max_omega<0))):
        raise ValueError("Invalid wheel observations")
    half = math.pi/repeats
    result = []
    for dt, delta, distance in zip(np.diff(times),deltas,np.diff(travel),strict=True):
        angle = float((delta + half) % (2*half) - half)
        if max_omega is None or max_omega*dt + 2*phase_error >= half:
            verdict = "aliasPossible"
        elif abs(angle) > max_omega*dt + 2*phase_error + 1e-9:
            verdict = "inconsistentBound"
        elif abs(angle) <= 2*phase_error + 1e-9:
            verdict = "noResolvedSpin"
        elif distance == 0:
            verdict = "spinAtRest"
        else:
            verdict = "aligned" if angle*distance > 0 else "opposed"
        result.append(dict(seconds=float(dt),apparentRadians=angle,travel=float(distance),result=verdict))
    return result


def screen_motion(times, centers, marks, travel, *, facing, repeats, max_omega=None, phase_error=0.):
    """Measure a rectified side view, image Y down. Positive means rolling forward.

    Pass cumulative signed forward travel and frame timestamps in seconds.
    Facing is +1 for a nose pointing screen right and -1 for left. Use the
    number of indistinguishable features, or 1 for a unique tracked mark.
    A speed bound must be independent of chassis speed (slip and wheelspin).
    Without one, return apparent motion only. All angles are radians.
    """
    centers, marks = np.asarray(centers,dtype=float), np.asarray(marks,dtype=float)
    if facing not in (-1,1) or centers.shape != (len(times),2) or marks.shape != centers.shape:
        raise ValueError("Invalid side view")
    offsets = marks - centers
    if np.any(np.linalg.norm(offsets,axis=1) < 1e-8):
        raise ValueError("A wheel marker must be off-axis")
    phase = np.arctan2(facing * offsets[:,0], -offsets[:,1])
    return _motion(times,np.diff(phase),travel,repeats,max_omega,phase_error)


def native_motion(times, wheels, parents, travel, axle, *, max_omega=None, phase_error=0.):
    """Remove steering and suspension from last-drawn column-vector rotations.

    Axle points toward vehicle right in the neutral parent's coordinate frame.
    """
    wheels, parents = np.asarray(wheels,dtype=float), np.asarray(parents,dtype=float)
    axle = np.asarray(axle,dtype=float)
    if axle.shape != (3,):
        raise ValueError("Invalid native axle")
    for a in (wheels,parents):
        if (a.shape != (len(times),3,3) or not np.allclose(a @ a.transpose(0,2,1),np.eye(3),atol=1e-4)
                or np.any(np.linalg.det(a)<0)):
            raise ValueError("Invalid native rotation samples")
    relative = parents.transpose(0,2,1) @ wheels
    steps = relative[1:] @ relative[:-1].transpose(0,2,1)
    axis = _unit(axle)
    if not np.allclose(steps @ axis,axis,atol=1e-3):
        raise ValueError("Relative motion leaves the measured axle")
    skew = (steps-steps.transpose(0,2,1))[:,[2,0,1],[1,2,0]]
    angles = np.arctan2(-skew @ axis,np.trace(steps,axis1=1,axis2=2)-1)
    return _motion(times,angles,travel,1,max_omega,phase_error)
