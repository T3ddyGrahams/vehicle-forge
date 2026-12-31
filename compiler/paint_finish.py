"""Resolve paint once for Studio and the native rigid vehicle compiler.

A paired body shader is not two independent GGX lobes. Its two paint inputs
follow the same UVs and response in measured stock bodies. Bake a single
bounded highlight/width pair. Retain the source factors, swatch and UVs.
"""
import math
import re


PAINT_FINISHES = {
    "auto": "Automatic / Native quality",
    "glossy": "Glossy",
    "metallic": "Metallic",
    "pearlescent": "Pearlescent",
    "satin": "Satin",
    "matte": "Matte",
    "chrome": "Chrome",
    "carbon": "Carbon fibre",
    "source": "Source response",
}

CONTROLS = {"reflectionFactor", "fresnelFactor", "paintFinish"}
FACTORS = CONTROLS | {"metallicFactor", "roughnessFactor", "specularFactor",
                      "clearcoatFactor", "clearcoatRoughnessFactor"}
PAINT_ROLES = {"paint", "metallic_paint", "clearcoat"}
# Designer presets only. No fixed RGB or material identities. Reuse normal
# Studio role defaults for the metal and roughness axes where available.
# Role or (metalness, roughness), coat weight, coat width, reflection, Fresnel.
_PRESETS = {
    "glossy": ("paint", 1., .16, 1., 1.),
    "metallic": ("metallic_paint", 1., .16, 1., 1.),
    "pearlescent": ((.35, .22), 1., .12, 1., 1.),
    "satin": ((.1, .52), .4, .45, .55, .75),
    "matte": ("matte", 0., .85, .15, .5),
    "chrome": ("chrome", 0., .1, 1., 1.),
    "carbon": ("carbon", .7, .23, .6, .75),
}


def _extra(material):
    extra = material.get("extras")
    return extra if isinstance(extra, dict) else {}


def _words(material):
    return set(re.findall("[a-z]+", material.get("name", "").casefold()))


def _evidence(material, edit, override):
    """Require a surface-level paint signal, not colour, a mesh name or metallic alone."""
    if override is not None and override not in PAINT_ROLES:
        return None
    pbr = material.get("pbrMetallicRoughness", {})
    ext = material.get("extensions", {})
    layer = material.get("_gtaSurface", {})
    tex = edit.get("textures", {})
    if (edit.get("alphaMode", material.get("alphaMode", "OPAQUE")) != "OPAQUE"
            or edit.get("baseColorFactor", pbr.get("baseColorFactor", [1]*4))[3] != 1
            or material.get("_lightMask") or material.get("_glassCoverage")
            or ext.keys() & {"KHR_materials_transmission", "KHR_materials_unlit"}
            or any(key in ext.get("KHR_materials_clearcoat", {}) for key in
                   ("clearcoatTexture", "clearcoatNormalTexture", "clearcoatRoughnessTexture"))
            or any(edit.get("emissiveFactor", material.get("emissiveFactor", ())))
            or tex.get("emissiveTexture", material.get("emissiveTexture")) is not None
            or tex.get("metallicRoughnessTexture", pbr.get("metallicRoughnessTexture")) is not None
            or tex.get("specularTexture", layer.get("map", ext.get(
                "KHR_materials_specular", {}).get("specularTexture"))) is not None):
        return None
    # A print with known alpha is separable. An arbitrary textured surface
    # may have trim, engine hardware or decals baked into its base colour.
    extra = _extra(material)
    if (tex.get("baseColorTexture", pbr.get("baseColorTexture")) is not None
            and "_liveryChoice" not in material and not extra.get("liveries")):
        return None
    if override in PAINT_ROLES:
        return "explicit paint role"
    shader = str(extra.get("sourceShader", "")).lower()
    if shader:
        if not shader.startswith("vehicle_paint"):
            return None
        selector = extra.get("resolvedPaint")
        if isinstance(selector, dict):
            return "source paint channel" if selector.get("channel") in (0, 1) else None
        return "printed paint" if extra.get("liveries") else None
    words = _words(material)
    if (words & {"wheel", "rim", "tire", "tyre", "rubber", "leather", "interior",
                 "seat", "engine", "brake", "glass", "decal", "logo", "trim"}):
        return None
    if words & {"paint", "carpaint", "bodypaint", "pearlescent"}:
        return "paint label"
    return None


