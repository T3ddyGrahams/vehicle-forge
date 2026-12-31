"""Classify glTF inputs in linear space. Native part numbers belong to a donor profile."""
import math
import re

ROLES = {"glass", "light", "accent", "rubber", "carbon", "interior", "metal",
         "paint", "clearcoat", "metallic_paint", "gloss", "matte", "chrome"}


def unit(x):
    if not isinstance(x, (float, int)) or not 0 <= x <= 1:
        raise ValueError("invalid glTF unit factor")
    return x


def sampler_uv(ref):
    """Use the glTF extension override in classification, comparison and baking."""
    transform = ref.get("extensions", {}).get("KHR_texture_transform", {})
    channel = transform.get("texCoord", ref.get("texCoord", 0))
    if type(channel) is not int or channel < 0:
        raise ValueError("Invalid texture coordinate index")
    return (channel, tuple(transform.get("offset", (0, 0))),
            tuple(transform.get("scale", (1, 1))), transform.get("rotation", 0))


def classify(m, meshes=(), override=None, *, source_lamp=False):
    p = m.get("pbrMetallicRoughness", {})
    ext = m.get("extensions", {})
    rgb = list(map(unit, p.get("baseColorFactor", [1]*4)))
    if len(rgb) != 4:
        raise ValueError("expected RGBA")
    metallic = unit(p.get("metallicFactor", 1))
    rough = unit(p.get("roughnessFactor", 1))
    coat = unit(ext.get("KHR_materials_clearcoat", {}).get("clearcoatFactor", 0))
    transmission = unit(ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0))
    spec = unit(ext.get("KHR_materials_specular", {}).get("specularFactor", 1))
    strength = ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
    if not math.isfinite(strength) or strength < 0:
        raise ValueError("invalid emission strength")
    emission = [unit(x)*strength for x in m.get("emissiveFactor", [0]*3)]
    if len(emission) != 3:
        raise ValueError("expected emissive RGB")
    names = [m.get("name", ""), *meshes]
    words = set(re.findall("[a-z]+", " ".join(names).lower()))
    textures = {k:sampler_uv(v)[0] for src in (m,p,*ext.values()) if isinstance(src,dict)
                for k,v in src.items() if k.endswith("Texture") and isinstance(v,dict)}
    notes = []
    alpha = m.get("alphaMode","OPAQUE")
    if alpha == "BLEND" or transmission:
        role = "glass"
    elif any(emission):
        role = "light"
        if not source_lamp and not words & {"light","lights","headlight","taillight","lamp","led"}:
            notes.append("explicit emission without a lamp hint; check decorative intent")
    elif coat:
        role = "clearcoat"
    elif m.get("_wheelCoating") and metallic < .5:
        role = "gloss" if rough < .4 else "matte"
    elif words & {"rubber","tire","tyre"} and metallic < .5:
        role = "rubber"
    elif "carbon" in words and metallic < .9:
        role = "carbon"
    elif words & {"seat","interior","dashboard"} and rough > .35:
        role = "interior"
    elif rough < .65 and (words & {"paint","carpaint","body","bodywork"} or
                          (.1 < metallic < .5 and .2 < rough < .5 and max(rgb[:3]) > 0)):
        role = "metallic_paint" if metallic > .1 else "paint"
    elif metallic >= .75:
        role = "chrome" if rough < .2 else "metal"
    elif max(rgb[:3])-min(rgb[:3]) > .2:
        role = "accent"
    else:
        role = "gloss" if rough < .4 else "matte"
    if override is None:
        hints = set(re.findall("[a-z]+", names[0].lower()))
        groups = ({"glass", "window", "windscreen"}, {"chrome", "metal"},
                  {"tire", "tyre", "rubber"}, {"paint", "carpaint"}, {"plastic"})
        if sum(bool(hints & group) for group in groups) > 1:
            notes.append(f"Conflicting material hints. Check the inferred {role} role")
        elif hints & {"plastic", "rubber", "tire", "tyre"} and role in {"metal", "chrome"}:
            notes.append("Metallic response conflicts with a nonmetal material hint")
    if override is not None:
        if override not in ROLES or (override=="light" and not any(emission)
                                     and not (m.get("_authoredEmission") and "emissiveFactor" in m)):
            raise ValueError("invalid automotive override")
        role = override
        notes.append("explicit role override")
    # Studio approximates transmitted light on an otherwise opaque sheet.
    # Resolve the same scalar once for the inspector, preview and native bake.
    # BLEND (including GTA-V's texture alpha), masks and authored tint win.
    if (role == "glass" and alpha == "OPAQUE" and rgb[3] == 1.
            and not m.get("_authoredOpacity") and not m.get("opacityTexture") and not m.get("_glassCoverage")):
        optics = ext.get("KHR_materials_transmission", {})
        rgb[3] = 1. - .84 * optics.get("transmissionFactor", .8)
    if any(emission) and role != "light":
        notes.append("emission omitted for "+role)
    if alpha == "MASK" or m.get("doubleSided"):
        notes.append("cutout/culling uses native template")
    if m.get("_surfaceApproximation"):
        notes.append("Missing neutral input. Colour estimated from a uniform source swatch on the same part with matching shader parameters.")
    if m.get("_trimApproximation"):
        notes.append("Missing trim texture. Tint estimated from adjoining opaque trim at the glass edge.")
    surface = m.get("_gtaSurface")
    if surface is not None:
        if surface.get("missingSpecular"):
            notes.append("Missing source specular texture "+surface["missingSpecular"])
        if surface.get("map"):
            textures["specularTexture"] = sampler_uv(surface["map"])[0]
        if "intensity" in surface:
            spec = surface["intensity"]
    for key in textures:
        if key=="normalTexture":
            if textures[key]!=0:
                notes.append(f"Normal map requests TEXCOORD_{textures[key]}. Native detail tiers share one transformed UV set.")
            continue
        if surface is not None and key=="specularTexture":
            continue
        if key not in ("baseColorTexture","metallicRoughnessTexture","emissiveTexture"):
            notes.append(key+" not bound by reference material profile")
    for key in ext:
        if key != "KHR_materials_emissive_strength":
            notes.append(key+" has no exact native scalar mapping")
    paint = m.get("extras", {})
    resolved = paint.get("resolvedPaint") if isinstance(paint, dict) else None
    row = dict(name=names[0], meshes=list(meshes), role=role, linear=rgb, metallic=metallic,
                **({"sourcePaint": resolved} if resolved else {}),
                **({"authoredEmission": True} if m.get("_authoredEmission") else {}),
                roughness=rough, specular=spec, coat=coat, emission=emission, textures=textures,
                shader={"glass":"fa9cc069","light":"5a693bbe"}.get(role,"412da645"), notes=notes)
    from surface_response import response
    row["surfaceResponse"] = response(m, row)
    if "_liveryChoice" in m:
        row["liveryChoice"] = m["_liveryChoice"]
        notes.append(f"Original livery {m['_liveryChoice']} over paint on UV {textures['baseColorTexture']}.")
    if resolved:
        from native_materials import srgb
        row["activeFactorSRGB"] = [srgb(x) for x in m.get("_liveryPaint", rgb)[:3]]
    from paint_finish import resolve
    resolve(m, row, override)
    return row


