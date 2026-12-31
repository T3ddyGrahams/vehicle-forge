"""Identify static instrument images independently of source and donor names."""
from io import BytesIO

import numpy as np
from source_lamps import extras


# Inverse channel ratios measured using the unsaturated neutral steps of a
# rendered instrument chart (see research/LIGHTING_EVIDENCE.md). Only for
# static 5a693bbe emission with the original neutral colour multiplier.
DISPLAY_BALANCE = (.214, 1., .167)


def instrument_image(image, uv, faces):
    """Demand patterned, white-bearing artwork in the addressed UVs."""
    from material_pixels import uv_coverage
    mask = uv_coverage(image.size, uv, faces)
    if mask is None:
        return False
    pixels = np.asarray(image)[mask]
    bright = pixels[pixels.max(axis=1) > 80]
    return (len(bright) >= 16 and (np.ptp(bright, axis=1) < 25).mean() > .25
            and np.ptp(pixels.max(axis=1)) > 32)


def display_slots(source, doc, binary, config, rows, detected):
    """Reject the entire slot if any use belongs to a lamp, wheel or other panel."""
    from complex_drawable import material_uv, scene_nodes
    from glb_geometry import primitive_streams
    from light_assignments import mapped_texture, triangles
    from steering_geometry import cabin_frame
    from vehicle_lighting import array

    if config.get("import_mode") == "manual" or not {"lf","rf","lr","rr"} <= (config.get("wheels") or {}).keys():
        return set()
    reserved = detected["white"] | {l["material"] for l in detected["all_emitters"].values()}
    reserved.update(idx for _,idx,_,_ in detected["edits"].values())
    reserved.update(idx for idx,*_ in detected["leds"].values())
    possible = {}
    for idx, row in enumerate(rows):
        if (idx in reserved or row["shader"] != "5a693bbe" or row["role"] != "light"
                or row.get("authoredEmission") or row["name"] in (config.get("material_overrides") or {})
                or str(idx) in (config.get("material_edits") or {})):
            continue
        mat = doc["materials"][idx]
        pbr = mat.get("pbrMetallicRoughness", {})
        ref = mat.get("emissiveTexture")
        rgb = mat.get("emissiveFactor", [0]*3)
        if (ref and ref == pbr.get("baseColorTexture") and min(rgb) > 0 and len(set(rgb)) == 1
                and len(set(pbr.get("baseColorFactor", [1]*4)[:3])) == 1 and "_lightMask" not in mat):
            possible[idx] = []
    if not possible:
        return set()
    instances, anchors = scene_nodes(doc, config)
    frame = cabin_frame(anchors)
    if frame is None:
        return set()
    centre, track, span = frame
    for i, transform, wheel in instances:
        mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
        for prim in mesh["primitives"]:
            idx = prim.get("material")
            if idx not in possible:
                continue
            if wheel or extras(prim).get("gta5LightChannel") is not None:
                del possible[idx]
                continue
            matrix = np.asarray(transform)
            points = array(doc, binary, prim["attributes"]["POSITION"]) @ matrix[:3,:3].T + matrix[:3,3]
            xyz = (points-centre)/[track,track,span]
            lo, hi = xyz.min(0), xyz.max(0)
            if not (lo[0] > -.40 and hi[0] < .40 and lo[1] > .10 and hi[1] < .58
                    and lo[2] > -.37 and hi[2] < -.04):
                del possible[idx]
                continue
            faces = triangles(doc, binary, prim)
            a, b, c = points[faces].transpose(1,0,2)
            normal = np.cross(b-a,c-a)
            area = np.linalg.norm(normal, axis=1).sum()
            # Assess the actual face planes. A flat console or roof insert
            # can share a material name or a white-bearing screen atlas.
            if not area or np.abs(normal[:,2]).sum() < .80*area:
                del possible[idx]
                continue
            possible[idx].append((prim, faces, lo, hi))
    selected = set()
    for idx, uses in possible.items():
        if not uses:
            continue
        w, h, d = (np.max([u[3] for u in uses],0) - np.min([u[2] for u in uses],0))
        if not (.01 < w < .36 and .008 < h < .23 and d < .14):
            continue
        from PIL import Image
        ref = doc["materials"][idx]["emissiveTexture"]
        with Image.open(BytesIO(mapped_texture(source,doc,binary,ref))) as artwork:
            artwork.thumbnail((768,768), Image.Resampling.BOX)
            image = artwork.convert("RGB")
        for prim, faces, _, _ in uses:
            streams = primitive_streams(doc,binary,prim)[3]
            uv = material_uv({"emissiveTexture":ref}, streams).get("TEXCOORD_0")
            if uv is None or not instrument_image(image, uv, faces):
                break
        else:
            selected.add(idx)
    return selected
