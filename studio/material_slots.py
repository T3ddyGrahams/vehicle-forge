"""Describe the actual Studio sampler bindings without changing any source records."""
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath

from automotive import sampler_uv
from material_edits import preview_only


# These are the editable channels accepted by material_edits._change.
SLOTS = {
    "baseColorTexture": ("Base color", "RGB    Color (sRGB)\nAlpha    Coverage (linear)"),
    "normalTexture": ("Normal", "Direction in tangent space (linear)"),
    "metallicRoughnessTexture": ("Roughness", "Green    Roughness (linear)\nBlue    Metallic (linear)"),
    "specularTexture": ("Specular", "Alpha    Highlight strength (linear)"),
    "occlusionTexture": ("Occlusion", "Red    Ambient occlusion (linear)"),
    "emissiveTexture": ("Emission", "RGB    Emitted color (sRGB)"),
    "opacityTexture": ("Opacity", "Red    Coverage (linear)"),
    "clearcoatTexture": ("Clearcoat", "Red    Coat strength (linear)"),
}


def bindings(material):
    """Use the editable base under a livery. Retained metadata is not a bound map."""
    ext = material.get("extensions", {})
    pbr = material.get("pbrMetallicRoughness", {})
    refs = {key: pbr.get(key, material.get(key)) for key in SLOTS}
    if "_liveryBase" in material:
        refs["baseColorTexture"] = material["_liveryBase"]
    refs["clearcoatTexture"] = ext.get("KHR_materials_clearcoat", {}).get("clearcoatTexture")
    refs["specularTexture"] = (material["_gtaSurface"].get("map") if "_gtaSurface" in material
                               else ext.get("KHR_materials_specular", {}).get("specularTexture"))
    return {key: ref for key, ref in refs.items() if isinstance(ref, dict) and "index" in ref}


def references(material):
    return {key: ref["index"] for key, ref in bindings(material).items()}


def _record(value):
    return value if isinstance(value, dict) else {}


def _uv(ref):
    if not ref:
        return ""
    try:
        index, offset, scale, angle = sampler_uv(ref)
        details = [f"UV{index}"]
        if scale != (1, 1):
            details.append(f"tile {scale[0]:g} × {scale[1]:g}")
        if offset != (0, 0):
            details.append(f"offset {offset[0]:g}, {offset[1]:g}")
        if angle:
            details.append(f"{angle:g} rad")
        return " · ".join(details)
    except (TypeError, ValueError, IndexError, AttributeError):
        return "Invalid UV settings"


@dataclass(frozen=True)
class Slot:
    key: str
    title: str
    image: int | None
    origin: str
    info: str
    uv: str = ""
    channel: str = "RGBA"
    note: str = ""
    # Only the owning sampler accepts replacements. Channel views are read-only.
    owner: str | None = None
    usage: str = ""

    @property
    def details(self):
        # The compact UV string is also used to identify the set on the card.
        # Never split authored texture names or messages that contain a middle dot.
        uv = self.uv.replace(" · ", "\n")
        return "\n".join(filter(None, (self.info, uv, self.note)))

    @property
    def editable(self):
        return self.key in SLOTS


def _source_note(binding, source):
    items = []
    if source:
        items.append(f"Texture    {source}")
    if binding.get("dictionary"):
        items.append("Dictionary    " + PureWindowsPath(str(binding["dictionary"])).name)
    if binding.get("status") in ("missing", "ambiguous"):
        items.insert(0, binding["status"].capitalize())
    for field in ("approximation", "reason"):
        if binding.get(field):
            items.append(str(binding[field]))
    return "\n".join(items)


def _origin(index, binding, edited, fallback=False):
    if edited:
        return "Manual" if index is not None else "Removed"
    if index is not None:
        return "Imported"
    if fallback:
        return "Fallback"
    if binding.get("status") in ("missing", "ambiguous"):
        return binding["status"].capitalize()
    return "Unassigned"


