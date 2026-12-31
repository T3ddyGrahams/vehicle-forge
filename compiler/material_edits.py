"""Apply project-owned material edits to normalized glTF without mutating imported assets.

The renderer requests preview=True. Native compilation always starts from the same
source with preview=False, before sampler qualification and LOD selection.
"""
from copy import deepcopy

from glb_geometry import entry
from paint_finish import CONTROLS, FACTORS, PAINT_FINISHES, editable

_PBR = {"baseColorFactor", "metallicFactor", "roughnessFactor"}
_PBR_MAPS = {"baseColorTexture", "metallicRoughnessTexture"}
_MAPS = _PBR_MAPS | {"normalTexture", "emissiveTexture", "specularTexture",
                     "clearcoatTexture", "occlusionTexture", "opacityTexture"}
_COAT = {"clearcoatFactor", "clearcoatRoughnessFactor"}
_PREVIEW = _COAT | {"alphaCutoff", "doubleSided", "occlusionStrength", "specularColorFactor",
                    "clearcoatTexture", "occlusionTexture", "opacityTexture"}
_PROPERTIES = CONTROLS | (_PREVIEW - _MAPS) | _PBR | {"useRoleDefaults", "normalScale", "specularFactor", "emissiveFactor",
                                          "emissiveStrength", "alphaMode", "uvScale", "uvOffset", "textures"}
_LIMITS = {"emissiveStrength": (0, 1024), "normalScale": (0, 16),
           "uvOffset": (-1024, 1024), "uvScale": (.001, 1024)}
_VECTORS = {"baseColorFactor": 4, "emissiveFactor": 3, "specularColorFactor": 3,
            "uvScale": 2, "uvOffset": 2}


# These are Studio's authored finish presets, not native shader names or donor defaults.
# Only new, explicit choices opt into these values. Older role-only projects stay intact.
PRESETS = {"chrome":(1.,.1),"rubber":(0.,.85),"metal":(.9,.38),"glass":(0.,.08),
           "matte":(0.,.85),"gloss":(0.,.15),"paint":(0.,.26),"metallic_paint":(.55,.25),
           "interior":(0.,.76),"carbon":(.15,.38),"clearcoat":(.1,.18)}


def effective_role(material, edit, override):
    """Match the glass / emission precedence in automotive.classify before sampler filtering."""
    if override is not None:
        return override
    ext = material.get("extensions", {})
    alpha = edit.get("alphaMode", material.get("alphaMode"))
    if alpha == "BLEND" or ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0):
        return "glass"
    strength = ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
    if any(edit.get("emissiveFactor", material.get("emissiveFactor", ()))) and edit.get("emissiveStrength", strength) > 0:
        return "light"
    return None


def preview_only(material, edit, role=None):
    """The native specular slot accepts either a GTA response or glTF B/G."""
    keys = set(edit) | set(edit.get("textures", {}))
    ignored = keys & _PREVIEW
    role = effective_role(material, edit, role)
    if role == "glass" and edit.get("alphaMode", material.get("alphaMode")) != "MASK":
        ignored.discard("opacityTexture")
    mode = edit.get("alphaMode")
    if mode == "MASK" or (mode and (mode == "BLEND") != (role == "glass")):
        ignored.add("alphaMode")
    surface = material.get("_gtaSurface")
    if surface is None or role in ("light", "glass"):
        ignored.update(keys & {"specularFactor", "specularTexture"})
    else:
        mapped = edit.get("textures", {}).get("specularTexture", surface.get("map")) is not None
        if mapped or "specularFactor" in edit or surface.keys() & {"intensity", "reflection", "fresnel"}:
            ignored.update(keys & {"metallicFactor", "metallicRoughnessTexture"})
        if mapped:
            ignored.update(keys & {"roughnessFactor"})
    if editable(material, edit, role):
        ignored.difference_update(FACTORS)
    else:
        ignored.update(keys & (CONTROLS - {"paintFinish"}))
    return sorted(ignored)


