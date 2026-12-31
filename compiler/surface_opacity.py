"""Distinguish solid trim on an articulated panel from windows sharing its atlas."""

from functools import lru_cache

import numpy as np

from automotive import classify
from glb_geometry import primitive_streams, vertex_colours
from vehicle_glass import _components


def mapped_alpha(material):
    """Opacity comes from a colour atlas, without declared transmission or tint alpha."""
    pbr = material.get("pbrMetallicRoughness", {})
    optics = material.get("extensions", {}).get("KHR_materials_transmission", {})
    return (material.get("alphaMode") == "BLEND" and pbr.get("baseColorTexture") is not None
            and pbr.get("baseColorFactor", [1.]*4)[3] == 1.
            and not optics.get("transmissionFactor", 0.) and not optics.get("transmissionTexture")
            and "_glassCoverage" not in material and "_gtaSurface" not in material)


def _pixel(coord, size, mode):
    if mode == 10497:  # REPEAT
        coord = coord % 1.
    elif mode == 33648:  # MIRRORED_REPEAT
        coord = 1. - np.abs(coord % 2. - 1.)
    elif mode != 33071:  # CLAMP_TO_EDGE
        raise ValueError("Unsupported texture wrapping mode")
    return np.clip(coord*size, 0, size-1).astype(np.intp)


def _coverage(xyz, uv, faces, alpha, sampler):
    # Evaluate interior points, away from padding just outside each triangle.
    # Weight triangles by physical area so densely tessellated details do not
    # drown out the much larger flat parts of a sheet.
    a,b,c = xyz[faces].transpose(1,0,2)
    area = np.linalg.norm(np.cross(b-a,c-a),axis=1)
    valid = area > 0
    if not valid.any():
        return None
    samples = np.array([[1/3]*3, [.6,.2,.2], [.2,.6,.2], [.2,.2,.6],
                        [.1,.45,.45], [.45,.1,.45], [.45,.45,.1]])
    coords = samples @ uv[faces[valid]]
    h,w = alpha.shape
    x = _pixel(coords[:,:,0],w,sampler.get("wrapS",10497))
    y = _pixel(coords[:,:,1],h,sampler.get("wrapT",10497))
    values = alpha[y,x]
    # Reject holes, tinted sheets and gradual transparency. Permit only
    # limited soft edges on islands otherwise painted fully opaque.
    if values.min() < 128:
        return None
    # A decoded 8-bit atlas may dither an otherwise solid region between
    # 254 and 255. Count one quantisation step of coverage, preserving the
    # actual mean alpha, the hard hole check and authored material opacity.
    solid,mean = (float(np.average(v.mean(axis=1), weights=area[valid]))
                  for v in (values >= 254, values/255.))
    if solid >= .95 and mean >= .99:
        return dict(opaqueArea=round(solid,6), meanAlpha=round(mean,6))
    return None


def _regions(points, indices):
    # Geometry is welded at duplicate seam positions for rigid ownership.
    # A UV seam at that very position can separate a decal from its backing.
    # Keep proven whole panels first. Reconsider unresolved parts by actual
    # index connectivity, never cutting a triangle or duplicating a vertex.
    yield from _components(points,indices)
    yield from _components(points,indices,weld=False)


def split_trim(doc, data, appearance, root, rig, slots, config, *, steering=()):
    """Append a source-derived slot only for whole, solid panel islands.

    Rig owners use source primitive IDs. Slot overrides, like the existing
    lamp analysis, use filtered primitive IDs until the export boundary.
    """
    if rig is None or config.get("import_mode") == "manual":
        return []
    from PIL import Image
    from complex_drawable import material_uv
    from articulation import PANELS

    @lru_cache(maxsize=2)
    def opacity(image):
        with Image.open(root/appearance["images"][image]["path"]) as im:
            return np.asarray(im.convert("RGBA").getchannel("A"))

    panels = {joint for role,joint in rig.joints.items() if role in PANELS}
    assigned, evidence = {}, []
    materials, rows = appearance["materials"], appearance["automotive"]
    overrides = config.get("material_overrides") or {}
    for node,index in sorted(rig.fixed_glass.keys() | rig.selected.keys() | set(steering)):
        key = node,index
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        part = mesh["_source_primitives"].index(index) if "_source_primitives" in mesh else index
        pair = node,part
        prim = mesh["primitives"][part]
        source = prim["material"]
        mat,row = materials[source],rows[source]
        if (row["role"] != "glass" or not mapped_alpha(mat) or mat.get("name") in overrides
                or any(row["emission"]) or mat.get("_authoredEmission")):
            continue
        joint = rig.joints.get(rig.selected.get(key))
        owners = rig.fixed_glass.get(key,{})
        grip = key in steering
        region = getattr(steering,"regions",{}).get(key)
        if not grip and joint not in panels and panels.isdisjoint(owners.values()):
            continue

        pts,_,_,uvs,ix = primitive_streams(doc,data,prim)
        uv = np.asarray(material_uv(mat,uvs)["TEXCOORD_0"])
        xyz = np.asarray(pts)
        colour = prim["attributes"].get("COLOR_0")
        colours = vertex_colours(doc,data,colour,len(pts)) if colour is not None else None
        ref = mat["pbrMetallicRoughness"]["baseColorTexture"]
        tex = appearance["textures"][ref["index"]]
        sampler = appearance["samplers"][tex["sampler"]] if "sampler" in tex else {}
        # A shared interior primitive may also contain the dash and seats.
        # Only extend this classification to unassigned solid surfaces on
        # the same atlas as known rigid panel geometry. A separate window,
        # its surround, or a free-standing tinted sheet is not evidence.
        shared = (joint is None and key not in rig.panes and not panels.isdisjoint(owners.values())
                  and opacity(tex["source"]).min()<128)
        stationary = rig.static_vertices.get(key,())
        for island in _regions(pts,ix):
            ids = set(island)
            if not ids.isdisjoint(slots.get(pair,{})):
                continue
            panel = owners.get(island[0],joint)
            if grip and (not region or ids.issubset(region)):
                panel = "steeringwheel"
            elif (any(owners.get(v,joint) != panel for v in ids)
                    or region and not ids.isdisjoint(region)):
                continue
            elif shared and panel is None and ids.isdisjoint(stationary):
                panel = "chassis"
            elif panel not in panels:
                continue
            if colours is not None and any(colours[v][3] < 255 for v in ids):
                continue
            coverage = _coverage(xyz,uv,np.asarray(island).reshape(-1,3),opacity(tex["source"]),sampler)
            if not coverage:
                continue
            if source not in assigned:
                solid = dict(mat,alphaMode="OPAQUE")
                decision = classify(solid,row["meshes"])
                if decision["shader"] != "412da645":
                    continue
                decision["opaquePanelSource"] = source
                decision["notes"].append("Opaque panel island sampled separately from blended atlas")
                assigned[source] = len(rows)
                rows.append(decision)
                materials.append(solid)
            slot = assigned[source]
            slots.setdefault(pair,{}).update(dict.fromkeys(ids,slot))
            evidence.append(dict(node=node, primitive=index, source=source, slot=slot,
                                 joint=panel, triangles=len(island)//3, **coverage))
    return evidence