def plan(doc, overrides=None):
    overrides = overrides or {}
    materials = doc.get("materials", [])
    used = [[] for _ in materials]
    from source_lamps import gta5_lamp_role, gta5_lighting, source_channel
    gta = gta5_lighting(doc)
    tagged=set()
    untagged=set()
    for i, mesh in enumerate(doc.get("meshes", [])):
        for prim in mesh["primitives"]:
            if "material" in prim:
                used[prim["material"]].append(str(i)+" "+mesh.get("name",""))
                if gta:
                    channel = source_channel(prim, gta5_lighting(doc, prim))
                    if gta5_lamp_role(channel, True):
                        tagged.add(prim["material"])
                    else:
                        untagged.add(prim["material"])
    names = [m.get("name","") for m in materials]
    if any(not k or names.count(k)!=1 for k in overrides):
        raise ValueError("unresolved or ambiguous material override")
    # A channel is a lamp hint, not proof of a working switch. Keep mixed slots under review.
    lamps=tagged-untagged
    return [classify(m, used[i], overrides.get(names[i]),source_lamp=i in lamps) for i,m in enumerate(materials)]


def graphite_profile(rows):
    """Select only measured paint matches. Other colours retain the imported diffuse."""
    from native_materials import srgb
    slots=[i for i,r in enumerate(rows) if r["role"] in ("paint","metallic_paint","clearcoat")
           and not r.get("sourcePaint") and not r.get("paintFinish", {}).get("mapped")
           and not r["textures"] and max(abs(srgb(c)-38) for c in r["linear"][:3])<=3]
    if not slots:
        return None
    return dict(profile="graphite_1_0_2_1",material_count=len(rows),
                material_indices=slots,linear_rgb=rows[slots[0]]["linear"][:3])


def relative_parts(rows):
    # Profile 1.0.2.1. Stable across all 17 reference palettes.
    parts = {}
    for i,r in enumerate(rows):
        if r["textures"] or max(r["linear"][:3]) != 0:
            continue
        if r["role"] in ("gloss","carbon") and r["roughness"] <= .12 and r["specular"] > 0:
            parts[i] = 65
    return parts