def _mapping(value):
    if not isinstance(value, dict):
        raise ValueError("Material edits must use an object.")
    return value


def _number(key, value, limits):
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{key} must be a finite value between {low} and {high}.")


def _vector(key, value, n, limits=(0, 1)):
    if not isinstance(value, (list, tuple)) or len(value) != n:
        raise ValueError(f"{key} requires {n} numbers.")
    for x in value:
        _number(key, x, limits)


def _validate(material, edit):
    for key, value in _mapping(edit).items():
        if key not in _PROPERTIES:
            raise ValueError(f"Unknown material property {key}.")
        if key == "textures":
            if set(_mapping(value)) - _MAPS:
                raise ValueError("Unknown material texture slot.")
        elif key == "paintFinish":
            if not isinstance(value, str) or value not in PAINT_FINISHES:
                raise ValueError("Invalid paint finish.")
        elif key == "alphaMode":
            if value not in ("OPAQUE", "BLEND", "MASK"):
                raise ValueError("Invalid material alpha mode.")
        elif key in ("doubleSided", "useRoleDefaults"):
            if type(value) is not bool:
                raise ValueError(f"{key} must be a boolean.")
        elif key in _VECTORS:
            _vector(key, value, _VECTORS[key], _LIMITS.get(key, (0, 1)))
        elif key == "specularFactor" and "_gtaSurface" in material:
            _number(key, value, (0, 64))
        else:
            _number(key, value, _LIMITS.get(key, (0, 1)))


def _extension(material, name):
    return material.setdefault("extensions", {}).setdefault("KHR_materials_" + name, {})


def _slot(material, key):
    if key in _PBR_MAPS:
        return material.setdefault("pbrMetallicRoughness", {}), key
    if key == "clearcoatTexture":
        return _extension(material, "clearcoat"), key
    if key == "specularTexture":
        if "_gtaSurface" in material:
            return material["_gtaSurface"], "map"
        return _extension(material, "specular"), key
    return material, key


