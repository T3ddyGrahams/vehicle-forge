"""Spatial damage bindings for verified 1.0.2.1 vehicle fragments.

Slot 17 stores a cell plus normalized trilinear coordinates, or a rigid
joint plus a quantized model position. Coincident cells in different blocks
are independent. Never select a cell by proximity across part boundaries.
"""
from collections import ChainMap, Counter
import struct

import numpy as np

from donor_deformation import rigid_samples
from panels import word

NONE = 0xffff
RIGID = 0x8000
SCALE = 65535.


def _points(points):
    xyz = np.asarray(points, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3 or not np.isfinite(xyz).all():
        raise ValueError("Invalid model coordinates for damage binding")
    return xyz


def rigid_coordinates(xyz, grid=None):
    """Only slot 17 saturates. Positions in the primary vertex buffer stay intact."""
    if not (np.abs(xyz)>4.).any():
        return xyz
    if grid is not None:
        low, high = grid.points.min(axis=0)[:3], grid.points.max(axis=0)[:3]
        # Long native shells saturate per axis at the unsigned end stops.
        # Limit the exception to the measured extent of that donor's cage.
        if (np.all(xyz >= np.minimum(low,-4.)-.00015)
                and np.all(xyz <= np.maximum(high,4.)+.00015)):
            return np.clip(xyz,-4.,4.)
    raise ValueError("Rigid deformation position is outside the native damage envelope")


def rigid(joint, points, *, grid=None):
    xyz = rigid_coordinates(_points(points),grid)
    if not 0 <= joint < RIGID:
        raise ValueError("Rigid deformation position or joint outside the native range")
    records = np.empty((len(xyz), 4), dtype="<u2")
    records[:, 0] = joint | RIGID
    records[:, 1:] = np.rint((xyz / 8. + .5) * SCALE)
    return records


def _evaluate(c, t):
    # Polynomial coefficients are in native corner order (u=4, v=2, w=1).
    u, v, w = (t[:, a:a+1] for a in range(3))
    o, z, y, yz, x, xz, xy, xyz = c.transpose(1, 0, 2)
    du = x + w * xz + v * (xy + w * xyz)
    dv = y + w * yz + u * (xy + w * xyz)
    dw = z + v * yz + u * (xz + v * xyz)
    p = o + w * z + v * (y + w * yz) + u * du
    return p, (du, dv, dw)


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _inverse(c, xyz):
    # Invert the actual hexahedron. Its axes need not be orthogonal.
    t = np.full_like(xyz, .5)
    for _ in range(7):
        model, derivatives = _evaluate(c, t)
        delta = xyz - model
        if not (np.abs(delta) > 1.e-7).any():
            break
        a, b, d = derivatives
        normal = np.cross(b, d)
        determinant = _dot(a, normal)
        if (np.abs(determinant) < 1.e-12).any():
            raise ValueError("Singular native deformation cell")
        step = np.column_stack((_dot(delta, normal), _dot(delta, np.cross(d, a)),
                                _dot(delta, np.cross(a, b)))) / determinant[:, None]
        updated = np.clip(t + step, 0., 1.)
        if not (np.abs(updated - t) > 1.e-8).any():
            break
        t = updated
    # Outside the cage choose a point on the matching face. Each coordinate
    # line is linear, so a clamped least-squares update is exact on that line.
    surface = ((t == 0.) | (t == 1.)).any(axis=1)
    if surface.any():
        subset, points, params = c[surface], xyz[surface], t[surface]
        for _ in range(2):
            for axis in range(3):
                p, axes = _evaluate(subset, params)
                direction = axes[axis]
                step = _dot(points - p, direction) / np.maximum(_dot(direction, direction), 1.e-18)
                params[:, axis] = np.clip(params[:, axis] + step, 0., 1.)
        t[surface] = params
    return t


class Lattice:
    """An owned snapshot. Do not retain numpy views into a growing fragment."""

    def __init__(self, blocks, points, cells):
        if (not len(blocks) or not 0 < len(cells) < RIGID or not len(points)
                or (blocks[:, 4] == 0).any() or (blocks[:, 2] == 0).any()):
            raise ValueError("Invalid deformation dimensions")
        for size, total in ((2, len(points)), (4, len(cells))):
            ends = np.cumsum(blocks[:, size])
            if ends[-1] != total or not np.array_equal(ends - blocks[:, size], blocks[:, size+1]):
                raise ValueError("Overlapping deformation block ranges")
        self.blocks = blocks.copy()
        self.owner = np.repeat(np.arange(len(blocks)), blocks[:, 4])
        first = blocks[self.owner, 3].astype(int)
        indices = cells[:, :8].astype(int)
        if ((indices < first[:, None]) | (indices >= (first + blocks[self.owner, 2])[:, None])).any():
            raise ValueError("Deformation cell spans incompatible blocks")
        self.indices = indices
        self.points = _points(points).copy()
        self.changed = set()
        self.corners = corners = self.points[indices]
        self.lo, self.hi = corners.min(axis=1), corners.max(axis=1)
        if (self.hi - self.lo < 1.e-7).any():
            raise ValueError("Empty native deformation cell")
        coeff = corners.copy()
        for bit in (1, 2, 4):
            high = np.flatnonzero(np.arange(8) & bit)
            coeff[:, high] -= coeff[:, high-bit]
        self.coefficients = coeff

    @classmethod
    def read(cls, fragment):
        base = fragment.ptr(0xa0)
        version, bones, count, primary, linked = struct.unpack_from("<5I", fragment.v, base)
        if version != 675 or not 0 < bones < RIGID or count != primary + linked:
            raise ValueError("Unsupported native deformation lattice")

        def array(offset, cols, dtype="<u2", expected=None):
            field = base + offset
            n, capacity = struct.unpack_from("<HH", fragment.v, field + 8)
            start = fragment.ptr(field)
            if (not 0 < n <= capacity or expected is not None and n != expected
                    or start < 0 or start + n*cols*np.dtype(dtype).itemsize > len(fragment.v)):
                raise ValueError("Invalid native deformation table")
            return np.frombuffer(fragment.v, dtype, n * cols, start).reshape(n, cols).copy()

        blocks = array(0x30, 11, expected=count)
        if (blocks[:, 6] >= bones).any():
            raise ValueError("Invalid deformation block joint")
        grid = cls(blocks, array(0x40, 3, "<f4"), array(0x60, 16))
        bounds = array(0xd0, 8, "<f4", len(grid.owner))
        if (not np.allclose(grid.lo, bounds[:, :3], atol=2.e-6, rtol=0)
                or not np.allclose(grid.hi, bounds[:, 4:7], atol=2.e-6, rtol=0)):
            raise ValueError("Stale deformation cell bounds")
        grid.bones = array(0x20, 24, expected=bones)
        attached = grid.bones[grid.bones[:, 4] != NONE]
        if ((attached[:, 4] >= len(grid.owner)).any()
                or not np.array_equal(grid.owner[attached[:, 4]], attached[:, 2])):
            raise ValueError("Joint attached to the wrong deformation region")
        return grid

    def decode(self, rows):
        rows = np.asarray(rows)
        if (rows[:, 0] >= len(self.owner)).any():
            raise ValueError("Deformation cell index out of range")
        return _evaluate(self.coefficients[rows[:, 0]], rows[:, 1:] / SCALE)[0]

    def project(self, region, points):
        if not 0 <= region < len(self.blocks):
            raise ValueError("Deformation block out of range")
        xyz = _points(points)
        result = np.empty((len(xyz), 4), dtype="<u2")
        count, start = map(int, self.blocks[region, 4:6])
        lo, hi = self.lo[start:start+count], self.hi[start:start+count]
        # Bound both peak memory and work on detailed car bodies. AABB distance
        # is a lower bound, so no additional cell can improve a solved point.
        batch = max(1, min(4096, 262144 // count))
        for begin in range(0, len(xyz), batch):
            part = xyz[begin:begin+batch]
            records = result[begin:begin+batch]
            outside = np.maximum(0., np.maximum(lo - part[:, None], part[:, None] - hi))
            distance = np.einsum("ijk,ijk->ij", outside, outside)
            order = distance.argsort(axis=1, kind="stable")
            best = np.full(len(part), np.inf)
            todo = np.arange(len(part))
            for candidates in order.T:
                todo = todo[distance[todo, candidates[todo]] + 1.e-14 < best[todo]]
                if not len(todo):
                    break
                cells = start + candidates[todo]
                coeff = self.coefficients[cells]
                params = _inverse(coeff, part[todo])
                delta = _evaluate(coeff, params)[0] - part[todo]
                error = _dot(delta, delta)
                improve = error < best[todo]
                chosen = todo[improve]
                records[chosen, 0] = cells[improve]
                records[chosen, 1:] = np.rint(params[improve] * SCALE)
                best[chosen] = error[improve]
        return result


def _region(grid, joint, field):
    rigid_mask = field >= RIGID
    if rigid_mask.any():
        if not (field == (RIGID | joint)).all():
            raise ValueError(f"Mixed rigid damage owners on joint {joint}")
        return RIGID | joint
    if (field >= len(grid.owner)).any():
        raise ValueError(f"Invalid damage cell on joint {joint}")
    blocks = grid.owner[field]
    if not (blocks == blocks[0]).all():
        raise ValueError(f"Mixed deformation blocks on joint {joint}")
    return int(blocks[0])


class DamageMap:
    """Learn owners from stock vertices, not from bone anchor cells.

    For example a door skin and its pivot can live in different blocks.
    Read all tiers before replacing any geometry. Sparse LODs can then use
    the same verified part as their high-detail counterpart.
    """

    def __init__(self, grid, regions, windows=None):
        self.grid = grid
        self.windows = windows
        self.fixed_without_base = {}
        self.roof_contacts = {}
        self.roof_skin = None
        self.regions = regions
        self._mirror_support = {}
        self.encoding_regions = ChainMap(self._mirror_support, regions)
        self.stats = Counter()
        self.edge_error = {}

    @staticmethod
    def verified_tiers(donor):
        from donor_profiles import TIERS, pinned_reference
        from reference_data import reference
        from reference_fragment import ReferenceFragment
        for suffix in reversed(TIERS):
            path, ref = reference(donor + suffix + ".zft")
            pinned_reference(donor, suffix, ref)
            yield suffix, ReferenceFragment(path), ref

    @classmethod
    def from_stock(cls, donor):
        return cls.from_tiers(cls.verified_tiers(donor))

    @classmethod
    def from_tiers(cls, tiers):
        from donor_sources import TIERS
        from articulation import stock_windows
        seen = []
        regions = {}
        panes = []
        inserts = []
        roofs = []
        for suffix, f, ref in tiers:
            if len(seen)>=len(TIERS) or suffix!=TIERS[-1-len(seen)]:
                raise ValueError("Invalid deformation tier order")
            seen.append(suffix)
            layout = [(b["name"], b["parent"]) for b in ref["drawable"]["skeleton"]]
            if not suffix:
                grid = Lattice.read(f)
                skeleton = layout
            if layout != skeleton or len(layout) != len(grid.bones):
                raise ValueError("Inconsistent deformation skeleton across native tiers")
            # A pane can be a real fracture child on two levels and only
            # an empty sentinel on the third. Keep the same joint/child pair
            # across all verified tiers, including fallback glass matching.
            roof = {}
            links, fixed = stock_windows(f, ref["drawable"]["skeleton"], base=not suffix, roof=roof)
            roofs.append(roof)
            panes.append(set(links.items()))
            sampled = set()
            for lod in range(4):
                if not word(f.v, f.draw + 80 + lod*8, "Q"):
                    continue
                for ids, _, values in rigid_samples(f, lod):
                    for i in np.unique(ids):
                        joint = int(i)
                        sampled.add(joint)
                        region = _region(grid, joint, values[ids == joint] & 0xffff)
                        if joint >= len(layout) or regions.setdefault(joint, region) != region:
                            raise ValueError(f"Ambiguous deformation owner at joint {joint}")
            # Require both nearer tiers to have actual insert and door samples
            # sharing a damage region. Base must lack only the separate entry.
            inserts.append({key for key, (pane, door) in fixed.items() if not suffix or
                            (pane in sampled and door in sampled and regions[pane] == regions[door])})
        if len(seen)!=len(TIERS):
            raise ValueError("Incomplete deformation tiers")
        damage = cls(grid, regions, frozenset(set.intersection(*panes)))
        # Diagnostic only. No extra entry may reach the all-tier binding set.
        damage.fixed_without_base = {child: name for child, name, _ in set.intersection(*inserts)}
        if roofs[0]:
            from glass_roof import shared
            damage.roof_contacts = shared(roofs, grid, skeleton)
        return damage

    def bind_mirror_support(self, joint, mirror, door):
        """Project one accepted spare insert on its own door, before any LOD is encoded.

        Contact availability, source ownership and adjacent cover are proved by
        mirror_contacts. Verify the same ancestry in the physical grid here.
        Never change stock sampling, the spring or any skeleton record.
        """
        grid = self.grid
        if not (0 < door < mirror < joint < len(grid.bones)):
            return False
        source, target = self.regions.get(mirror), self.regions.get(door)
        if (source is None or target is None or source == target
                or not 0 < source < min(RIGID, len(grid.blocks))
                or not 0 < target < min(RIGID, len(grid.blocks))
                or self.regions.get(joint) != source
                or tuple(grid.bones[joint, 1:3]) != (mirror, source)
                or tuple(grid.bones[mirror, 1:3]) != (door, target)
                or tuple(grid.blocks[source, 6:8]) != (mirror, target)
                or grid.blocks[target, 6] != door):
            return False
        if self.stats or joint in self._mirror_support:
            return self._mirror_support.get(joint) == target
        self._mirror_support[joint] = target
        return True

    def encode(self, joint, points, *, wheel=False):
        region = RIGID | joint if wheel else self.encoding_regions.get(joint)
        if region is None:
            raise ValueError(f"No matching native damage owner for joint {joint}")
        if region >= RIGID:
            self.stats["rigidVertices"] += len(points)
            self.stats["saturatedVertices"] += int(np.any(np.abs(points)>4.,axis=1).sum())
            return rigid(joint, points, grid=self.grid).tobytes()
        xyz = _points(points)
        rows = self.grid.project(region, xyz)
        error = np.linalg.norm(self.grid.decode(rows) - xyz, axis=1)
        self.stats["cellVertices"] += len(rows)
        self.stats["outside1mm"] += int(np.count_nonzero(error > .001))
        if (error > .001).any():
            self.edge_error[str(joint)] = round(max(float(error.max()), self.edge_error.get(str(joint), 0.)), 6)
        return rows.tobytes()

    def report(self):
        return dict(self.stats, maxOutsideMetresByJoint=self.edge_error.copy())


class DamageCheck:
    """Check all rebuilt sections using only the installed resource set."""

    def __init__(self, grid):
        self.grid = grid
        self.owners = {}

    def verify(self, layout, joint, points, values):
        grid = self.grid
        if len(grid.bones) != len(layout):
            raise ValueError("Deformation bone table and skeleton disagree")
        xyz = _points(points)
        rows = values.view("<u2").reshape(-1, 4)
        region = _region(grid, joint, rows[:, 0])
        if self.owners.setdefault(joint, region) != region:
            raise ValueError("Damage region changes between sections or levels")
        if region >= RIGID:
            if not np.allclose(rows[:, 1:] * (8. / SCALE) - 4., rigid_coordinates(xyz,grid), atol=.00015, rtol=0):
                raise ValueError("Rigid deformation stream does not match model coordinates")
            return
        target = int(grid.blocks[region, 6])
        ancestor = joint
        while ancestor != target:
            parent = layout[ancestor][1]
            if not 0 <= parent < ancestor:
                raise ValueError("Geometry bound to an unrelated deformation block")
            ancestor = parent
        error = np.linalg.norm(grid.decode(rows) - xyz, axis=1)
        # Exterior vertices are legitimately clamped. Check the nearest
        # representable location, including curved and slanted boundary faces.
        exterior = error > .00015
        if exterior.any():
            subset = xyz[exterior]
            nearest = grid.decode(grid.project(region, subset))
            if (error[exterior] > np.linalg.norm(nearest - subset, axis=1) + .00015).any():
                raise ValueError("Incorrect spatial deformation binding")