def editable(material, edit, override=None):
    if edit.get("paintFinish") == "source" or not _evidence(material, edit, override):
        return False
    # Standard opaque shaders can retain a gain above one. Normalized
    # two-channel paint masks cannot, so leave this authoring path intact.
    gain = edit.get("specularFactor", material.get("_gtaSurface", {}).get("intensity", 1.))
    return gain <= 1.


def ink_layer(material):
    """Find source coverage in the UV space already chosen by the compositor."""
    choice = material.get("_liveryChoice")
    if not choice:
        return None
    layer = _extra(material)["liveries"][choice - 1]
    ref = material["pbrMetallicRoughness"]["baseColorTexture"]
    return dict(ref, index=layer["index"])


def _collapse(metal, rough, spec, reflection, fresnel, coat, coat_rough, dielectric, gta):
    """Single highlight approximation. R is linear response, G is lobe width.

    Preserve a GTA scalar highlight as a direct gain. glTF supplies a
    dielectric scale instead. The environment and coat use the remaining
    reflectance, with the cosine-weighted Schlick integral (1/21) for the
    angular contribution that cannot be carried as an independent control.
    GTA exponents are normalized to glTF perceptual roughness on import.
    Bake the energy-weighted microfacet alpha (roughness squared) in G.
    On a matched colour, low G preserves scene detail in a gloss finish,
    while storing the perceptual value directly produces a satin blur.
    """
    direct = spec if gta else (metal + (1.-metal)*dielectric)*spec
    angular = fresnel / 21.
    environment = reflection * (metal + (1.-metal) * (dielectric + (1.-dielectric)*angular))
    # There is no independent environment slot. Use the same weight for
    # direct and image lighting, so a unit sun gain does not erase the
    # user's reflection and metal controls when the input is quantized.
    body = (direct + environment) * .5
    film = coat * (.04 + .96*angular)
    response = film + (1.-film)*body
    amount = film / response if response else 0.
    width = (1.-amount)*rough*rough + amount*coat_rough*coat_rough
    return [response, width]


