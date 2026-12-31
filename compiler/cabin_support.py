"""Measure the offset between matching front cushions on unnamed cabin meshes.

Only transfer an already verified driver reference to an equally supported
passenger place. Model units are normalised by the axle track. A single seat,
the bench behind it, or a box at the expected marker is insufficient.
"""
from typing import NamedTuple
import numpy as np


class Support(NamedTuple):
    material: int | None
    centre: np.ndarray
    size: np.ndarray
    height: float | None  # upper contact surface for cushions, None for backs


def _top(triangles, centre, size):
    """Intersect the actual upholstery, independent of vertex density and winding."""
    a,b,c = triangles.transpose(1,0,2)
    u,v = b-a,c-a
    det = u[:,0]*v[:,1]-u[:,1]*v[:,0]
    valid = np.abs(det)>1.e-12
    if not valid.any():
        return None
    a,u,v,det = (p[valid] for p in (a,u,v,det))
    heights = []
    for dx,dy in ((0,0),(-.16,.11),(.16,.11),(-.16,-.11),(.16,-.11)):
        d = centre+[dx*size[0],dy*size[1],0]-a
        s = (d[:,0]*v[:,1]-d[:,1]*v[:,0])/det
        t = (u[:,0]*d[:,1]-u[:,1]*d[:,0])/det
        inside = (s>=-1.e-7)&(t>=-1.e-7)&(s+t<=1.+1.e-7)
        if inside.any():
            heights.append((a[:,2]+s*u[:,2]+t*v[:,2])[inside].max())
    if len(heights)>=4 and np.ptp(heights)<size[0]/3 and max(heights)>=centre[2]-size[2]/4:
        return float(np.median(heights))
    return None


class _Pad(NamedTuple):
    material: int | None
    centre: np.ndarray
    size: np.ndarray
    triangles: np.ndarray


def measure(vertices, indices, material):
    """Examine a connected island in the same oriented frame as the grip."""
    if len(indices)<24:
        return None
    points = vertices[indices]
    low,high = points.min(0),points.max(0)
    centre = ((low+high)*.5)[[0,2,1]]*[1,-1,1]
    size = (high-low)[[0,2,1]]
    x,y,z = centre
    width,length,height = size
    if not (.12<abs(x)<.39 and .06<width<.42 and -.16<z<.65):
        return None
    if width>.18 and height>max(.24,width,1.3*length) and .035<length<.34 and height<.72:
        return Support(material,centre,size,None)
    if .09<length<.47 and .01<height<.19 and height<length:
        return _Pad(material,centre,size,(points[:,[0,2,1]]*[1,-1,1]).reshape(-1,3,3))
    return None


def assemble(items):
    """Join separate inset patches only within a supporting cushion envelope."""
    if len(items)>128:
        return ()
    backs = [s for s in items if isinstance(s,Support)]
    pads = [s for s in items if isinstance(s,_Pad)]
    result = list(backs)
    for seat in pads:
        width,length,height = seat.size
        if width<=.18 or length<=.16 or height>=.62*min(width,length):
            continue
        top = _top(seat.triangles,seat.centre,seat.size)
        if top is None:
            # The central upholstery may be a second material split at a UV
            # seam. Do not bridge gaps without triangles beneath the sample.
            inset = [p.triangles for p in pads if p is not seat
                     and np.all(abs(p.centre-seat.centre)+p.size*.5<=seat.size*.51)]
            if inset:
                top = _top(np.vstack(inset),seat.centre,seat.size)
        if top is not None:
            result.append(Support(seat.material,seat.centre,seat.size,top))
    return tuple(result)


def _back(cushion, support):
    if support.height is not None:
        return False
    x,y,z = cushion.centre-support.centre
    width,length,height = cushion.size
    w,l,h = support.size
    return (abs(x)<width/4 and .55<w/width<1.6 and -.05*h < -z < h
            and .15*length<y<length and abs(y-length/2)<l*.75+length*.1
            and support.centre[2]+h/2 > cushion.height+height
            and support.centre[2]-h/2 < cushion.height+height/2)


def _partners(a,b):
    # Allow staggered rails, but require comparable surfaces across the aisle.
    return (a.material==b.material and a.centre[0]*b.centre[0]<0
            and abs(a.centre[0]+b.centre[0])<a.size[0]/4
            and abs(a.centre[1]-b.centre[1])<max(a.size[1],b.size[1])/2
            and abs(a.centre[2]-b.centre[2])<min(a.size[0],b.size[0])/4
            and np.all(abs(a.size-b.size)<np.maximum(a.size,b.size)*.25))


def other_place(supports, frame, root):
    """Return a measured neighbour in fitted vehicle space, or None on ambiguity."""
    if not supports or len(supports)>128:
        return None
    # Inverse of the track normalisation followed by the same scene placement
    # as the driver, including a nonuniform wheelbase or vertical fit.
    origin,track,placement = frame
    def fitted(c):
        return (placement@np.r_[origin+track*np.array([c.centre[0],c.height,-c.centre[1]]),1.])[:3]

    x_scale,y_scale,z_scale = np.linalg.norm(placement[:3,:3],axis=0)*track
    scale = np.array([x_scale,z_scale,y_scale])
    rows = [(c,[s for s in supports if _back(c,s)]) for c in supports if c.height is not None]
    choices = []
    for driver,backs in rows:
        at = fitted(driver)
        difference = (root-at)/scale
        if not backs or np.any(abs(difference)>driver.size*[.33,.51,1.25]):
            continue
        for passenger,other in rows:
            if not _partners(driver,passenger) or not any(_partners(a,b) for a in backs for b in other):
                continue
            target = fitted(passenger)
            # Retain the proven fore/aft and vertical relation to the cushion.
            # Lateral centring comes from the opposite seat itself.
            target[1:] += root[1:]-at[1:]
            choices.append((driver.size[0]*driver.size[1],target,at,fitted(passenger)))
    if not choices or np.any(np.ptp([row[1] for row in choices],axis=0)>scale*.035):
        return None
    _,target,at,opposite = max(choices,key=lambda row:row[0])
    return target,dict(driverSurface=at.tolist(),passengerSurface=opposite.tolist())
