"""Keep a switched lens on the same deformation support as its moving panel.

The physical collider can intentionally stop well inside the visible skin.
A panel's deformation volume must also cover the light geometry and anchors.
This module never resizes the collider or changes joints or spring references.
"""
from collections import defaultdict
from typing import NamedTuple

import numpy as np

from deformation_lattice import Lattice, NONE
from pane_support import _error, _regular
from physics_pose import _box_cage, _span


class Support(NamedTuple):
    surfaces: dict
    bounds: dict
    pairs: dict


def _pair(grid, region):
    if not 0 < region < len(grid.blocks):
        return
    row = grid.blocks[region]
    other = int(row[10])
    if not 0 < other < len(grid.blocks) or other == region:
        return
    peer = grid.blocks[other]
    if (row[6] == NONE or peer[6] != row[6] or peer[10] != region
            or row[7] or peer[7] or row[8] != NONE or peer[8] != NONE):
        return
    pair = tuple(sorted((region, other)))
    if np.isin(grid.blocks[1:,7], pair).any():
        return
    a, b = _span(row), _span(peer)
    if (not np.array_equal(grid.points[a],grid.points[b])
            or not np.array_equal(grid.indices[grid.owner==region]-a.start,
                                  grid.indices[grid.owner==other]-b.start)):
        return
    body = grid.points[_span(grid.blocks[0])]
    if (np.max(abs(grid.points[a,None]-body),axis=2) < 2.e-6).any():
        return
    return pair


def plan(doc, data, config, reference, rig, damage, surfaces, switches, steering):
    """Gather original indexed points once, before reducing any LOD."""
    if rig is None or not surfaces:
        return
    from articulation import _bounds, _fit_points
    from complex_drawable import scene_instances, component_bindings
    from vehicle_lighting import array, partition

    # Resolve once on the final, source-indexed triangle assignments. An
    # available electrical contact alone need not have an active surface.
    if any(s.get("mode") == "switch" and s.get("role") == "side"
           and s.get("contact") and s.get("joint") for s in switches.values()):
        # Builds without an independent support resolver keep the original
        # regions. A failed available resolver must still abort the build.
        import mirror_contacts
        bind_support = getattr(mirror_contacts, "bind_support", None)
        if bind_support is not None:
            bind_support(doc, data, config, reference, rig, damage, surfaces, switches, steering)
    grid = damage.grid
    bones = reference["drawable"]["skeleton"]
    encoded = getattr(damage, "encoding_regions", damage.regions)
    regions = {b["name"]:encoded.get(b["index"]) for b in bones}
    active = {s["joint"] for s in switches.values() if s.get("mode")=="switch" and s.get("joint")}
    # Rigid lamps have no interpolated damage offset. The common shell
    # never belongs to an individual moving light.
    active = {n for n in active if 0 < (regions.get(n) or 0) < len(grid.blocks)}
    if not active:
        return
    pairs = {}
    for region in {regions[n] for n in active}:
        pair = _pair(grid, region)
        if pair and bones[grid.blocks[region,6]]["name"] in rig.targets:
            pairs.update(dict.fromkeys(pair,pair))

    batches = defaultdict(list)
    limits = defaultdict(list)
    for i, transform, wheel in scene_instances(doc,config,reference,with_nodes=True):
        if wheel or i in rig.hidden:
            continue
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        indices = mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for j,prim in zip(indices,mesh["primitives"],strict=True):
            key = i,j
            role = rig.selected.get(key)
            joint = rig.joints[role] if role else rig.panes.get(key,"chassis")
            lamp = surfaces.get(key)
            insert = rig.fixed_glass.get(key)
            if regions.get(joint) not in pairs and not insert and not lamp:
                continue
            region = getattr(steering,"regions",{}).get(key)
            if key in steering and not region:
                continue
            bound = component_bindings(rig,key,lamp,insert,region)
            xyz = array(doc,data,prim["attributes"]["POSITION"])
            ix = array(doc,data,prim["indices"]).ravel().tolist() if "indices" in prim else range(len(xyz))
            for name,ids in partition(ix,bound,joint).items():
                pair = pairs.get(regions.get(name))
                if not ids or (not pair and name not in active):
                    continue
                points = _fit_points(transform,xyz[np.unique(ids)])
                if pair:
                    limits[pair].append(_bounds(points))
                if name in active:
                    batches[name].append(points)
    if batches:
        return Support({n:(regions[n],np.vstack(v)) for n,v in batches.items()},
                       {k:np.vstack(v) for k,v in limits.items()},pairs)


def _extend(grid, world, pair, bounds):
    """Cover the old volume as well as all attached geometry and anchors.

    An affine rectangular cover of all previous corners contains every
    convex trilinear interpolation and thus all previously valid contacts.
    Do not clip it at a curved parent surface. That would lose this proof.
    """
    left, right = pair
    if _pair(grid,left) != pair:
        return
    a,b = (_span(grid.blocks[r]) for r in pair)
    cells = grid.indices[grid.owner==left]
    linked = (grid.bones[:,4]!=NONE) & np.isin(grid.bones[:,2],pair)
    xyz = np.vstack((bounds,grid.points[a],world[linked,3,:3]))
    lo,hi = xyz.min(0),xyz.max(0)
    if not np.isfinite(xyz).all():
        return
    fitted = _box_cage(grid.points[a], cells-a.start, np.array([lo,hi]))
    if fitted is None:
        return
    fitted = fitted.astype("<f4").astype(float)
    if _error(grid,0,fitted).max() > .0001:
        return
    lower,upper = _regular(grid.points[cells])
    low,high = _regular(fitted[cells-a.start])
    if not (((lower>0)&(low>lower*.5)) | ((upper<0)&(high<upper*.5))).all():
        return
    points = grid.points.copy()
    points[a] = points[b] = fitted
    candidate = Lattice(grid.blocks,points,grid.indices)
    if _error(candidate,left,xyz).max() > .0001:
        return
    candidate.bones = grid.bones
    candidate.changed = grid.changed.union(pair)
    return candidate


def apply(grid, world, support):
    """Only grow a verified pair after proving a real lens is clipped."""
    if not support:
        return grid, {}
    errors = {n:_error(grid,r,p) for n,(r,p) in support.surfaces.items()}
    affected = {n for n,e in errors.items() if e.max() > .001}
    changed = {support.pairs[r] for n,(r,_) in support.surfaces.items()
               if n in affected and r in support.pairs}
    report = {}
    for pair in sorted(changed):
        try:
            candidate = _extend(grid,world,pair,support.bounds[pair])
            if candidate is not None and all(
                    _error(candidate,r,p).max()<=.0001 for r,p in support.surfaces.values() if r in pair):
                grid = candidate
        except ValueError:
            # Singular trial cells cannot replace a known working grid.
            continue
    for name in sorted(affected):
        region, points = support.surfaces[name]
        before = errors[name]
        after = _error(grid,region,points) if region in support.pairs else before
        report[name] = dict(block=region, vertices=len(points),
                            outsideBefore=int((before>.001).sum()),outsideAfter=int((after>.001).sum()),
                            previousErrorMetres=round(float(before.max()),6),
                            maxErrorMetres=round(float(after.max()),6))
    return grid,report