def resolve(material, row, override=None):
    """Expose the same non-destructive edit recipe and decision on every LOD."""
    from gta5_surface import scalar
    from material_edits import PRESETS

    edit = material.get("_paintEdit", {})
    if row["role"] in ("light", "glass") or row["shader"] != "412da645":
        return
    evidence = _evidence(material, edit, override)
    if not evidence:
        return
    mode = edit.get("paintFinish", "auto")
    extra = _extra(material)
    vectors = extra.get("vectors", {})
    pbr = material.get("pbrMetallicRoughness", {})
    ext = material.get("extensions", {})
    gta = str(extra.get("sourceShader", "")).startswith("vehicle_paint")
    params = ext.get("KHR_materials_clearcoat", {})
    spec = scalar(vectors, "specularIntensityMult") if gta else None
    reflective = scalar(vectors, "reflectivePower") if gta else None
    fresnel = scalar(vectors, "specularFresnel") if gta else None
    words = _words(material)
    default = "metallic_paint" if words & {"metallic", "flake"} else "paint"
    metal, rough = PRESETS[default]
    metal = pbr.get("metallicFactor", metal)
    rough = pbr.get("roughnessFactor", rough)
    strength = ext.get("KHR_materials_specular", {}).get("specularFactor", 1.)
    quiet = (words & {"satin", "matte", "matt", "flat"} or rough >= .65 or spec == 0
             or reflective == 0 or strength == 0)
    coat = params.get("clearcoatFactor", 0. if quiet else 1.)
    coat_rough = params.get("clearcoatRoughnessFactor", .16)
    reflection = 1. if reflective is None else min(reflective, 1.)
    fresnel = 1. if fresnel is None else min(fresnel, 1.)
    if mode in _PRESETS:
        base, coat, coat_rough, reflection, fresnel = _PRESETS[mode]
        metal, rough = PRESETS[base] if isinstance(base, str) else base
    direct_gain = gta and spec is not None and mode == "auto"
    spec = edit.get("specularFactor", strength if spec is None else spec)
    reflection = edit.get("reflectionFactor", reflection)
    fresnel = edit.get("fresnelFactor", fresnel)
    coat = edit.get("clearcoatFactor", coat)
    coat_rough = edit.get("clearcoatRoughnessFactor", coat_rough)
    metal = edit.get("metallicFactor", metal)
    rough = edit.get("roughnessFactor", rough)
    finish = row["paintFinish"] = dict(mode=mode, evidence=evidence, mapped=False,
        reflectionFactor=reflection, fresnelFactor=fresnel, clearcoatRoughnessFactor=coat_rough)
    if mode == "source" or spec > 1:
        return
    if mode == "auto" and quiet and not (set(edit) & (FACTORS-{"paintFinish"})):
        row["notes"].append("Kept the source's subdued paint response.")
        return
    ior = ext.get("KHR_materials_ior", {}).get("ior", 1.5)
    if type(ior) not in (int, float) or not math.isfinite(ior) or ior < 1:
        return
    dielectric = ((ior - 1)/(ior + 1))**2
    channels = _collapse(metal, rough, spec, reflection, fresnel, coat, coat_rough, dielectric, direct_gain)
    finish.update(mapped=True, channels=channels)
    if ink_layer(material):
        # Opaque ink is dielectric below the same top film. It neither
        # consumes the paint channel nor inherits metallic flakes.
        finish["inkChannels"] = _collapse(0., rough, 1., reflection, fresnel, coat, coat_rough, .04, False)
    if override is None and row["role"] not in PAINT_ROLES:
        row["role"] = "metallic_paint" if metal > .1 else "paint"
        row["surfaceResponse"]["category"] = row["role"]
    # A two-layer shader alone cannot select an exterior paint part. Keep
    # baked paint off the opaque black trim stream, even on a supported donor.
    row.update(metallic=metal, roughness=rough, specular=spec, coat=coat)
    row["notes"].append("Reflection, Fresnel and coat are combined in a single native response.")
    if mode == "pearlescent" or words & {"pearl", "pearlescent", "candy"}:
        row["notes"].append("Layered gloss approximation. No independent colour-shift layer.")


def packed(finish, ink=None):
    """Bake only linear channels. Alpha of the original print is fractional ink coverage."""
    from native_materials import solid_png
    base = finish["channels"]
    if ink is None:
        return solid_png([*(round(255*v) for v in base), 0, 255])
    from io import BytesIO
    from PIL import Image
    with Image.open(BytesIO(ink)) as image:
        a = image.convert("RGBA").getchannel("A")
    blend = [a.point([round((255-t)*x + t*y) for t in range(256)])
             for x,y in zip(base, finish["inkChannels"], strict=True)]
    buf = BytesIO()
    Image.merge("RGBA", (*blend, Image.new("L", a.size), Image.new("L", a.size, 255))).save(
        buf, format="PNG", compress_level=1)
    return buf.getvalue()


def scaled_normal(data, scale):
    """Fold tangent-space normal scale into a linear XY map for paired shaders.

    Only used after decoding the same supported XY layouts as the ordinary
    material. Normalize in tangent space. Work in strips for large sources.
    """
    if scale == 1 or data is None:
        return data
    from io import BytesIO
    import numpy as np
    from PIL import Image
    if type(scale) not in (int, float) or not math.isfinite(scale):
        raise ValueError("Invalid normal map scale.")
    with Image.open(BytesIO(data)) as original:
        image = original.convert("RGBA")
    w, h = image.size
    for start in range(0, h, 64):
        pixels = np.array(image.crop((0, start, w, min(h, start + 64))))
        xy = pixels[:, :, :2].astype("f") / 127.5 - 1.
        z2 = np.maximum(0., 1. - (xy**2).sum(axis=2))
        xy *= scale
        norm = np.sqrt((xy**2).sum(axis=2) + z2)
        xy /= np.maximum(1e-8, norm[:, :, None])
        pixels[:, :, :2] = np.rint((xy+1.)*127.5).clip(0,255)
        image.paste(Image.fromarray(pixels), (0,start))
    out = BytesIO()
    image.save(out, format="PNG", compress_level=1)
    return out.getvalue()
