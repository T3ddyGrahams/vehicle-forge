"""One source livery selection for Studio, geometric diagnostics and all native tiers.

The editable GLB retains the original maps and UVs. Only the transient render
document contains a recipe for a flattened diffuse image. A material mask,
metallic input or ambient-occlusion texture is never treated as printed ink.
"""
from io import BytesIO
from math import isfinite


def _extra(record):
    value = record.get("extras")
    return value if isinstance(value, dict) else {}


def _layers(m):
    items = _extra(m).get("liveries")
    return items if isinstance(items, list) else []


def variants(doc):
    first = []
    order = None
    for material in doc.get("materials", ()):
        layers = _layers(material)
        if layers:
            for layer in layers:
                if (not isinstance(layer, dict) or type(layer.get("index")) is not int
                        or not 0 <= layer["index"] < len(doc.get("textures", ()))
                        or type(layer.get("texCoord")) is not int or not 0 <= layer["texCoord"] <= 3
                        or not isinstance(layer.get("name"), str)):
                    raise ValueError("Invalid source livery texture or UV set. Refresh from the original archive.")
            identity = [(layer.get("sourceOrdinal", i), layer["name"])
                        for i, layer in enumerate(layers, 1)]
            if order is None:
                first, order = layers, identity
            elif order != identity:
                raise ValueError("Inconsistent source livery order across materials. Refresh the original vehicle.")
    return first


def selected(doc, cfg):
    entries = variants(doc)
    if "livery" in cfg:
        n = cfg["livery"]
        if type(n) is not int or not 0 <= n <= len(entries):
            raise ValueError("This livery is unavailable. Select Automatic or refresh the original source.")
        return n
    if not entries:
        return 0
    meta = _extra(doc)
    choice = meta.get("defaultLivery")
    default = choice if type(choice) is int and 0 <= choice <= len(entries) else None
    if default is not None and not cfg.get("paint_channels"):
        return default
    from gta5_paint import paint_variations
    number = meta.get("paintChoice", {})
    number = number.get("variation", 0) if isinstance(number, dict) else 0
    colors = meta.get("colorVariations", [])
    channels = cfg.get("paint_channels")
    if channels:
        matches = [i-1 for i, row in paint_variations(doc).items() if row == channels]
        if len(matches) == 1:
            number = matches[0]
    if (type(number) is int and isinstance(colors, list) and 0 <= number < len(colors)
            and isinstance(colors[number], dict)):
        enabled = colors[number].get("liveries")
        if isinstance(enabled, list):
            for i, layer in enumerate(entries, 1):
                slot = layer.get("sourceOrdinal", i)
                if type(slot) is int and 1 <= slot <= len(enabled) and str(enabled[slot-1]).lower() in ("true", "1"):
                    return i
    # More than one eligible design and no stronger evidence: keep kit order.
    return default if default is not None else 1


class PrintImage(dict):
    """In-memory only. Ordinary GLB images cannot instruct the decoder to recurse."""

    def __init__(self, material, layer, base, factor):
        # A recipe-specific identity also invalidates the viewport texture when
        # only the paint has changed. No paths or binary data in the key.
        import hashlib
        import json
        self.material, self.layer, self.base, self.factor = material, layer, base, factor
        key = hashlib.sha256(json.dumps([material, layer, base, factor], sort_keys=True).encode()).hexdigest()
        super().__init__(uri="data:application/x-vehicle-print," + key)


