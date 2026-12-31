"""Preview-only mechanics in native metres, separated from project bindings."""
from copy import copy
from dataclasses import dataclass, replace
import math

import numpy as np

from donor_overlays import ADJUST, GRID, NATIVE, SUBJECT, box, opening_axis, rotation
from occupant_fit import AXES


@dataclass(frozen=True)
class Travel:
    pivot: tuple
    axis: int
    direction: int
    minimum: int
    maximum: int
    mechanism: str = "hinge"

    @property
    def sliding(self):
        return self.mechanism == "slide"

    @property
    def units(self):
        return " cm" if self.sliding else "°"

    def __post_init__(self):
        if (self.axis not in (0, 1, 2) or self.direction not in (-1, 1)
                or len(self.pivot) != 3 or not all(map(math.isfinite, self.pivot))
                or not 0 <= self.minimum < self.maximum <= (300 if self.sliding else 180)):
            raise ValueError("Check the pivot and travel limits.")

    @classmethod
    def fitted(cls, role, pivot):
        axis, sign = opening_axis(role)
        limits = ADJUST["doors" if role.startswith("door") else "lids"]
        return cls(tuple(pivot), axis, int(sign), *limits[:2])

    def example(self, role, mechanism, bounds):
        """Inspection paths, never inferred native mechanisms or native angles."""
        low, high = bounds
        axis, sign = opening_axis(role)
        if mechanism == "slide":
            length = min(300, max(1, round(100 * (high[1] - low[1]))))
            return replace(self, mechanism=mechanism, axis=1, direction=-1, minimum=0, maximum=length)
        if not role.startswith("door") and mechanism == "reverse":
            pivot = (self.pivot[0], high[1] if role == "hood" else low[1], high[2])
            return replace(self, mechanism=mechanism, pivot=pivot, axis=axis, direction=-int(sign))
        if role.startswith("door") and mechanism == "gull":
            pivot = ((low[0] + high[0]) * .5, self.pivot[1], high[2])
            return replace(self, mechanism=mechanism, pivot=pivot, axis=1, direction=-int(sign))
        if role.startswith("door") and mechanism == "scissor":
            return replace(self, mechanism=mechanism, axis=0, direction=-1)
        if mechanism != "hinge":
            raise ValueError("This path is unavailable for the selected panel.")
        return self


class Space:
    """Map points and lengths through the fit. Do not stretch rotations."""
    def __init__(self, scene, placement, orientation):
        low, high = scene.frame
        self.scale = 3.1 / max(max(high - low), 1.e-8)
        self.origin = -(low + high) * .5 * self.scale
        self.closed = box((low, high)) * self.scale + self.origin
        self.axes = AXES
        self.linear = AXES.T * self.scale
        if not scene.parts.fitted:
            fit = placement @ orientation
            inverse = np.linalg.inv(fit[:3, :3])
            self.origin -= inverse @ fit[:3, 3] * self.scale
            self.linear = inverse @ self.linear
            self.axes = AXES @ orientation[:3, :3]
        self.native = np.linalg.inv(self.linear)

    def point(self, xyz):
        return np.asarray(xyz) @ self.linear.T + self.origin

    def bounds(self, groups):
        low, high = np.full(3, np.inf), np.full(3, -np.inf)
        for _, _, vertices, _ in groups:
            xyz = (vertices - self.origin) @ self.native.T
            low = np.minimum(low, xyz.min(axis=0))
            high = np.maximum(high, xyz.max(axis=0))
        return low, high

    def motion(self, travel, value):
        axis, amount = travel.axis, value * travel.direction
        if travel.sliding:
            return np.eye(3), self.linear[:, axis] * (.01 * amount)
        turn = rotation(axis, math.radians(amount))
        # The comparison helper covers X and Z. Cycle XYZ for the long axis.
        if axis == 1:
            turn = np.roll(turn, (1, 1), axis=(0, 1))
        return self.axes.T @ turn @ self.axes, np.zeros(3)


