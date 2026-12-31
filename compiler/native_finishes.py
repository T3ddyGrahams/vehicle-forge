"""Source-driven opaque finish selection for the native rigid vehicle layout.

The separately instanced wheel shader cannot be spliced into a skinned
drawable. Its two sets of surface inputs also occur on the native rigid
vehicle permutations. Check their layout, then drive both layers from the
same source UVs and maps. No stock texture payloads are copied.
"""
from functools import lru_cache

LAYERS = {"4aa38282", "476ac73a"}
COLOUR = {"346394ea", "7d4f12e2"}
SPECULAR = {"4d56d7fe", "2bb2ede8"}
NORMAL = {"84c69350", "58b6e707"}
AUX = {"7485dafb", "cc155f4b"}
# Rigid vehicle part and secondary masks. The two stock Base wheel
# assemblies agree on both words for all 352 part-239 samples each.
# Verified 1.0.2.1 rigid body layout. The previous 0x41 part suppressed
# dry reflections even with both sampler pairs wired. 0xe0 occurs on six
# stock body drawables and restored detail in a one-byte comparison.
# Only classified opaque black layers use it. Keep the source response,
# respray selectors and dedicated rim stream independent.
MASKS = {
    # Channel 1 alpha selects the main body (entry zero in each verified
    # vehicle colour table). The secondary mask is independent of part ID.
    "primary": (bytes.fromhex("ffffff00"), bytes.fromhex("ff80ff3f")),
    "rim": (bytes.fromhex("4b0000ef"), bytes.fromhex("9880803f")),
    "gloss": (bytes.fromhex("ed0000e0"), bytes.fromhex("4080ff3f")),
}


