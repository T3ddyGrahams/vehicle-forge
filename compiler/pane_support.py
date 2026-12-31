"""Fit independent damage cells to the imported sheet and both contact skins.

Only the face touched by outlying samples may extend. Retain the native
topology, dependent attachments, shared body and any solver-backed blocks.
The result must be shared between every drawable and its collision records.
"""
from collections import defaultdict
from typing import NamedTuple

import numpy as np

from deformation_lattice import Lattice, NONE, SCALE
from panels import read_groups, word
from physics_pose import _span, _mesh, _physical_parts


def _regular(corners):
    """Certify a consistent nonzero Jacobian throughout each trilinear cell."""
    # The determinant is at most quadratic in each coordinate. Its Bernstein
    # coefficients bound it over the whole cube, including between corners.
    xyz = corners.reshape(-1, 2, 2, 2, 3)
    weights = np.array([[1., 0.], [.5, .5], [0., 1.]])
    deriv = np.array([[-1., 1.]])
    vectors = []
    for axis in range(3):
        factors = [weights]*3
        factors[axis] = deriv
        vectors.append(np.einsum("ui,vj,wk,nijkd->nuvwd", *factors, xyz))
    det = np.sum(vectors[0] * np.cross(vectors[1], vectors[2]), axis=-1)
    for axis in range(1, 4):
        grid = np.moveaxis(det, axis, 0)
        grid[1] = 2.*grid[1] - .5*(grid[0]+grid[2])
    return det.min(axis=(1, 2, 3)), det.max(axis=(1, 2, 3))


def _face(grid, region, rows):
    """Only one unambiguous exterior side of a one-cell-thick layer may grow."""
    cells = grid.indices[grid.owner == region]
    axes = []
    for col, bit in enumerate((4, 2, 1), 1):
        if (rows[:, col] == 0).all():
            side = np.flatnonzero((np.arange(8) & bit) == 0)
        elif (rows[:, col] == SCALE).all():
            side = np.flatnonzero(np.arange(8) & bit)
        else:
            continue
        pairs = np.stack((cells[:, side], cells[:, side ^ bit]), axis=-1).reshape(-1, 2)
        pairs = np.unique(pairs, axis=0)
        if len(np.unique(pairs)) != pairs.size:
            continue
        active = grid.indices[np.unique(rows[:, 0])]
        ends = np.unique(active[:, side])
        outer, inner = pairs[np.isin(pairs[:, 0], ends)].T
        axes.append((col, outer, inner))
    if len(axes) == 1:
        return axes[0]


def _error(grid, region, xyz):
    return np.linalg.norm(grid.decode(grid.project(region, xyz)) - xyz, axis=1)


def _fit(grid, region, xyz):
    block = grid.blocks[region]
    other = int(block[10])
    if not len(xyz) or not 0 < other < len(grid.blocks) or other == region or other not in grid.changed:
        return
    peer = grid.blocks[other]
    if (block[6] == NONE or peer[10] != region or peer[6] != block[6] or block[7] or peer[7]
            or block[8] != NONE or peer[8] != NONE):
        return
    first, second = _span(block), _span(peer)
    cells = grid.indices[grid.owner == region]
    if (not np.array_equal(grid.points[first], grid.points[second])
            or not np.array_equal(cells-first.start, grid.indices[grid.owner == other]-second.start)):
        return

    rows = grid.project(region, xyz)
    errors = np.linalg.norm(grid.decode(rows) - xyz, axis=1)
    if errors.max(initial=0.) <= .001:
        return
    missing = errors > .0001
    face = _face(grid, region, rows[missing])
    if face is None:
        return
    axis, outer, inner = face
    span = grid.points[outer] - grid.points[inner]

    def enlarged(scale):
        points = grid.points.copy()
        points[outer] = (points[outer] + scale*span).astype("<f4")
        points[second] = points[first]
        return Lattice(grid.blocks, points, grid.indices)

    # In each observed cell, moving the four ends by the same fraction
    # extends one trilinear coordinate exactly. Invert once at the limit to
    # recover the smallest common extension, with two quantization steps.
    limit = 1./3.
    probe = enlarged(limit)
    bounds = probe.project(region, xyz[missing])
    if (not np.isin(bounds[:, 0], rows[missing, 0]).all()
            or np.max(np.linalg.norm(probe.decode(bounds) - xyz[missing], axis=1)) > .0001):
        return
    t = bounds[:, axis] / SCALE
    if rows[missing, axis][0] == 0:
        t = 1. - t
    growth = (1.+limit)*(float(t.max()) + 2./SCALE) - 1.
    displacement = growth*np.linalg.norm(span, axis=1).max()
    if not 0. < growth <= limit or displacement > .1:
        return

    candidate = enlarged(growth)
    lo, hi = _regular(grid.points[cells])
    low, high = _regular(candidate.points[cells])
    if not (((lo > 0) & (low > lo*.5)) | ((hi < 0) & (high < hi*.5))).all():
        return
    residual = float(_error(candidate, region, xyz).max())
    if _error(candidate, 0, candidate.points[first]).max() > .0001 or residual > .0001:
        return
    # Preserve the old cell corners and the contact of any carried parts.
    if _error(candidate, region, grid.points[first]).max() > .0001:
        return
    for child in grid.blocks[1:]:
        parent = int(child[7])
        if parent in (region, other):
            if child[8] != NONE or _error(candidate, parent, grid.points[_span(child)]).max() > .0001:
                return
    candidate.bones = grid.bones
    candidate.changed = grid.changed.copy()
    return candidate, dict(linkedBlock=other, movedCorners=len(outer),
                           maxExtensionMetres=round(float(displacement), 6),
                           previousErrorMetres=round(float(errors.max()), 6),
                           maxErrorMetres=round(residual, 6))


