"""Re-resolve a GTA V import in a new project without moving edits to different slots."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re


def _identity(meta):
    files = {k: v for k, v in meta.get("resources", {}).items() if k.endswith(".yft")}
    if (not meta.get("edition") or not meta.get("sourceModel") or "model.yft" not in files
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in files.values())):
        raise ValueError("This project lacks the original fragment hashes. Import as a separate vehicle.")
    return meta["edition"], meta["sourceModel"], files


def _layout(doc):
    return [(node.get("name"), node.get("mesh"), node.get("extras", {}).get("sourceJoint"))
            for node in doc.get("nodes", [])], [
        [(p.get("material"), doc["accessors"][p["attributes"]["POSITION"]]["count"],
          doc["accessors"][p["indices"]]["count"]) for p in mesh["primitives"]]
        for mesh in doc.get("meshes", [])]


def _samplers(table):
    from gta5_convert import sampler_key
    canonical = {}
    for key, value in table.items():
        name = sampler_key(key)
        if name in canonical and value != canonical[name]:
            raise ValueError("Conflicting texture slots. Import as a separate vehicle.")
        canonical[name] = value
    return canonical


def _kit_layout(old, new):
    """Validate an append-only kit import against the original YFT layout."""
    links = new.get("extras", {}).get("liveryLinks")
    before, after = _layout(old), _layout(new)
    count = len(old["materials"])
    if before == after and count == len(new["materials"]):
        return {}
    error = "The mesh or material layout changed. Import as a separate vehicle."
    if (not links or len(new["materials"]) < count or links.get("baseMaterials") != count
            or links.get("baseMeshes") != len(before[1]) or len(after[1]) < len(before[1])
            or links.get("baseCounts") != list(map(len, before[1])) or len(before[0]) != len(after[0])):
        raise ValueError(error)
    for (a, mesh, joint), (b, current, target) in zip(before[0], after[0]):
        if (a, joint) != (b, target) or (mesh != current and
                (mesh is not None or current is None or current < len(before[1]))):
            raise ValueError(error)
    plain = {}
    for slot, mat in enumerate(new["materials"][count:], count):
        extra = mat["extras"]
        if not extra.get("gta5LinkedModel"):
            source = extra.get("gta5UVBase")
            if type(source) is not int or not 0 <= source < count:
                raise ValueError(error)
            plain[slot] = source
    for i, current in enumerate(after[1]):
        wanted = before[1][i] if i < len(before[1]) else []
        if len(current) < len(wanted):
            raise ValueError(error)
        mapped = [(plain.get(slot, slot), vertices, size) for slot, vertices, size in current[:len(wanted)]]
        for j, (slot, vertices, size) in enumerate(current[len(wanted):], len(wanted)):
            fields = new["meshes"][i]["primitives"][j].get("extras", {})
            if fields.get("gta5LiveryChoices") and new["materials"][slot]["extras"].get("gta5LinkedModel"):
                continue
            origin = fields.get("gta5UVSplit")
            if type(origin) is not int or not 0 <= origin < len(wanted):
                raise ValueError(error)
            parent, points, length = mapped[origin]
            if plain.get(slot) != parent or points != vertices:
                raise ValueError(error)
            mapped[origin] = parent, points, length + size
        if wanted != mapped:
            raise ValueError(error)
    return plain


def _expand_edits(old, new, config, plain):
    """Keep edits on the source colour and the UV0-only subset of the same paint."""
    offset = len(old["materials"])
    total = len(new["materials"])
    if total == offset:
        return
    copies = config.get("material_copies", [])
    known = {str(i) for i in range(offset + len(copies))}
    for key in ("material_edits", "body_paint"):
        if key in config:
            if config[key].keys() - known:
                raise ValueError("An edited material no longer exists in the source.")
            config[key] = {str(total + int(k) - offset) if int(k) >= offset else k: v
                           for k, v in config[key].items()}

    def inherit(source, slot, before, after):
        for key in ("material_edits", "body_paint"):
            edits = config.get(key, {})
            if str(source) in edits:
                edits[str(slot)] = deepcopy(edits[str(source)])
                if key == "body_paint":
                    edits[str(slot)]["name"] = after
        roles = config.get("material_overrides", {})
        if before in roles:
            roles[after] = roles[before]

    for slot, source in plain.items():
        inherit(source, slot, old["materials"][source]["name"], new["materials"][slot]["name"])
    # Copied materials are indexed after the source table. Preserve a manual
    # selection even if it now spans printed and unprinted faces.
    for i, spec in enumerate(list(copies)):
        groups = {}
        for mesh, index in spec["primitives"]:
            parts = new["meshes"][mesh]["primitives"]
            for j, part in enumerate(parts):
                if j == index or part.get("extras", {}).get("gta5UVSplit") == index:
                    slot = part["material"]
                    if plain.get(slot, slot) != spec["source"]:
                        raise ValueError("An edited source face changed. Import as a separate vehicle.")
                    groups.setdefault(slot, []).append([mesh, j])
        if not groups:
            raise ValueError("An edited source face is missing. Import as a separate vehicle.")
        first = spec["source"] if spec["source"] in groups else next(iter(groups))
        spec.update(source=first, primitives=groups.pop(first))
        for slot, pairs in groups.items():
            name = f"{spec['name']} · base UV [{slot}]"
            inherit(total + i, total + len(copies), spec["name"], name)
            copies.append(dict(source=slot, name=name, primitives=pairs))


def _check_materials(old, new, config):
    plain = _kit_layout(old, new)
    for left, right in zip(old["materials"], new["materials"]):
        a, b = left["extras"], right["extras"]
        if (any(a.get(k) != b.get(k) for k in ("sourceShader", "sourceShaderIndex", "gta5LinkedModel", "gta5UVBase"))
                or _samplers(a.get("samplers", {})) != _samplers(b.get("samplers", {}))):
            raise ValueError("The original shader slots changed. Import as a separate vehicle.")
        available = _samplers(b.get("samplerBindings", {}))
        for slot, binding in _samplers(a.get("samplerBindings", {})).items():
            saved = available.get(slot, {})
            if ("texture" in binding and binding.get("status") not in ("ambiguous", "missing")
                    and ("texture" not in saved or saved.get("status") in ("ambiguous", "missing"))):
                raise ValueError("A previous texture would be lost. Include all original dictionaries.")
        channel = a.get("resolvedPaint", {}).get("channel")
        if channel is not None:
            if b.get("resolvedPaint", {}).get("channel") != channel:
                raise ValueError("The paint channels changed. Include the original colour data.")
            before = left.get("pbrMetallicRoughness", {}).get("baseColorFactor")
            after = right.get("pbrMetallicRoughness", {}).get("baseColorFactor")
            if before and before != after:
                # A newer importer may choose another preview. Keep the saved finish.
                config.setdefault("paint_channels", {}).setdefault(str(channel), before[:3])
    _expand_edits(old, new, config, plain)


def _digest(doc, data, index):
    from material_sources import image_bytes
    if not 0 <= index < len(doc["textures"]):
        raise ValueError("An edited source texture is unavailable.")
    tex = doc["textures"][index]
    image = doc["images"][tex["source"]]
    if "bufferView" not in image:
        raise ValueError("Refresh requires embedded GTA V textures.")
    return sha256(image_bytes(None, doc, data, image)[0]).digest()


def _remap(edits, old, new):
    assignments = [(slots, key, index) for change in edits.values()
                   for slots in [change.get("textures", {})]
                   for key, index in slots.items() if type(index) is int]
    if not assignments:
        return
    by_hash = {}
    for i in range(len(new[0].get("textures", []))):
        by_hash.setdefault(_digest(*new, i), []).append(i)
    for slots, key, index in assignments:
        choices = by_hash.get(_digest(*old, index), [])
        if len(choices) != 1:
            raise ValueError("An edited texture has no unique match. Import as a separate vehicle.")
        slots[key] = choices[0]


def _livery(config, old, new):
    from source_livery import selected, variants
    if not config.get("livery"):
        return
    original = variants(old[0])[selected(old[0], config) - 1]
    image = _digest(*old, original["index"])
    matches = [i for i, layer in enumerate(variants(new[0]), 1)
               if all(original.get(key) == layer.get(key) for key in ("name", "model", "sampler", "kit", "texCoord"))
               and _digest(*new, layer["index"]) == image]
    if len(matches) != 1:
        raise ValueError("The chosen livery is missing or ambiguous. Include the same source kit.")
    config["livery"] = matches[0]


def _lighting(previous, glb, config):
    """Only update the source fingerprint after every manually edited island matches."""
    from glb_geometry import read_geometry_source
    from light_assignments import fingerprint, resolve, triangles
    from material_edits import apply
    from vehicle_lighting import array
    import numpy as np

    def inspected(path, cfg, refreshed):
        source, blob = read_geometry_source(path)
        doc = apply(source, cfg)
        if refreshed:
            cfg["lighting"]["source"] = fingerprint(source, blob)
        bound = resolve(doc, blob, cfg, source_doc=source)
        shapes = {}
        for pair, slot, _, _ in bound.values():
            if pair in shapes:
                continue
            n, j = pair
            node = doc["nodes"][n]
            part = doc["meshes"][node["mesh"]]["primitives"][j]
            shapes[pair] = (node["name"], doc["materials"][slot]["name"], triangles(doc, blob, part),
                            array(doc, blob, part["attributes"]["POSITION"]))
        return shapes

    before = inspected(Path(previous["source"]), previous["config"], False)
    after = inspected(glb, config, True)
    if before.keys() != after.keys() or any(
            a[:2] != after[key][:2] or not np.array_equal(a[2], after[key][2])
            or not np.array_equal(a[3], after[key][3]) for key, a in before.items()):
        raise ValueError("Edited light geometry changed. Refresh with matching source parts or import separately.")


def refreshed_copy(previous, fresh, glb):
    from glb_geometry import read_glb
    before, after = previous["gta5"], fresh["gta5"]
    if _identity(before) != _identity(after):
        raise ValueError("Choose the original vehicle fragments and matching GTA V edition.")
    if before.get("colorVariations") and before["colorVariations"] != after.get("colorVariations"):
        raise ValueError("Include the original paint variations to preserve your selected colours.")
    old = read_glb(Path(previous["source"]))
    new = read_glb(glb)
    result = deepcopy(previous)
    cfg = result["config"]
    _check_materials(old[0], new[0], cfg)
    _remap(cfg.get("material_edits", {}), old, new)
    _livery(cfg, old, new)
    del old, new
    if cfg.get("lighting"):
        _lighting(previous, glb, cfg)
    result.update(source=glb.name, gta5=after)
    return result
