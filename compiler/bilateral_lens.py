"""Source-space fitting for a single uninterrupted rear running-light strip."""
import numpy as np


def _cross(a, b):
    return a[...,0]*b[...,1] - a[...,1]*b[...,0]


def _half_center(tri, twice_area, middle):
    """Integrate the projected area on the left without altering the mesh.

    A crossing triangle consists of a triangular tip and a quadrilateral.
    Integrate the tip directly and subtract it for a left quadrilateral.
    Sorting makes the result independent of winding and tessellation.
    """
    x = tri[:,:,0]
    inside = (x[:,1] < middle) | (x[:,2] <= middle)
    total = twice_area[inside].sum()
    moment = twice_area[inside] @ tri[inside,:,:2].mean(axis=1)
    crossing = (x[:,0] < middle) & (x[:,2] > middle)
    if crossing.any():
        q = tri[crossing,:,:2].copy()
        subtract = inside[crossing]
        q[subtract] = q[subtract,::-1]
        tip = q[:,0]
        edges = q[:,1:] - tip[:,None,:]
        fraction = (middle - tip[:,0,None]) / edges[:,:,0]
        area = twice_area[crossing] * fraction.prod(axis=1)
        area[subtract] *= -1
        total += area.sum()
        moment += area @ (tip + (edges * fraction[:,:,None]).sum(axis=1)/3.)
    return total, moment


def bilateral_tail(faces, triangles, bounds):
    """Return one point *on the lens* per half, or no inferred pair."""
    if bounds is None or len(bounds)!=2 or not len(faces):
        return None
    low,high = np.asarray(bounds,float)
    if (low.shape!=(3,) or not np.isfinite([low,high]).all() or np.any(low>=high)
            or not np.isfinite(triangles).all()):
        return None
    lo,hi = triangles.min(axis=(0,1)),triangles.max(axis=(0,1))
    width,height,depth = hi-lo
    mid = (low[0]+high[0])*.5
    # Small centre markers, isolated side lamps and upright housings are
    # not cross-car strips. Use source proportions, never physical units.
    if (width < .35*(high[0]-low[0]) or height > .2*width or depth > .35*width
            or abs((lo[0]+hi[0])*.5-mid) > .05*width
            or lo[2] < low[2]+.7*(high[2]-low[2])):
        return None
    from vehicle_lighting import islands
    if len(islands(faces))!=1:
        return None
    tri = triangles[np.arange(len(triangles))[:,None], np.argsort(triangles[:,:,0],axis=1)]
    a,b,c = tri.transpose(1,0,2)
    det = _cross(b-a,c-a)
    area = np.abs(det)
    total = area.sum()
    if total<=0:
        return None
    left, moment = _half_center(tri,area,mid)
    if not .4*total<=left<=.6*total:
        return None
    centers = (moment/left, (area @ tri[:,:,:2].mean(axis=1)-moment)/(total-left))
    pair = {}
    for name,xy in zip(("taillight_l","taillight_r"),centers):
        # Exclude open spaces between LEDs and holes in a curved strip.
        # Convert the centroid back to depth through an actual source face.
        valid = area > 0
        u = np.divide(_cross(xy-a[:,:2],c-a),det,out=np.zeros_like(det),where=valid)
        v = np.divide(_cross(b-a,xy-a[:,:2]),det,out=np.zeros_like(det),where=valid)
        hit = valid & (u>=-1.e-7) & (v>=-1.e-7) & (u+v<=1.0000001)
        if not hit.any():
            return None
        z = a[:,2]+u*(b[:,2]-a[:,2])+v*(c[:,2]-a[:,2])
        pair[name] = [float(xy[0]),float(xy[1]),float(z[hit].max())]
    return pair