def frame_travel(view, pose):
    """Fit the entire motion once. Manual orbit, zoom and pan always win."""
    if getattr(view, "_frame_shape", None) is None and not getattr(view, "_frame_pending", False):
        return None
    from viewport_framing import projection_extents
    points = [] if pose.isolated else [pose.space.closed]
    for role, travel in pose.travel.items():
        if pose.isolated and role != pose.isolated:
            continue
        pivot = pose.hinges[role]
        corners = pose.space.point(box(pose.bounds[role])) - pivot
        steps = 1 if travel.sliding else math.ceil(travel.maximum/12)
        for value in np.linspace(0, travel.maximum, steps + 1):
            turn, shift = pose.space.motion(travel, value)
            points.append(corners @ turn.T + shift + pivot)
    vertices = np.vstack(points).astype("f")
    scene = [(None, None, vertices, None, np.arange(len(vertices)))]
    fit = projection_extents(scene, view.yaw, view.pitch, getattr(view, "perspective", False))
    if fit is None:
        return None
    view.pan[:] = fit[0]
    view._frame_shape = fit[1]
    view._frame_size = None
    view._frame_pending = False
    return fit[1]


def isolated_parts(parts, groups):
    """Filter complete triangles without re-numbering draws, vertices or material slots.

    Keep the editor's visibility, selection, original index arrays and document intact.
    Material overlays and hit tests still use the same source vertex IDs.
    """
    selected = {k: ids for k, ids, _, _ in groups}
    visible = {}
    filtered = copy(parts)
    # No wheel is attached to a moving leaf. Exclude its tyre contact shadow too.
    filtered.wheels = [None] * len(parts)
    filtered.wheel_instances = {}
    for i, (mesh, slot, v, n, ix) in enumerate(parts):
        ids = selected.get(i)
        if ids is None:
            triangles = ix[:0]
        elif isinstance(ids, slice):
            triangles = ix
        else:
            keep = np.zeros(len(v), dtype=bool)
            keep[ids] = True
            tri = ix.reshape(-1, 3)
            triangles = tri[keep[tri].all(axis=1)].ravel()
        if triangles.size:
            visible[i] = ids if isinstance(ids, slice) else np.unique(triangles)
        else:
            # One zero-area face keeps GL offsets unique for cached overlays.
            triangles = np.zeros(3, dtype=ix.dtype)
        filtered[i] = mesh, slot, v, n, triangles
    if not visible:
        raise ValueError("No complete triangles for this component at the current detail level.")
    return filtered, visible


def guides(space, travel, value, contacts, show_pivot):
    """Draw a short hinge, its direction of travel and actual fitted target boxes."""
    pivot = space.point(travel.pivot)
    turn, shift = space.motion(travel, value)
    lines = []
    if show_pivot:
        axis = travel.axis
        length = .15 * space.scale
        normal = space.axes[axis]
        if travel.sliding:
            start = pivot + space.motion(travel, travel.minimum)[1]
            end = pivot + space.motion(travel, travel.maximum)[1]
            lines.append((NATIVE, start, end))
            point = pivot + shift
            tip = end - travel.direction * normal * min(length * .4, np.linalg.norm(end - start) * .35)
            side = space.axes[(axis+1) % 3] * np.linalg.norm(end - tip) * .5
            lines.extend([(NATIVE, end, tip - side), (NATIVE, end, tip + side)])
        else:
            point = pivot
            lines.append((NATIVE, point - length*normal, point + length*normal))
            spoke = space.axes[(axis+1) % 3] * length
            arc = [pivot + space.motion(travel, degree)[0] @ spoke
                   for degree in np.linspace(travel.minimum, travel.maximum, 25)]
            lines.extend((NATIVE, a, b) for a, b in zip(arc, arc[1:]))
            lines.extend([(NATIVE, pivot, arc[0]), (NATIVE, pivot, arc[-1]),
                          (SUBJECT, pivot, pivot + turn @ spoke)])
        for tangent in space.axes:
            lines.append((SUBJECT, point - .21*length*tangent, point + .21*length*tangent))
    for target in contacts:
        vertices = (space.point(box(target)) - pivot) @ turn.T + pivot + shift
        for i, vertex in enumerate(vertices):
            for bit in (1, 2, 4):
                if not i & bit:
                    lines.append((GRID, vertex, vertices[i | bit]))
    return lines
