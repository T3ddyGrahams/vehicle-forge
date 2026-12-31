"""Identify anonymous front covers and glazed liftgates on segmented bodies.

Called only after independent door skins, liners and window openings have
confirmed that the model really is split. All distances are fractions of
the source envelope, before or after fitting the vehicle.
"""
import numpy as np


def _central(box):
    a,b = box
    return .41 < b[0]-a[0] < .94 and abs(a[0]+b[0]) < .055


def _front(box, pane):
    if not _central(box):
        return False
    a,b = box
    _,length,height = b-a
    # A bumper, apron or a small grille cannot span the space from the
    # lower windscreen to the nose while still being a shallow top cover.
    return (.09 < a[1] < .33 and .34 < b[1] and .125 < length < .355
            and .30 < a[2] and .48 < b[2] < .86 and height < .30
            and abs(a[1]-pane[1,1]) < .10 and abs(b[2]-pane[0,2]) < .21)


def _rear(coats, pane, islands):
    """Require a panel under the glass, a matching liner and a header.

    A saloon rear window is ahead of its deck. A bumper with an insert
    does not establish an opening. A header must overlap the top edge of
    the pane, and the painted lower panel must meet its lower edge.
    """
    if not _central(pane):
        return
    lo,hi = pane
    if lo[1] > -.375 or hi[2] < .70 or hi[2]-lo[2] < .10:
        return
    lower, upper = [],[]
    for key,box in coats.items():
        a,b = box
        if not _central(box) or np.max(np.abs(box[:,0]-pane[:,0])) > .06:
            continue
        if (a[1] < -.40 and abs(a[1]-lo[1]) < .06 and b[1] < -.29
                and .22 < a[2] < lo[2]-.10 and abs(b[2]-lo[2]) < .085):
            lower.append(key)
        if (a[1] < hi[1] < b[1] and b[1] < -.18 and b[1]-a[1] < .16
                and abs(a[2]-hi[2]) < .08 and b[2] > hi[2]):
            upper.append(key)
    if len(lower)!=1 or len(upper)!=1 or lower==upper:
        return
    bottom,top = lower[0],upper[0]
    back = coats[bottom]
    # The outer panel may have a slit between the trim and the metal.
    # Require the matching inner face of its largest lower section.
    seam = [p for p in islands if p.key[:2]==bottom and _central(p.box)]
    if not seam:
        return
    seam = min(seam,key=lambda p:p.box[0,2])
    if not any(p.material=="interior" and np.max(np.abs(p.box-seam.box))<.025
               for p in islands):
        return
    panel = np.array([back[0],coats[top][1]])
    panel[:,0] = [min(back[0,0],lo[0]),max(back[1,0],hi[0])]
    def inside(p):
        if p.key[:2] in (top,bottom):
            return True
        a,b = p.box
        # The seals, rear defroster and centre brake light follow the
        # frame. Fenders, roof, side lights and cross-body bars do not.
        if (a < panel[0]-.008).any() or (b > panel[1]+.008).any():
            return False
        if b[2]<lo[2] and b[1]>back[1,1]+.012:
            return False
        return True
    return [p for p in islands if inside(p)]


def covers(resolved, coats, panes, islands):
    result = {}
    if "hood" not in resolved and "windscreen" in panes and _central(panes["windscreen"]):
        hoods = [k for k,box in coats.items() if _front(box,panes["windscreen"])]
        if len(hoods)==1:
            pieces = [p for p in islands if p.key[:2]==hoods[0]]
            if pieces:
                result["hood"] = pieces
    if "trunk" not in resolved and "windscreen_r" in panes:
        tail = _rear(coats,panes["windscreen_r"],islands)
        if tail:
            result["trunk"] = tail
    return result