def expand(grid, pane_samples):
    """Return a new lattice for supported pairs only, plus the changed owners."""
    report = {}
    for region, xyz in sorted(pane_samples.items()):
        if not 0 < region < len(grid.blocks) or region not in grid.changed:
            continue
        if int(grid.blocks[region, 10]) in pane_samples:
            continue
        points = np.asarray(xyz, float)
        if points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.isfinite(points).all():
            continue
        try:
            result = _fit(grid, region, points)
        except ValueError:
            # Singular and collapsed trial cells cannot replace a known cage.
            continue
        if result is not None:
            grid, report[region] = result
    return grid, report


class SharedFit(NamedTuple):
    before: Lattice
    fitted: Lattice
    owners: dict
    report: dict

    def apply(self, grid, f, groups, shapes, transforms):
        """Check the final pose before using a result shared by all tiers."""
        if (not np.array_equal(grid.blocks, self.before.blocks)
                or not np.array_equal(grid.indices, self.before.indices)):
            raise ValueError("Changed deformation topology after fitting glass")
        points = grid.points.copy()
        for region, entry in self.report.items():
            for i in (0, region, entry["linkedBlock"]):
                block = _span(grid.blocks[i])
                if not np.array_equal(points[block], self.before.points[block]):
                    raise ValueError("Pane attachment changed across levels")
                points[block] = self.fitted.points[block]
        result = Lattice(grid.blocks, points, grid.indices)
        result.changed = grid.changed.copy()
        result.bones = grid.bones
        for name, (child, region) in self.owners.items():
            if region not in self.report:
                continue
            if (region not in result.changed or tuple(groups[name]["children"]) != (child,)
                    or _error(result, region, _skins(f, shapes[child], transforms[child])).max() > .0001):
                raise ValueError("Glass contact outside its fitted deformation cells")
        return result


def _skins(f, shape, frame):
    n = word(f.v, shape+208, "I")
    if f.v[shape+16] != 4 or not n or n != word(f.v, shape+132, "I"):
        raise ValueError("Incompatible glass contact surfaces")
    return np.vstack([_mesh(f, shape, frame.astype(float), n, field) for field in (176, 120)])


def _owners(f, bones, damage, panes):
    """Match drawing and physical ownership. A nearby cell proves neither."""
    index = {b["name"]: b["index"] for b in bones}
    groups = read_groups(f, bones)
    result = {}
    for child, name in damage.windows or ():
        if name not in panes or name not in groups or tuple(groups[name]["children"]) != (child,):
            continue
        carrier = groups[name]["parent"]
        region = damage.regions.get(index[name])
        if (not region or region >= len(damage.grid.blocks)
                or region != damage.regions.get(index.get(carrier))):
            continue
        block = damage.grid.blocks[region]
        if (block[6] != index[carrier] or block[7] or block[8] != NONE or block[10] == NONE):
            continue
        result[name] = child, int(region)
    return result


def plan(damage, rig, base, skeleton, references):
    """Measure all verified tiers before any drawing records are encoded.

    A source skin alone can fit even when a contact extends past it. Conversely
    two native levels can have slightly different hulls. Fitting them separately
    would give the same physical cell different meanings at different distances.
    """
    if rig is None or not rig.contact_panes:
        return
    owners = _owners(base, skeleton, damage, rig.contact_panes)
    if not owners:
        return
    from physics_pose import sync
    from donor_sources import TIERS
    points = defaultdict(list)
    first = None
    seen = []
    for suffix, f, ref in references():
        bones = ref["drawable"]["skeleton"]
        if _owners(f, bones, damage, rig.contact_panes) != owners:
            return
        rig.apply(f, bones)
        grid, _ = sync(f, bones, damage.grid, targets=rig.targets, panes=rig.contact_panes)
        if first is None:
            first = grid
        elif first.changed != grid.changed or not np.array_equal(first.points, grid.points):
            return
        _, _, transforms, shapes, _ = _physical_parts(f, bones)
        for name, (child, region) in owners.items():
            if region not in grid.changed:
                continue
            shape = shapes[child]
            if (f.v[shape+16] != 4 or not word(f.v, shape+208, "I")
                    or word(f.v, shape+208, "I") != word(f.v, shape+132, "I")):
                return
            if not seen:
                points[region].append(rig.pane_layers.get(name, rig.contact_panes[name]))
            points[region].append(_skins(f, shape, transforms[child]))
        if not points:
            return
        seen.append(suffix)
    if seen != list(reversed(TIERS)):
        raise ValueError("Incomplete pane contact comparison")
    merged = {region: np.unique(np.concatenate(parts), axis=0) for region, parts in points.items()}
    fitted, report = expand(first, merged)
    if report:
        return SharedFit(first, fitted, owners, report)