def catalog(material, edit, role):
    """Produce lightweight descriptors. No pixel decoding or disk access here."""
    refs = bindings(material)
    gta = "_gtaSurface" in material
    meta = _record(material.get("extras"))
    provenance = _record(meta.get("samplerBindings"))
    names = _record(meta.get("samplers"))
    surface = _record(material.get("_gtaSurface"))
    detail = _record(provenance.get("detailsampler"))
    detail_used = detail.get("target") == "normalTexture"
    inputs = {"baseColorTexture": "diffusesampler", "specularTexture": "specsampler",
              "normalTexture": "detailsampler" if detail_used else "bumpsampler"}
    overrides = edit.get("textures", {})
    alpha = material.get("alphaMode", "OPAQUE") != "OPAQUE" or role == "glass"
    paint = role in ("paint", "metallic_paint", "clearcoat", "gloss")
    opaque = role not in ("light", "glass")
    availability = {
        "metallicRoughnessTexture": not (gta and "specularTexture" in refs and opaque),
        "emissiveTexture": role == "light",
        "opacityTexture": alpha,
        "clearcoatTexture": paint or "KHR_materials_clearcoat" in material.get("extensions", {}),
        "specularTexture": opaque,
    }
    # Order assigned and missing maps first, followed by empty compatible inputs.
    slots = []
    for key, (title, info) in SLOTS.items():
        ref = refs.get(key)
        index = ref["index"] if ref is not None else None
        sampler = inputs.get(key)
        source = names.get(sampler)
        binding = _record(provenance.get(sampler))
        if key == "specularTexture" and surface.get("missingSpecular"):
            source = surface["missingSpecular"]
            binding = dict(binding, status="missing")
        if key == "specularTexture" and not gta and binding.get("status") == "retained":
            # A separate retained mask has no verified glTF specular role.
            binding, source = {}, None
        if key == "baseColorTexture" and binding.get("status") == "shared":
            binding, source = {}, None
        if (index is None and key not in overrides and not availability.get(key, True)
                and binding.get("status") not in ("missing", "ambiguous")):
            continue
        band = "RGBA"
        usage = ""
        if key == "specularTexture":
            if gta:
                info = "GTA highlight mask and gloss (linear)"
                if not opaque:
                    usage = "Inactive with this shader."
                if "mask" in surface:
                    info += "\nRGB weights " + ", ".join(f"{n:g}" for n in surface["mask"])
            else:
                band = "A"
        elif key == "metallicRoughnessTexture":
            band = "G"
            if index is None:
                title = "Rough + metal"
            if gta and "specularTexture" in refs and opaque:
                usage = "The GTA highlight map takes priority."
        elif key in ("occlusionTexture", "opacityTexture", "clearcoatTexture"):
            band = "R"
        elif key == "emissiveTexture" and role != "light":
            usage = "Choose Lights under Shaders to use this map."
        elif key == "baseColorTexture" and "_liveryPaint" in material:
            usage = "Under the livery"
        elif key == "normalTexture" and detail_used:
            title = "Detail normal"
        pending = dict(edit, textures={key: index, **overrides})
        status = ("Preview only" if key in preview_only(material, pending, role)
                  else "Game use varies by shader and detail level.")
        if key == "opacityTexture" and status != "Preview only":
            info += "\nMultiplies the glass alpha on shared UVs."
        fallback = key == "baseColorTexture" and (
            binding.get("approximation") or material.get("_trimApproximation") or material.get("_surfaceApproximation"))
        note = _source_note(binding, source)
        if key in overrides and note:
            note = "Original source\n" + note
        origin = _origin(index, binding, key in overrides, fallback)
        if usage:
            info += "\n" + usage
        if status == "Preview only":
            usage = "\n".join(filter(None, (usage, status)))
        slot = Slot(key, title, index, origin, info + "\n" + status, _uv(ref), band, note, usage=usage)
        slots.append(slot)
        if key == "metallicRoughnessTexture" and index is not None:
            slots.append(replace(slot, key="metallicChannel", title="Metallic", channel="B", owner=key))
        if key == "baseColorTexture" and index is not None and alpha:
            slots.append(replace(slot, key="alphaChannel", title="Alpha", channel="A", owner=key))

    # Additional meaningful source images that have no separate editable overlay.
    extensions = material.get("extensions", {})
    readonly = (("clearcoat", "clearcoatNormalTexture", "Coat normal", SLOTS["normalTexture"][1], "RGBA"),
                ("clearcoat", "clearcoatRoughnessTexture", "Coat width", "Green    Coat roughness (linear)", "G"),
                ("specular", "specularColorTexture", "Specular tint", "RGB    Highlight color (sRGB)", "RGB"),
                ("transmission", "transmissionTexture", "Transmission", "Red    Transmission (linear)", "R"))
    if gta:
        # A GTA override writes the GTA response only. Never claim that it
        # replaces an independent KHR specular map already in the document.
        readonly += (("specular", "specularTexture", "glTF specular", SLOTS["specularTexture"][1], "A"),)
    for extension, key, title, info, channel in readonly:
        ref = _record(extensions.get("KHR_materials_" + extension)).get(key)
        if isinstance(ref, dict) and "index" in ref:
            slots.append(Slot("source." + key, title, ref["index"], "Imported", info + "\nSource only", _uv(ref), channel))

    # Keep linear masks separate from physically unrelated PBR channels.
    retained = {"detailsampler": "Detail normal", "specsampler": "Specular mask",
                "specsampler2": "Specular 2", "bumpsampler2": "Normal 2", "diffusesampler2": "Color 2",
                "diffusesampler": "Source color", "bumpsampler": "Source normal"}
    for sampler, title in retained.items():
        binding = _record(provenance.get(sampler))
        if sampler in ("diffusesampler", "bumpsampler") and binding.get("status") != "retained":
            continue
        if sampler == "detailsampler" and detail_used:
            continue
        if sampler == "specsampler" and gta:
            continue
        index = binding.get("textureIndex")
        if sampler == "specsampler":
            index = _record(meta.get("specularTexture")).get("index", index)
            if index is None:
                continue
        if type(index) is not int and binding.get("status") not in ("missing", "ambiguous"):
            continue
        note = _source_note(binding, names.get(sampler))
        inks = meta.get("liveries")
        layer = next((ink for ink in inks if _record(ink).get("index") == index), None) if isinstance(inks, list) else None
        if layer:
            title = "Source print"
        slots.append(Slot("source." + sampler, title, index, _origin(index, binding, False),
                          "Source only\nSampler    " + sampler, _uv(layer), note=note))
    if "_liveryPaint" in material:
        from paint_finish import ink_layer
        printed = material["pbrMetallicRoughness"]["baseColorTexture"]
        slots.append(Slot("print", "Paint + print", printed["index"], "Generated",
                          "Paint with the imported design (sRGB)", _uv(printed)))
        ink = ink_layer(material)
        if ink:
            slots.append(Slot("ink", "Ink coverage", ink["index"], "Imported",
                              "Alpha    Ink coverage (linear)\nGlass opacity is separate.", _uv(ink), "A"))
    return sorted(slots, key=lambda slot: slot.origin == "Unassigned")
