"""Protect shell edges and partition articulated surfaces before LOD reduction."""
from dataclasses import dataclass

import numpy as np


def solid_slots(appearance):
    """Lamp and window islands can share their parent's source material."""
    return frozenset(i for i, (row, material) in enumerate(zip(
        appearance["automotive"], appearance["materials"], strict=True))
        if row.get("shader") in ("412da645","4aa38282") and row.get("role") not in ("light", "glass")
        and material.get("alphaMode","OPAQUE") == "OPAQUE"
        and "opaquePanelSource" not in row and not row.get("authoredEmission")
        and not any(row.get("emission",())) and not material.get("emissiveTexture"))


def edge_profile(triangles,count):
    """Undirected edges plus Euler characteristic for checking a collapse."""
    a,b = triangles.ravel(),triangles[:, [1,2,0]].ravel()
    keys = np.minimum(a,b).astype(np.int64)*count + np.maximum(a,b)
    edges,order,counts = np.unique(keys,return_inverse=True,return_counts=True)
    profile = (edges[counts!=2],counts[counts!=2],len(np.unique(a))-len(edges)+len(triangles))
    return a,b,order.ravel(),counts,profile


def adaptive_steps(positions, indices, pivot, steps, *, medium, distant, index_limit):
    """Fit the reduction grid to sampled detail, after the actual vehicle fit.

    The tier widths are upper bounds. Use finer cells for repeated fine
    features and hub-space parts. A sparse initial model can keep its
    authored indices without spending a full additional 16-bit batch.
    """
    wheel = pivot is not None
    if wheel and len(indices)*4 <= index_limit:
        # Four copies of a component still fit within one index budget.
        # Keep brake hardware, small spoke groups and tyre sidewalls.
        return (), None
    xyz = np.asarray(positions,dtype=float)
    tr = np.asarray(indices,dtype=np.intp).reshape(-1,3)
    if len(indices)*8 <= index_limit:
        x,y,z = xyz[tr].transpose(1,0,2)
        double_area = np.linalg.norm(np.cross(y-x,z-x),axis=1).sum()
        if 0 < double_area <= 2*(2*distant)**2:
            # Fine lettering and disconnected badge faces can span nearly
            # the full width of a lid while covering very little area.
            return (), None

    a,b,order,counts,_ = edge_profile(tr,len(xyz))
    edge = xyz[a] - xyz[b]
    squares = np.einsum("ij,ij->i",edge,edge)
    spacing = np.sqrt(np.median(squares))
    border = counts[order] != 2
    if wheel:
        # Bound each step in terms of this component's actual radial span.
        # The inboard and outboard assemblies can have different radii.
        radius = np.linalg.norm((xyz[a]-pivot)[:,1:],axis=1).max()
        if not radius:
            return (), None
        fine = min(radius/32,max(medium/12,.95*spacing))
        coarse = min(radius/12,max(distant/20,2.1*spacing))
    else:
        # Keep long cut edges in place (trim and adjacent arches). Short
        # details may still reduce within their connected UV islands.
        border &= squares >= medium**2
        fine = max(medium/6,1.15*spacing)
        coarse = max(distant/12,1.9*spacing)
    locked = np.zeros(len(xyz),bool)
    locked[a[border]] = locked[b[border]] = True
    widths = [min(limit, fine if limit<=medium else coarse) for limit in steps]
    return widths, locked