def decal_masks(doc, data):
    """Recognize separate GTA decal surfaces before generating any paint composites."""
    if doc.get("asset", {}).get("generator") != "Vehicle Forge" or not _extra(doc).get("sourceModel"):
        return frozenset()
    from PIL import Image
    from material_sources import image_bytes

    mixed, slots = {}, set()
    for i, material in enumerate(doc.get("materials", ())):
        extra = _extra(material)
        # Exact source shader interfaces, independent of artist names, mesh
        # labels and palette colours. The same atlas may also cover solid trim.
        if (extra.get("sourceShader") not in ("vehicle_badges", "vehicle_decal", "vehicle_decal2")
                or "alphaMode" in material or "alphaCutoff" in material or _layers(material)
                or material.get("extensions") or "emissiveFactor" in material or "emissiveTexture" in material):
            continue
        pbr = material.get("pbrMetallicRoughness", {})
        ref = pbr.get("baseColorTexture")
        bindings = extra.get("samplerBindings")
        link = bindings.get("diffusesampler") if isinstance(bindings, dict) else None
        if not (ref and isinstance(link, dict) and link.get("status") == "bound" and link.get("texture")):
            continue
        src = doc["textures"][ref["index"]].get("source")
        if src is None:
            continue
        if src not in mixed:
            image = doc["images"][src]
            if "bufferView" not in image:
                continue
            raw, encoding = image_bytes(None, doc, data, image)
            mixed[src] = False
            if encoding == "png":
                with Image.open(BytesIO(raw)) as im:
                    if "A" in im.getbands():
                        low, high = im.getchannel("A").getextrema()
                        # A real hole and ink above the default glTF mask cutoff.
                        mixed[src] = low == 0 and high >= 128
        if mixed[src]:
            slots.add(i)
    return frozenset(slots)


def _apply_decal_masks(doc, cfg, masks):
    """Keep source fingerprints intact and apply automatic coverage after user edits."""
    from glb_geometry import GeometryDocument
    copies = cfg.get("material_copies", ())
    first = len(doc["materials"]) - len(copies)
    slots = set(masks) | {first+i for i, spec in enumerate(copies) if spec["source"] in masks}
    result = doc
    for i in sorted(slots):
        material = doc["materials"][i]
        edit = cfg.get("material_edits", {}).get(str(i), {})
        if (material.get("name") in (cfg.get("material_overrides") or {})
                or edit.get("alphaMode", "MASK") != "MASK"
                or edit.get("textures", {}).keys() & {"baseColorTexture", "opacityTexture"}
                or material.get("_authoredEmission") or material.get("_authoredOpacity")):
            continue
        if result is doc:
            result = GeometryDocument(doc, materials=list(doc["materials"]))
        result["materials"][i] = dict(material, alphaMode="MASK")
    return result


def apply_liveries(doc, cfg, warnings=None, *, masks=()):
    if masks:
        doc = _apply_decal_masks(doc, cfg, masks)
    if not any(_layers(m) for m in doc.get("materials", ())) and "livery" not in cfg:
        return doc
    choice = selected(doc, cfg)
    if not variants(doc):
        return doc
    from glb_geometry import GeometryDocument
    result = GeometryDocument(doc, materials=list(doc["materials"]), images=list(doc.get("images", ())),
                              textures=list(doc.get("textures", ())))
    if _extra(doc).get("liveryLinks"):
        from gta5_livery import select_links
        select_links(result, choice)
    if not choice:
        return result
    for i, material in enumerate(result["materials"]):
        layers = _layers(material)
        if not layers or material.get("_liveryPaint") is not None:
            continue
        if choice > len(layers):
            raise ValueError("Incomplete source livery combinations. Refresh the original vehicle.")
        layer = layers[choice-1]
        if str(i) in cfg.get("body_paint", {}):
            if warnings is not None:
                warnings.append(f"Material {i}: manual native respray excludes printed graphics on this surface.")
            continue
        pbr = material.get("pbrMetallicRoughness", {})
        factor = pbr.get("baseColorFactor", [1., 1., 1., 1.])
        if (not isinstance(factor, (list, tuple)) or len(factor) != 4
                or any(type(c) not in (int, float) or not 0 <= c <= 1 for c in factor)):
            raise ValueError("Invalid source livery paint factor.")
        factor = list(factor)
        base = pbr.get("baseColorTexture")
        from glb_geometry import entry
        tex = entry(doc["textures"], layer["index"])
        ref = dict(index=len(result["textures"]), texCoord=layer["texCoord"])
        if layer.get("extensions"):
            ref["extensions"] = layer["extensions"]
        result["textures"].append(dict(tex, source=len(result["images"])))
        result["images"].append(PrintImage(i, layer, base, factor))
        result["materials"][i] = dict(material, _liveryPaint=factor, _liveryBase=base, _liveryChoice=choice,
            pbrMetallicRoughness=dict(pbr, baseColorFactor=[1., 1., 1., factor[3]], baseColorTexture=ref))
    return result


