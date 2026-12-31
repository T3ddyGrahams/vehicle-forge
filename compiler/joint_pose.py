"""Translate named native skeleton targets using validated resource pointers."""
import struct
import numpy as np

def translate(fragment, bones, positions, *, allow_child=None):
    if not positions:
        return
    v, ptr = fragment.v, fragment.ptr
    sk = ptr(fragment.draw+24)
    descriptors, inverse, local = (ptr(sk+field) for field in (40,48,56))
    if len(bones) != struct.unpack_from("<H",v,sk+108)[0]:
        raise ValueError("Skeleton count mismatch")
    world = ptr(ptr(160)+32) if struct.unpack_from("<Q",v,160)[0] else None
    pending = {}

    def shift(at, expected, delta):
        old = np.asarray(struct.unpack_from("<3f",v,at))
        if at in pending or not np.allclose(old,expected,rtol=0,atol=3e-6):
            raise ValueError("Incompatible joint pose table")
        pending[at] = old+delta

    def matrix(bone):
        return np.asarray(bone["bind_matrix"]).reshape(4,4)

    offsets = {}
    for b in bones:
        i, parent, name = b["index"], b["parent"], b["name"]
        if name in positions:
            if parent is None or (parent in offsets and (
                    allow_child is None or not allow_child(bones[parent]["name"], name))):
                raise ValueError("Unsupported target joint hierarchy")
            delta = positions[name] - np.asarray(b["pivot"])
            # Targets are absolute. A targeted child already inherits its parent's shift.
            local_delta = (delta - offsets.get(parent, 0)) @ np.linalg.inv(matrix(bones[parent])[:3,:3])
            shift(descriptors+80*i+16,b["translation"],local_delta)
            shift(local+64*i+48,b["translation"],local_delta)
        elif parent in offsets:
            if allow_child is None or not allow_child(bones[parent]["name"],name):
                raise ValueError(f"Unexpected child of target joint: {name}")
            delta = offsets[parent]
        else:
            continue
        offsets[i] = delta
        inv = np.linalg.inv(matrix(b))
        shift(inverse+64*i+48,inv[3,:3],-delta @ inv[:3,:3])
        if world is not None:
            shift(world+48*i+16,b["pivot"],delta)
    if set(positions)-{bones[i]["name"] for i in offsets}:
        raise ValueError("Missing target joint")
    for at, xyz in pending.items():
        struct.pack_into("<3f",v,at,*xyz)


def rotation_quaternion(row):
    """Native row-vector rigid transform to XYZW quaternion."""
    m=np.asarray(row,dtype=float).T
    if m.shape!=(3,3) or not np.allclose(m@m.T,np.eye(3),atol=2e-5) or not np.isclose(np.linalg.det(m),1.,atol=2e-5):
        raise ValueError("Invalid rigid joint orientation")
    # Eigenvector of the symmetric quaternion matrix avoids singular cases at 180 degrees.
    a,b,c=m[0];d,e,f=m[1];g,h,i=m[2]
    k=np.array([[a-e-i,b+d,c+g,h-f],[b+d,e-a-i,f+h,c-g],[c+g,f+h,i-a-e,d-b],[h-f,c-g,d-b,a+e+i]])
    _,vectors=np.linalg.eigh(k)
    q=vectors[:,-1];return q if q[3]>=0 else -q


def rotate_leaf(fragment,bones,name,rotation):
    """Replace a verified rigid leaf orientation, retaining its current translation."""
    from vehicle_scene import affine
    f=fragment;v=f.v;ptr=f.ptr;sk=ptr(f.draw+24)
    descriptors,inverse,local=(ptr(sk+field) for field in (40,48,56))
    world=ptr(ptr(160)+32) if struct.unpack_from("<Q",v,160)[0] else None
    bone,=(b for b in bones if b["name"]==name)
    i=bone["index"]
    if bone["parent"] is None or any(b["parent"]==i for b in bones):raise ValueError("Unsupported animated joint hierarchy")
    def matrix(at):
        m=np.eye(4);m[:,:3]=np.array([struct.unpack_from("<3f",v,at+16*j) for j in range(4)]);return m
    # The column or seat rail may have already been translated with its
    # children. Reconstruct the parent from the current inverse bind.
    parent=np.linalg.inv(matrix(inverse+64*bone["parent"]))
    old=matrix(local+64*i);oldbind=old@parent
    q=struct.unpack_from("<4f",v,descriptors+80*i)
    if not np.allclose(np.asarray(affine({"rotation":q}))[:3,:3].T,old[:3,:3],atol=3e-5):
        raise ValueError("Inconsistent native joint quaternion")
    if not np.allclose(matrix(inverse+64*i),np.linalg.inv(oldbind),atol=3e-5):
        raise ValueError("Inconsistent native inverse bind")
    target=np.asarray(rotation,dtype=float)
    worldq=rotation_quaternion(target)
    new=old.copy();new[:3,:3]=target@np.linalg.inv(parent[:3,:3]);localq=rotation_quaternion(new[:3,:3]);inv=np.linalg.inv(new@parent)
    if world is not None:
        q=struct.unpack_from("<4f",v,world+48*i+32)
        if not np.allclose(np.asarray(affine({"rotation":q}))[:3,:3].T,oldbind[:3,:3],atol=3e-5):raise ValueError("Inconsistent native world quaternion")
        struct.pack_into("<4f",v,world+48*i+32,*worldq)
    struct.pack_into("<4f",v,descriptors+80*i,*localq)
    for j in range(3):struct.pack_into("<3f",v,local+64*i+16*j,*new[j,:3])
    for j in range(4):struct.pack_into("<3f",v,inverse+64*i+16*j,*inv[j,:3])