def protected_vertices(points, normals, triangles, width, cells=None):
    """Pin open/cut borders, sharp features, contact extrema and small islands."""
    from vehicle_glass import _components
    locked = np.zeros(len(points), bool)
    a,b,order,counts,profile = edge_profile(triangles,len(points))
    # Open or non-manifold edges include cut UV seams and material borders.
    fixed = counts[order] != 2
    if cells is not None:
        fixed |= cells[a] != cells[b]
    # Do not let an edge collapse smooth out a crease. Source normals may
    # already be split, in which case it is also caught by the seam test.
    cosine = np.cos(np.pi/6)
    fixed |= np.einsum("ij,ij->i",normals[a],normals[b]) < cosine
    # Exporters may smooth normals over an actual fold. For two incident
    # faces, the squared length of their unit sum is 2 + 2*cos(angle).
    x,y,z = points[triangles].transpose(1,0,2)
    face = np.cross(y-x,z-x)
    length = np.linalg.norm(face,axis=1)
    face = np.divide(face,length[:,None],out=np.zeros_like(face),where=length[:,None]>0)
    pairs = np.zeros((len(counts),3))
    np.add.at(pairs,order,np.repeat(face,3,axis=0))
    fixed |= np.einsum("ij,ij->i",pairs,pairs)[order] < 2*(1+cosine)
    locked[a[fixed]] = locked[b[fixed]] = True
    for component in _components(points,triangles.ravel().tolist(),weld=False):
        if len(component) <= 6:
            locked[component] = True
            continue
        ids = np.asarray(component)
        cloud = points[ids]
        # An emblem, switch or thin strip occupying no more than two
        # distant cells across shouldn't disappear into a larger panel.
        if np.count_nonzero(np.ptp(cloud,axis=0)>2*width)<2:
            locked[ids] = True
        else:
            at = np.concatenate((cloud.argmin(axis=0),cloud.argmax(axis=0)))
            # Retain the whole supporting face, not just its extremum.
            locked[ids.reshape(-1,3)[at//3]] = True
    return locked,profile


@dataclass
class PanelDetail:
    opaque: frozenset
    damage: object
    shell: frozenset = frozenset()

    @classmethod
    def from_appearance(cls,appearance,damage):
        # Use the per-material conversion chosen for this import. A light
        # mask, glass edge or painted detachable lid can never be inferred
        # safely from just the object or file name.
        opaque = solid_slots(appearance)
        skin = frozenset(i for i,row in enumerate(appearance["automotive"])
                         if i in opaque and (row.get("role") in ("paint","metallic_paint","clearcoat")
                         or row.get("vehicleChannel") or row.get("sourcePaint")))
        return cls(opaque,damage,skin)

    def reduce(self, positions, normals, uv, faces, joint, grid):
        from deformation_lattice import RIGID
        region = self.damage.regions.get(joint)
        if region is None:
            return faces
        project = None if region >= RIGID else lambda xyz: self.damage.grid.project(region,xyz)[:,0]
        return self.reduce_surface(positions, normals, uv, faces, grid, project)

    @staticmethod
    def reduce_surface(positions, normals, uv, faces, grid, project=None):
        """Share border, crease and topology preservation with the fitted preview."""
        from complex_drawable import DRAWABLE_TIERS, reduce_indices
        # Only the vertices owned by this one joint and material participate.
        # Neither the source streams nor the driver/door/glass indices change.
        ids, local = np.unique(np.asarray(faces,dtype=np.intp),return_inverse=True)
        xyz = np.asarray(positions)[ids]
        ns = np.asarray(normals)[ids]
        triangles = local.reshape(-1,3)
        cells = project(xyz) if project is not None else None
        locked,profile = protected_vertices(xyz,ns,triangles,DRAWABLE_TIERS[-1][1],cells)
        if locked.all():
            return faces
        tex = None if uv is None else np.asarray(uv)[ids]
        result,previous = reduce_indices(xyz,ns,tex,triangles.ravel(),None,grid,locked=locked)
        if len(result) == len(faces):
            return faces
        # A collection of individually valid collapses can still pinch a
        # hole shut. Keep the last safe step if its boundary changed.
        for candidate in (result,previous):
            if len(candidate)==len(faces):
                break
            after = edge_profile(np.asarray(candidate).reshape(-1,3),len(ids))[-1]
            if all(np.array_equal(a,b) for a,b in zip(profile,after,strict=True)):
                return ids[candidate].tolist()
        return faces