def _map_uv(doc, data, attrs, ref):
    import numpy as np
    from glb_geometry import rows
    from automotive import sampler_uv
    ch, offset, scale, angle = sampler_uv(ref)
    key = f"TEXCOORD_{ch}"
    if key not in attrs:
        raise ValueError(f"Printed surface lacks {key}. Refresh from the original source.")
    uv = np.asarray(rows(doc, data, attrs[key], "VEC2", (5126,)))
    c, s = np.cos(angle), np.sin(angle)
    uv = (uv * scale) @ np.array([[c, s], [-s, c]]) + offset
    if not np.all(np.isfinite(uv)):
        raise ValueError("Invalid source livery coordinates.")
    return uv


def _pixels(src, uv, sampler, lut):
    """Bilinear base sampling in linear light with the source addressing modes."""
    import numpy as np
    def axis(t, size, mode):
        t = t*size-.5
        a = np.floor(t)
        def address(x):
            if mode == 33071:
                return x.clip(0, size-1).astype(int)
            if mode == 33648:
                return (size-1-np.abs((x % (2*size)) - size + .5)+.5).astype(int)
            if mode != 10497:
                raise ValueError("Unsupported base texture addressing mode.")
            return (x % size).astype(int)
        return address(a), address(a+1), (t-a).astype("f")[:, None]
    x, X, dx = axis(uv[:,0], src.shape[1], sampler.get("wrapS", 10497))
    y, Y, dy = axis(uv[:,1], src.shape[0], sampler.get("wrapT", 10497))
    top = lut[src[y,x]]*(1-dx)+lut[src[y,X]]*dx
    bottom = lut[src[Y,x]]*(1-dx)+lut[src[Y,X]]*dx
    return top*(1-dy)+bottom*dy


def _project(canvas, base, recipe, doc, data, sampler, lut, encode):
    """Transfer a tiling diffuse through actual triangle pairs to the print atlas.

    Bound scratch space by chunking pixel/triangle pairs. Ignore zero-area
    print triangles. Their unprinted components retain the original UVs at import.
    """
    import numpy as np
    from glb_geometry import rows
    h, w = canvas.shape[:2]
    budget = max(1 << 20, w*h*32)
    for mesh in doc["meshes"]:
        for p in mesh["primitives"]:
            if p.get("material") != recipe.material:
                continue
            dst = _map_uv(doc, data, p["attributes"], recipe.layer)
            uv = _map_uv(doc, data, p["attributes"], recipe.base)
            indices = (np.asarray(rows(doc, data, p["indices"], "SCALAR", (5121,5123,5125)))
                       if "indices" in p else np.arange(len(uv)))
            if indices.size % 3 or indices.max() >= min(len(dst),len(uv)):
                raise ValueError("Invalid triangle indices in printed surface.")
            triangles = indices.reshape(-1,3)
            # Map whole repeated tiles back into the destination texture.
            t = dst[triangles]
            t = (t - np.floor(t.mean(axis=1))[:,None,:]) * [w,h] - .5
            v, a, b = t.transpose(1,0,2)
            ax, ay = (a-v).T
            bx, by = (b-v).T
            det = ax*by-ay*bx
            origin = np.ceil(t.min(1)).clip([0,0],[w,h]).astype(int)
            stop = (np.floor(t.max(1))+1).clip([0,0],[w,h]).astype(int)
            width, height = (stop-origin).T
            sizes = np.where(np.abs(det)>1e-10, width*height, 0)
            end = np.cumsum(sizes, dtype=np.int64)
            budget -= int(end[-1])
            if budget < 0:
                raise ValueError("Excessive overlap in the livery UV layout. Review the source UVs.")
            for start in range(0, int(end[-1]), 131072):
                at = np.arange(start, min(start+131072, end[-1]))
                j = np.searchsorted(end, at, side="right")
                delta = at - (end[j]-sizes[j])
                x = origin[j,0]+delta%width[j]
                y = origin[j,1]+delta//width[j]
                dx, dy = x-v[j,0], y-v[j,1]
                s = (dx*by[j]-dy*bx[j])/det[j]
                t = (dy*ax[j]-dx*ay[j])/det[j]
                mask = (s>=-1e-7)&(t>=-1e-7)&(s+t<=1.0000001)
                if not mask.any():
                    continue
                a0, a1, a2 = uv[triangles[j[mask]]].transpose(1,0,2)
                sample = a0+(a1-a0)*s[mask,None]+(a2-a0)*t[mask,None]
                canvas[y[mask],x[mask]] = encode(_pixels(base, sample, sampler, lut))


