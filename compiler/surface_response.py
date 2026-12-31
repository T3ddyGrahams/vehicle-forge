"""Shared optical evidence for the Studio inspector, PBR viewport and native bake.

A GTA environment gain is not a Fresnel coefficient. Keep the two values
separate. Response estimates never modify diffuse radiance or coverage.
"""
import math
import re


# Source data remains available. These describe transfer limitations,
# not invalid inputs. Use the same severity in Review and Build output.
NATIVE_APPROXIMATIONS = frozenset({
    "cutout/culling uses native template",
    "Paint mask retained. Only the source scalar response can be transferred.",
    "Reflection, Fresnel and coat are combined in a single native response.",
})


def describe(material, row):
    meta = material.get("extras")
    meta = meta if isinstance(meta, dict) else {}
    shader = str(meta.get("sourceShader", "")).lower()
    samplers = meta.get("samplers", {})
    diffuse = samplers.get("diffusesampler", "") if isinstance(samplers, dict) else ""
    words = set(re.findall("[a-z]+", f"{row['name']} {diffuse}".lower()))
    parts = set(re.findall("[a-z]+", " ".join(row["meshes"]).lower()))
    role = row["role"]
    if role in ("glass", "light"):
        return "tinted glass" if role == "glass" and max(row["linear"][:3]) < 1 else role
    # The palette also tints stitches, badges, dashboards and leather.
    # A colour index alone is not evidence for an exterior paint shader.
    if row.get("sourcePaint", {}).get("channel") == 3 and shader.startswith("vehicle_tire"):
        return "wheel finish"
    if shader.startswith("vehicle_paint"):
        if role in ("metallic_paint", "clearcoat"):
            return role
        return "matte paint" if row["roughness"] >= .65 else "vehicle paint"
    if role in ("clearcoat", "paint", "metallic_paint", "chrome", "carbon", "rubber"):
        return role
    if role == "metal":
        return "polished metal" if row["roughness"] < .35 else "metal"
    if shader.startswith("vehicle_tire"):
        return "tyre"
    if row["metallic"] < .5:
        for category, tokens in (("leather", {"leather"}), ("fabric", {"carpet", "cloth", "fabric"}),
                                 ("carbon", {"carbon"}), ("plastic", {"plastic", "polymer"})):
            if words & tokens:
                return category
        if shader.startswith("vehicle_interior") or role == "interior":
            return "interior"
        # Context for diagnosis, never sufficient to classify a paint or a lamp.
        for category, tokens in (("brake", {"brake", "caliper", "disc"}),
                                 ("engine", {"engine", "motor"}), ("grille", {"grill", "grille"}),
                                 ("hood trim", {"bonnet", "hood"}), ("rear trim", {"boot", "tailgate"}),
                                 ("underbody", {"underbody", "undercarriage"})):
            if (parts | words) & tokens:
                return category
    return role


def response(material, row):
    """Describe the actual scalar or map. Preserve explicit zero, including zero masks."""
    from gta5_surface import native_surface, scalar
    kind = describe(material, row)
    pbr = material.get("pbrMetallicRoughness", {})
    extra = material.get("extras")
    extra = extra if isinstance(extra, dict) else {}
    ext = material.get("extensions", {})
    surface = material.get("_gtaSurface", {})
    role = row["role"]
    data = {"category": kind}
    if role == "light":
        return data
    if role != "glass" and surface.get("map"):
        data.update(basis="source map", intensity=surface.get("intensity", 1.))
        return data
    if role != "glass" and surface:
        _, pair = native_surface(surface, row["roughness"])
        if pair is not None:
            basis = next(k for k in ("intensity", "reflection", "fresnel") if k in surface)
            value = surface[basis] if surface.get("authoredIntensity") else pair[0]
            data.update(basis=basis, intensity=value)
            row["specular"] = value
            return data
    if ("metallicRoughnessTexture" in pbr or row.get("authoredEmission")
            or "explicit role override" in row["notes"] or material.get("_editedSurface")):
        return data
    # Retained paint masks have independent channel semantics. Only use
    # the documented scalar controls. Never bind a mask as diffuse or B/G.
    vectors = extra.get("vectors", {})
    if (row.get("sourcePaint") and extra.get("specularTexture")
            and extra.get("sourceShader", "").startswith("vehicle_paint")
            and role != "glass"):
        fresnel = scalar(vectors, "specularFresnel")
        strength = scalar(vectors, "specularIntensityMult")
        if fresnel is not None:
            data.update(fresnel=fresnel, packedResponse=True)
        if strength is not None:
            data.update(basis="paint scalar", intensity=strength, packedResponse=True)
            row["specular"] = strength
            row["notes"].append("Paint mask retained. Only the source scalar response can be transferred.")
            return data
    if not pbr or ("metallicFactor" not in pbr and "roughnessFactor" not in pbr):
        return data
    # glTF uses IOR 1.5 for an unspecified dielectric. The preview shader
    # uses 0.04 * gain for that lobe. The native scalar approximation stores
    # normal-incidence reflectance in R, not IOR or an environment multiplier.
    ior = ext.get("KHR_materials_ior", {}).get("ior", 1.5)
    if type(ior) not in (int, float) or not math.isfinite(ior) or ior < 1:
        return data
    strength = row["specular"]
    f0 = ((ior - 1) / (ior + 1)) ** 2 * strength
    # The existing packed metallic channel is authored data. Only an
    # otherwise empty dielectric input needs a generated reflectance.
    if row["metallic"] > 0:
        data.update(basis="metallic", intensity=row["metallic"])
        return data
    reflectance = f0
    if row["coat"]:
        reflectance += (1 - reflectance) * .04 * row["coat"]
    data.update(basis="estimated F0", intensity=reflectance, ior=ior)
    row["specular"] = f0 / .04
    return data
