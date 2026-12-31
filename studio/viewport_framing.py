"""Camera fit in normalized scene space. No dependency on an import format or profile."""
import numpy as np


def projection_extents(parts,yaw,pitch,perspective):
    """Fit the rendered vertices after perspective division, not a rotated bounding box."""
    sy,sp=np.sin(np.radians([yaw,pitch])).astype("f")
    cy,cp=np.cos(np.radians([yaw,pitch])).astype("f")
    matrix=np.asarray([[cy,0,sy],[sp*sy,cp,-sp*cy],[-cp*sy,sp,cp*cy]],dtype="f")
    # Keep temporary storage bounded on high-detail scans. A small support
    # set per draw is sufficient for the final framing after translation.
    bounds=[]
    for _,_,vertices,_,indices in parts:
        if not len(indices):continue
        for start in range(0,len(indices),131072):
            xyz=vertices[indices[start:start+131072].reshape(-1)]
            eye=np.einsum("ij,...j->i...",matrix,xyz)
            x,y,z=eye
            k=6./np.maximum(6.-z,.01) if perspective else np.ones_like(z)
            ids=[]
            for d in (x,y):
                for offset in (-.35,0.,.35):
                    screen=(d+offset)*k
                    ids.extend((screen.argmin(),screen.argmax()))
            bounds.append(np.stack((x[ids],y[ids],k[ids])))
    if not bounds:return None
    x,y,k=np.concatenate(bounds,axis=1).astype("d")
    if not np.all(np.isfinite((x,y,k))):return None
    pan=[]
    radii=[]
    for projected in (x,y):
        offset=0.
        for _ in range(5):
            axis=(projected+offset)*k
            a,b=axis.argmin(),axis.argmax()
            delta=(axis[a]+axis[b])/(k[a]+k[b])
            offset-=delta
            if abs(delta)<1.e-6:break
        pan.append(offset)
        radii.append(float(np.max(np.abs((projected+offset)*k))))
    return tuple(pan),tuple(radii)


def fit_zoom(extents,width,height):
    # Leave space for the scene controls even when the inspector has been widened.
    aspect=max(1,width)/max(1,height)
    height_budget=max(.52,min(.83,1.-132./max(1,height)))
    x,y=extents
    vertical=max(.001,x/(.93*aspect),y/height_budget)
    return min(9.,max(.4,max(1.16,1.9/aspect)/vertical))
