"""Translate identified rigid lamp assemblies, with optional native headlamp aim."""
import struct
import numpy as np


def targets(placement, lamps, regions, mapping, overrides, owners_out=None):
    # Detection already applies node hierarchy and vehicle orientation.
    found = {}
    owners = {}
    for key, lamp in lamps.items():
        node, primitive, _ = map(int, key.split(":"))
        joint = mapping.get((node, primitive), {}).get(regions[key][0])
        if not joint:
            continue
        name = joint.removesuffix("_glass")
        if name in found and joint != name:
            continue
        point = np.asarray(overrides.get(key, lamp["position"]), dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all():
            raise ValueError(f"Invalid light XYZ for {key}")
        x, y, z, _ = placement @ np.r_[point, 1.]
        xyz = np.array([x, -z, y])
        if not np.isfinite(xyz).all():
            raise ValueError("Invalid fitted light position")
        if key in overrides:
            original = placement @ np.r_[lamp["position"], 1.]
            if np.linalg.norm(xyz - original[[0,2,1]]*[1,-1,1]) > .5:
                raise ValueError(f"Manual lamp offset exceeds 0.5 m from detected group {key}")
        if name in owners and joint == owners[name][1]:
            raise ValueError(f"Ambiguous lamp target for {joint}")
        owners[name] = (key, joint)
        found[name] = xyz
    unused = set(overrides) - {key for key, _ in owners.values()}
    if unused:
        print("Warning: no unique lamp anchor for manual XYZ:", ", ".join(sorted(unused)), flush=True)
    if owners_out is not None:
        owners_out.update({name:key for name,(key,_) in owners.items()})
    return found


def shared_beam_targets(positions, lamps, bones):
    """Use a unique combined optical assembly when there is no separate high beam."""
    from collections import Counter
    from vehicle_lighting import joint_name
    names = Counter(b["name"] for b in bones)
    candidates = Counter(joint_name(lamp) for lamp in lamps.values())
    result = dict(positions)
    for side in ("l", "r"):
        low, high = "headlight_"+side, "headlight_hi_"+side
        if (low in positions and high not in positions and names[high] == 1
                and candidates[low] == 1 and not candidates[high]):
            result[high] = positions[low].copy()
    return result


def translate(fragment, bones, positions):
    from joint_pose import translate as translate_joints
    # A front indicator can share its parent with the headlamp cover while
    # retaining its own absolute placement. Do not infer this for unknown parts.
    def lamp_child(parent, child):
        return child == parent + "_glass" or (
            parent.startswith("headlight_") and child in positions and
            child == "indicator_" + parent.rsplit("_", 1)[-1] + "f"
        )
    translate_joints(fragment, bones, positions, allow_child=lamp_child)


def verify_lamp_pose(fragment, bones, positions, owners, aims):
    """Read back native joint frames. This does not measure rendered beam output."""
    from native_preflight import verify_pose
    from vehicle_scene import affine
    if not positions:
        return {}
    f = fragment
    sk = f.ptr(f.draw + 24)
    descriptors = f.ptr(sk + 40)
    count, = struct.unpack_from("<H", f.v, sk + 108)
    if count != len(bones):
        raise ValueError("Lamp skeleton differs from the donor")
    parents = [struct.unpack_from("<H", f.v, descriptors + 80*i + 70)[0] for i in range(count)]
    local, inverse = (np.frombuffer(f.v, "<f4", count*16, f.ptr(sk + field)).reshape(count,4,4)[:,:,:3]
                      for field in (56,48))
    world = verify_pose(parents, local, inverse)
    cache = f.ptr(f.ptr(160)+32) if struct.unpack_from("<Q",f.v,160)[0] else None
    result = {}
    for bone in bones:
        name, i = bone["name"], bone["index"]
        if name not in positions:
            continue
        if parents[i] != bone["parent"] or not np.allclose(world[i,3,:3], positions[name], atol=2e-5):
            raise ValueError(f"{name}: compiled lamp placement differs from the target")
        key = owners[name]
        entry = result[name] = dict(owner=key, position=world[i,3,:3].tolist())
        if name.startswith("headlight_"):
            entry["forward"] = world[i,1,:3].tolist()
            if key in aims and not np.allclose(world[i,:3,:3],beam_rotation(*aims[key])[0],atol=2e-5):
                raise ValueError(f"{name}: compiled lamp direction differs from the target")
        if aims:
            offset = descriptors+80*i
            def pose(at):
                q = struct.unpack_from("<4f",f.v,at)
                return np.asarray(affine({"rotation":q}))[:3,:3].T
            if (not np.allclose(pose(offset), local[i,:3], atol=2e-5) or
                    not np.allclose(struct.unpack_from("<3f",f.v,offset+16), local[i,3], atol=2e-5)):
                raise ValueError(f"{name}: lamp descriptor differs from the local bind")
            if cache is not None:
                at = cache + 48*i
                if (not np.allclose(pose(at+32), world[i,:3,:3], atol=2e-5) or
                        not np.allclose(struct.unpack_from("<3f",f.v,at+16), world[i,3,:3], atol=2e-5)):
                    raise ValueError(f"{name}: lamp cache differs from the world bind")
    return result


def beam_rotation(yaw, pitch):
    """Studio +yaw aims right, native row vectors face +Y with Z up."""
    angles = np.asarray([yaw,pitch],dtype=float)
    if angles.shape != (2,) or not np.isfinite(angles).all() or abs(pitch)>90:
        raise ValueError("Invalid headlamp direction. Use a pitch within ±90 degrees.")
    z,x = np.radians([-yaw,pitch])
    c,s = np.cos(z),np.sin(z)
    u,v = np.cos(x),np.sin(x)
    matrix = np.array([[c,s,0],[-s*u,c*u,v],[s*v,-c*v,u]])
    cz,cx = np.cos([z/2,x/2])
    sz,sx = np.sin([z/2,x/2])
    return matrix,(cz*sx,sz*sx,sz*cx,cz*cx)


def aim_headlights(fragment, bones, positions, owners, overrides):
    if not overrides:
        return
    f = fragment
    sk = f.ptr(f.draw+24)
    descriptors,inverse,local = (f.ptr(sk+field) for field in (40,48,56))
    world = f.ptr(f.ptr(160)+32) if struct.unpack_from("<Q",f.v,160)[0] else None
    used = set()
    for b in bones:
        name = b["name"]
        if name not in positions or not name.startswith("headlight_"):
            continue
        key = owners.get(name)
        if key is None and name.startswith("headlight_hi_"):
            key = owners.get(name.replace("_hi_", "_"))
        if key not in overrides:
            continue
        used.add(key)
        angles = overrides[key]
        if not isinstance(angles,list) or len(angles)!=2 or not all(isinstance(a,(int,float)) for a in angles):
            raise ValueError(f"Invalid headlamp angles for {key}")
        rotation,quat = beam_rotation(*angles)
        i = b["index"]
        assembly = [b]+[c for c in bones if c["parent"]==i]
        # Only the verified neutral rigid joint and its glass child are supported.
        for child in assembly:
            j = child["index"]
            mat = np.asarray(child["bind_matrix"]).reshape(4,4).copy()
            base = local+64*j
            basis = np.array([struct.unpack_from("<3f",f.v,base+16*k) for k in range(3)])
            if not (np.allclose(basis,np.eye(3),atol=1e-5) and
                    np.allclose(mat[:3,:3],np.eye(3),atol=1e-5) and
                    np.allclose(struct.unpack_from("<4f",f.v,descriptors+80*j),[0,0,0,1],atol=1e-5)):
                raise ValueError(f"Unsupported rotated lamp bind pose for {name}. Disable manual headlamp aim.")
            if j != i and child["name"] in positions:
                # The child has its own absolute target. Translate already put
                # its inverse bind and its entire subtree in the right place.
                # Counter-rotate its local pose to keep both there when the
                # parent turns. Preserve the native tags in the fourth column.
                from joint_pose import rotation_quaternion
                offset = (np.asarray(positions[child["name"]]) - positions[name]) @ rotation.T
                struct.pack_into("<4f", f.v, descriptors+80*j, *rotation_quaternion(rotation.T))
                struct.pack_into("<3f", f.v, descriptors+80*j+16, *offset)
                for k, row in enumerate(rotation.T):
                    struct.pack_into("<3f", f.v, base+16*k, *row)
                struct.pack_into("<3f", f.v, base+48, *offset)
                continue
            mat[3,:3] = (mat[3,:3]-b["pivot"]) @ rotation + positions[name]
            mat[:3,:3] = rotation
            inv = np.linalg.inv(mat)
            for k in range(4):
                struct.pack_into("<3f",f.v,inverse+64*j+16*k,*inv[k,:3])
            if world is not None:
                at = world+48*j
                if not np.allclose(struct.unpack_from("<4f",f.v,at+32),[0,0,0,1],atol=1e-5):
                    raise ValueError(f"Unexpected world orientation for {name}")
                struct.pack_into("<3f",f.v,at+16,*mat[3,:3])
                struct.pack_into("<4f",f.v,at+32,*quat)
        struct.pack_into("<4f",f.v,descriptors+80*i,*quat)
        for k in range(3):
            struct.pack_into("<3f",f.v,local+64*i+16*k,*rotation[k])
    for key in sorted(set(overrides)-used):
        print(f"Warning: {key} has no unique headlamp binding. Check Lighting assignments.",flush=True)