def render(source, doc, data, recipe, limit=None):
    """Flatten the active transparent print over the edited paint, once.

    Source image alpha is ink coverage, never transmission of the body.
    Output is opaque. Paint opacity, if edited, remains on the material.
    """
    import numpy as np
    from PIL import Image
    from automotive import sampler_uv
    from material_sources import image_bytes
    from glb_geometry import entry

    def load(ref, mode):
        tex = entry(doc["textures"], ref["index"])
        image = entry(doc["images"], tex["source"])
        if isinstance(image, PrintImage):
            raise ValueError("Recursive livery binding.")
        payload, ext = image_bytes(source, doc, data, image)
        if ext == "ktx2":
            raise ValueError("Livery conversion needs a decoded colour map.")
        with Image.open(BytesIO(payload)) as original:
            if limit:
                original.thumbnail((limit,limit), Image.Resampling.LANCZOS)
            return original.convert(mode)

    def encode(linear):
        a = linear.clip(0.,1.)
        return np.rint(255*np.where(a<=.0031308,12.92*a,1.055*a**(1/2.4)-.055)).astype("u1")
    if len(recipe.factor) != 4 or any(not isfinite(c) or not 0 <= c <= 1 for c in recipe.factor):
        raise ValueError("Invalid paint factor.")
    x = np.arange(256,dtype="f")/255
    lut = np.where(x<=.04045, x/12.92, ((x+.055)/1.055)**2.4)
    paint = np.asarray(recipe.factor[:3], dtype="f")
    ink = load(recipe.layer, "RGBA")
    w,h = ink.size
    result = np.empty((h,w,3), dtype="u1")
    if recipe.base:
        base = load(recipe.base, "RGB")
        if sampler_uv(recipe.base) == sampler_uv(recipe.layer):
            result[:] = np.asarray(base.resize((w,h), Image.Resampling.LANCZOS))
        else:
            tex = entry(doc["textures"], recipe.base["index"])
            sampler = entry(doc["samplers"], tex["sampler"]) if "sampler" in tex else {}
            result[:] = base.resize((1,1), Image.Resampling.BOX).getpixel((0,0))
            _project(result, np.asarray(base), recipe, doc, data, sampler, lut, encode)
    else:
        result.fill(255)
    for start in range(0,h,64):
        block = result[start:start+64]
        rgba = np.asarray(ink.crop((0,start,w,start+len(block))))
        coverage = rgba[:,:,3,None].astype("f")/255
        block[:] = encode(lut[block]*paint*(1-coverage)+lut[rgba[:,:,:3]]*coverage)
    return Image.fromarray(result)