def _texture(doc, value, original_count, embedded, preview, attach):
    if type(value) is int and 0 <= value < original_count:
        texture = doc["textures"][value]
        entry(doc.get("images", []), texture.get("source"))
        return value
    if not isinstance(value, str) or not value.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
        raise ValueError("Use a source texture or an embedded PNG or JPEG.")
    image = {"uri": value}
    if value not in embedded:
        from material_sources import image_bytes, MAX_TEXTURE_BYTES
        if len(value) > ((MAX_TEXTURE_BYTES + 2) // 3) * 4 + 24:
            raise ValueError("Replacement texture exceeds the encoded image limit.")
        if not preview:
            # Interactive edits avoid decoding every image on each slider movement.
            _, ext = image_bytes(None, doc, b"", image)
            if ext != ("png" if value.startswith("data:image/png;") else "jpg"):
                raise ValueError("Replacement texture and declared media type do not match.")
        embedded[value] = None
    if attach and embedded[value] is None:
        images = doc.setdefault("images", [])
        textures = doc.setdefault("textures", [])
        embedded[value] = len(textures)
        textures.append({"source": len(images)})
        images.append(image)
    return embedded[value]


def _change(material, values, textures):
    surface = material.get("_gtaSurface")
    if surface and "map" in surface:
        # GTA normalization may alias extras.specularTexture to the effective map.
        surface["map"] = deepcopy(surface["map"])
    pbr = material.get("pbrMetallicRoughness", {})
    primary = (pbr.get("baseColorTexture") or pbr.get("metallicRoughnessTexture")
               or material.get("emissiveTexture") or (surface or {}).get("map")
               or material.get("normalTexture") or {})
    coords = {k: v for k, v in primary.items() if k in ("texCoord", "extensions")}
    for key, index in textures.items():
        parent, name = _slot(material, key)
        if index is None:
            parent.pop(name, None)
        else:
            # Keep existing per-map settings. Newly attached samplers inherit the
            # primary UV set and transform instead of silently falling back to UV0.
            parent.setdefault(name, deepcopy(coords))["index"] = index
        if key == "specularTexture" and surface is not None:
            surface.pop("missingSpecular", None)
        if key == "normalTexture" and index is None and surface is not None:
            surface.pop("bumpiness", None)
    if "uvOffset" in values or "uvScale" in values:
        groups = [material, material.get("pbrMetallicRoughness", {})]
        groups.extend(material.get("extensions", {}).values())
        refs = [ref for group in groups if isinstance(group, dict)
                for key, ref in group.items() if key in _MAPS and isinstance(ref, dict)]
        if surface and "map" in surface:
            refs.append(surface["map"])
        for ref in refs:
            transform = ref.setdefault("extensions", {}).setdefault("KHR_texture_transform", {})
            for prop, name in (("uvOffset", "offset"), ("uvScale", "scale")):
                if prop in values:
                    transform[name] = list(values[prop])
    # Keep authored factors distinct from import defaults when changing a
    # finish. This overlay is private and never changes the source identity.
    if values.keys() & FACTORS:
        material["_paintEdit"] = {k: v for k,v in values.items() if k in FACTORS}
    for key, value in values.items():
        if key in _PBR:
            material.setdefault("pbrMetallicRoughness", {})[key] = deepcopy(value)
        elif key in ("alphaMode", "alphaCutoff", "doubleSided", "emissiveFactor"):
            material[key] = deepcopy(value)
        elif key == "emissiveStrength":
            _extension(material, "emissive_strength")[key] = value
        elif key in _COAT:
            _extension(material, "clearcoat")[key] = value
        elif key == "specularFactor" and surface is not None:
            surface["intensity"] = value
        elif key in ("specularFactor", "specularColorFactor"):
            _extension(material, "specular")[key] = deepcopy(value)
        elif key == "normalScale" and "normalTexture" in material:
            material["normalTexture"]["scale"] = value
            if surface is not None:
                surface["bumpiness"] = value
        elif key == "occlusionStrength" and "occlusionTexture" in material:
            material["occlusionTexture"]["strength"] = value
    if "emissiveFactor" in values or "emissiveStrength" in values or "emissiveTexture" in textures:
        material["_authoredEmission"] = True


def _copies(doc, copies):
    # Mesh indices refer to the same filtered primitive lists used by the viewport.
    # Shared glTF instances still refer to the same definition.
    materials = doc["materials"]
    names = {m.get("name", "") for m in materials}
    originals = list(materials)
    meshes = doc["meshes"]
    cloned = set()
    for spec in copies:
        if set(_mapping(spec)) != {"source", "name", "primitives"}:
            raise ValueError("Incomplete material copy.")
        name = spec["name"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("Choose a unique material copy name.")
        if not isinstance(spec["primitives"], list) or not spec["primitives"]:
            raise ValueError("Choose surfaces for the new material.")
        original = entry(originals, spec["source"])
        for pair in spec["primitives"]:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("A material assignment requires a mesh and surface index.")
            i, j = pair
            mesh = entry(meshes, i)
            prim = entry(mesh["primitives"], j)
            if prim.get("material") != spec["source"]:
                raise ValueError("The material assignment changed. Review the selected surfaces.")
            if i not in cloned:
                meshes[i] = dict(mesh, primitives=list(mesh["primitives"]))
                cloned.add(i)
            meshes[i]["primitives"][j] = dict(prim, material=len(materials))
        materials.append(dict(original, name=name))
        names.add(name)


def apply(doc, cfg, *, preview=False, warnings=None):
    """Overlay validated deltas. Only touched material and primitive records are copied."""
    from gta5_surface import apply_missing_swatches
    edits = _mapping(cfg.get("material_edits", {}))
    masks = getattr(doc, "_decal_masks", ())
    doc = apply_missing_swatches(doc,cfg)
    paints = _mapping(cfg.get("paint_channels", {}))
    copies = cfg.get("material_copies", [])
    if not isinstance(copies, list):
        raise ValueError("Invalid material copy list.")
    from source_livery import apply_liveries
    if not (edits or paints or copies):
        return apply_liveries(doc, cfg, warnings, masks=masks)
    from glb_geometry import GeometryDocument
    result = GeometryDocument(doc, materials=list(doc.get("materials", ())))
    for field in ("images", "textures"):
        if field in doc:
            result[field] = list(doc[field])
    if copies:
        result["meshes"] = list(doc.get("meshes", ()))
        _copies(result, copies)
    if paints:
        from gta5_paint import CHANNELS
        if paints.keys() - {str(i) for i in CHANNELS.values()}:
            raise ValueError("Invalid paint channel.")
        for value in paints.values():
            _vector("Paint channel", value, 3)
    materials = result["materials"]
    if edits.keys() - {str(i) for i in range(len(materials))}:
        raise ValueError("Material index no longer exists. Check the original source.")
    assigned = set()
    embedded = {}
    original_count = len(doc.get("textures", ()))
    for i, original in enumerate(materials):
        extra = original.get("extras")
        paint = extra.get("resolvedPaint") if isinstance(extra, dict) else None
        channel = str(paint.get("channel")) if isinstance(paint, dict) else None
        edit = _mapping(edits.get(str(i), {}))
        if not edit and channel not in paints:
            continue
        _validate(original, edit)
        override = (cfg.get("material_overrides") or {}).get(original.get("name", ""))
        if edit.get("useRoleDefaults") and override in PRESETS:
            metal, rough = PRESETS[override]
            defaults = {"metallicFactor": metal, "roughnessFactor": rough}
            # Do not let a role preset displace the imported GTA surface response.
            blocked = preview_only(original, dict(defaults, **edit), override)
            edit = {**{k:v for k,v in defaults.items() if k not in blocked}, **edit}
        skip = preview_only(original, edit, override)
        if skip and warnings is not None:
            warnings.append(f"Material {i} preview only: " + ", ".join(skip))
        values = {k: v for k, v in edit.items() if k != "textures" and (preview or k not in skip)}
        textures = {}
        for key, value in edit.get("textures", {}).items():
            attach = preview or key not in skip
            if value is not None:
                value = _texture(result, value, original_count, embedded, preview, attach)
            if attach:
                textures[key] = value
        # A saved tint with alpha 1 is deliberate, even when it matches the
        # implicit glTF default. A mode edit also disables automatic glass tint.
        authored_opacity = (original.get("alphaMode", "OPAQUE") == "OPAQUE"
                            and ("baseColorFactor" in edit or "alphaMode" in edit)
                            and effective_role(original, edit, override) == "glass")
        if not values and not textures and channel not in paints and not authored_opacity:
            continue
        material = materials[i] = deepcopy(original)
        if authored_opacity:
            material["_authoredOpacity"] = True
        if channel in paints:
            assigned.add(channel)
            pbr = material.setdefault("pbrMetallicRoughness", {})
            pbr["baseColorFactor"] = [*paints[channel], pbr.get("baseColorFactor", [1]*4)[3]]
        _change(material, values, textures)
        if (material != original and isinstance(extra, dict) and extra.get("sourceShader")
                and (textures or values.keys() - {"textures", "useRoleDefaults"})):
            material["_editedSurface"] = True
        if not preview and "opacityTexture" in textures and "opacityTexture" in material:
            material["_glassCoverage"] = material.pop("opacityTexture")
        if values.get("specularFactor", 0) > 1 and "_gtaSurface" in material:
            material["_gtaSurface"]["authoredIntensity"] = True
    if paints.keys() - assigned:
        raise ValueError("The source no longer has the selected paint channel.")
    return apply_liveries(result, cfg, warnings, masks=masks)