def classify_finishes(appearance, root):
    """A recovered constant and an equivalent image use the same material.

    Accept source swatches and measured, neutral part matches only. Missing
    data alone, glass-edge estimates, manual edits and plain glTF are not evidence.
    """
    from gta5_surface import diffuse_constant
    from PIL import Image

    @lru_cache(maxsize=None)
    def ranges(index):
        image = appearance["textures"][index]["source"]
        with Image.open(root/appearance["images"][image]["path"]) as im:
            return im.convert("RGBA").getextrema()

    @lru_cache(maxsize=None)
    def black_substrate(index):
        # A BC colour endpoint can survive in a single corner block of an
        # otherwise constant map. Do not rewrite any pixels, even in this
        # block. Only choose the layout, and only if the final mip is black.
        if ranges(index)[3] != (255, 255):
            return False
        image = appearance["textures"][index]["source"]
        with Image.open(root/appearance["images"][image]["path"]) as im:
            w, h = im.size
            if min(w, h) <= 4 or w % 4 or h % 4:
                return False
            rgb = im.convert("RGB")
            box = rgb.getbbox()
            if not box:
                return True
            x, y, right, bottom = box
            if not ((right <= 4 or x >= w - 4) and (bottom <= 4 or y >= h - 4)):
                return False
            # Reject sparse marks on small textures too. The full-colour
            # upper bound must round to zero for every channel of a box mip.
            return 2 * 16 * max(v for _, v in ranges(index)[:3]) < w * h

    for m, row in zip(appearance["materials"], appearance["automotive"], strict=True):
        s = m.get("_gtaSurface", {})
        pbr = m.get("pbrMetallicRoughness", {})
        diffuse = pbr.get("baseColorTexture")
        if (row["shader"] != "412da645" or m.get("alphaMode","OPAQUE") != "OPAQUE"
                or s.get("reflection", 0) <= 0 or s.get("intensity", 1) == 0
                or s.get("authoredIntensity") or "fresnel" in s or m.get("_editedSurface")
                or m.get("emissiveTexture") or m.get("extensions")
                or pbr.get("metallicRoughnessTexture")
                or "explicit role override" in row["notes"]):
            continue
        # Opaque door/bonnet returns can carry the palette colour even
        # though they do not use the exterior paint shader. A neutral source
        # swatch in the linear segment of sRGB can also be measured on the
        # same part. Retain its exact value. Never change colour or exposure.
        extra = m.get("extras")
        value = pbr.get("baseColorFactor")
        dark_solid = (not diffuse and isinstance(extra, dict) and value is not None
                      and len(value) == 4 and value[3] == 1
                      and 0 <= value[0] == value[1] == value[2] <= .0031308
                      and s.get("missingSpecular") and "map" not in s
                      and (m.get("_surfaceApproximation") and extra.get("sourceShader","").startswith("vehicle_mesh")
                           or row.get("sourcePaint") and extra.get("sourceShader","").startswith("vehicle_shuts")))
        if row.get("sourcePaint") and not dark_solid:
            continue
        edge_block = False
        if diffuse:
            if ranges(diffuse["index"]) != ((0,0), (0,0), (0,0), (255,255)):
                extra = m.get("extras")
                if (not s.get("missingSpecular") or not isinstance(extra, dict)
                        or not extra.get("sourceShader", "").startswith("vehicle_mesh")
                        or row["role"] in ("rubber", "interior")
                        or not black_substrate(diffuse["index"])):
                    continue
                edge_block = True
        else:
            extra = m.get("extras")
            if not isinstance(extra, dict) or not extra.get("sourceShader", "").startswith("vehicle_"):
                continue
            binding = extra.get("samplerBindings", {}).get("diffusesampler", {})
            colour = diffuse_constant(m)
            if (binding.get("status") != "missing" or "texture" in binding
                    or not (dark_solid or (colour == [0., 0., 0., 1.] and value == colour))
                    or m.get("_trimApproximation") or m.get("_editedSurface")
                    or row["role"] in ("rubber", "interior")
                    or extra["sourceShader"].startswith(("vehicle_tire", "vehicle_interior", "vehicle_paint"))):
                continue
        if "map" in s:
            # A zero response in the source must survive. Do not discard
            # unusual/specifically weighted dot products on this permutation.
            r, g, *_ = ranges(s["map"]["index"])
            if (not r[1] or not g[1] or s.get("mask",[1,0,0]) != [1,0,0]
                    or s.get("intensity",1) != 1):
                continue
        elif not s.get("missingSpecular"):
            continue
        if s.get("bumpiness", 1) != 1 or m.get("normalTexture",{}).get("scale", 1) != 1:
            continue
        if dark_solid:
            row["notes"].append("Reflective neutral trim. Preserve the source swatch on both native layers.")
        elif not diffuse:
            row["notes"].append("Explicit opaque black source swatch. Retain the same native layers as a resolved black image.")
        if edge_block:
            row["notes"].append("One corner block differs from black. Preserve the full opaque image on both layers.")
        row["shader"] = "4aa38282"
        row["surfaceProfile"] = "nativeTwoLayer"
        row["notes"].append("Reflective dark substrate. Use the rigid rim mask on rim primitives only.")
        if "map" not in s:
            row["notes"].append("Missing specular image. Only the source scalar response is available.")


def rim_primitives(assembly):
    return {(p["node"], p["primitive"]) for corner in (getattr(assembly,"diagnostics",None) or {}).values()
            for p in corner["primitives"] if p["families"] == ["rims"]}


def finish_streams(channels, finish, count):
    payload = {}
    for slot, value in zip((1,12), MASKS[finish]):
        if channels.get(slot, ())[1:3] != (4,0x26):
            raise ValueError("Incompatible rigid vehicle material channels")
        payload[slot] = value * count
    if 13 in channels:
        if channels[13][1:3] != (4,0x26):
            raise ValueError("Incompatible third vehicle colour stream")
        payload[13] = bytes.fromhex("ff000000") * count
    return payload


def sampler_objects(f, shader):
    slots = f.ptr(shader["record_off"]+16)
    return {t["param_hash"]:f.ptr(slots+8*t["param"]) for t in shader["textures"]}


def neutral_auxiliary(f, shaders):
    """Find a stock no-overlay binding shared by both auxiliary inputs.

    Use a matching native object from this same fragment, with the right
    type and lifetime. Do not assume slot numbers or manufacture a resource.
    """
    from reference_data import texture_name_hash
    candidates = {}
    for shader in shaders:
        if not shader["textures"]:
            continue
        slots = sampler_objects(f, shader)
        if not AUX <= slots.keys():
            continue
        keys = {texture_name_hash(f, slots[k]) for k in AUX}
        if len(keys) == 1:
            candidates[next(iter(keys))] = {k:slots[k] for k in AUX}
    return next(iter(candidates.values())) if len(candidates) == 1 else {}
