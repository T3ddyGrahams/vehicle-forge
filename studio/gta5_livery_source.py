"""Discover authored GTA V paint layers and their modkit dependencies.

Keep separate embedded dictionaries isolated even when every YFT calls its
texture by the same name. The livery YFT's small carrier mesh is not bodywork.
"""
from collections import defaultdict
from pathlib import Path
import copy
import hashlib
import re
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

from gta5_records import Dictionaries, Resource, page_bytes
from gta5_stream import TOTAL, same


def _text(item, key):
    return item.findtext(key, "").strip().lower()


def _names(item, key):
    return [(e.text or "").strip().lower() for e in item.findall(key+"/Item") if (e.text or "").strip()]


def kit_for(files, key, model):
    from gta5_convert import belongs, package_scope, xml
    scope = package_scope(key)
    requested, kits = set(), {}
    for path, data in files.items():
        kind = Path(path).name
        if kind not in ("carcols.meta", "carvariations.meta") or not belongs(path, scope):
            continue
        try:
            tree = xml(data)
        except (ET.ParseError, ValueError, LookupError):
            continue
        if kind == "carvariations.meta":
            for entry in tree.findall(".//variationData/Item"):
                if _text(entry, "modelName") == model:
                    requested.update(_names(entry, "kits"))
        else:
            for kit in tree.findall(".//Kits/Item"):
                if any(_text(m, "type") == "vmt_livery_mod" for m in kit.findall("visibleMods/Item")):
                    name = _text(kit, "kitName")
                    if name in kits and (kits[name] is None or ET.tostring(kit) != ET.tostring(kits[name])):
                        kits[name] = None
                    else:
                        kits[name] = kit
    matching = requested & kits.keys()
    if len(matching) > 1 or any(kits[k] is None for k in matching):
        raise ValueError("Multiple conflicting livery kits are associated with this vehicle.")
    return kits[next(iter(matching))] if matching else None


def is_layer(kind, samplers):
    # These interfaces sample paint graphics in a second UV set. A detail
    # mask, secondary diffuse on an unrelated shader or a decal on its own
    # mesh is never a reason to map an entire body livery here.
    return (kind.removesuffix("_enveff") in ("vehicle_paint3", "vehicle_paint4")
            and bool(samplers.get("diffusesampler2")))


def _records(files, key):
    from gta5_convert import belongs, package_scope
    from gta5_reader import shaders
    scope = package_scope(key)
    by_name = defaultdict(list)
    for path, data in files.items():
        if path.endswith(".yft") and belongs(path, scope) and data[:8] == files[key][:8]:
            by_name[Path(path).stem].append(data)

    remaining = TOTAL

    def fragment(model):
        nonlocal remaining
        items = by_name.get(model)
        if not items:
            raise ValueError("Missing or incompatible linked fragment.")
        if any(not same(data,items[0]) for data in items[1:]):
            raise ValueError("Ambiguous linked fragment.")
        data = items[0]
        if len(data) < 16:
            raise ValueError("Truncated linked fragment.")
        remaining -= sum(page_bytes(int.from_bytes(data[i:i+4], "little")) for i in (8,12))
        if remaining < 0:
            raise ValueError("Combined tuning resources exceed the working budget.")
        record = Resource(data, (162,171))
        group = record.ptr(record.ptr(0x30)+16)
        obj = ET.Element("Drawable")
        shaders(record, obj, group)
        return record, obj.find("ShaderGroup/Shaders"), record.ptr(group+8, optional=True), hashlib.sha256(data).hexdigest()

    return fragment


def kit_layers(files, key, model, folder, textures, image, notices):
    from gta5_convert import TextureLookup, source_samplers
    try:
        kit = kit_for(files, key, model)
    except ValueError as exc:
        notices.append(str(exc))
        return [], []
    if kit is None:
        return [], []
    fragment = _records(files, key)
    rows = []
    pending = defaultdict(set)
    # A bad optional dependency should not block an otherwise usable vehicle.
    mods = [m for m in kit.findall("visibleMods/Item") if _text(m, "type") == "vmt_livery_mod"]
    if len(mods) > 256:
        raise ValueError("Too many livery options in this kit.")
    for ordinal, mod in enumerate(mods, 1):
        name = _text(mod, "modelName")
        try:
            resource, shaders, embed, digest = fragment(name)
            sources = [(s.findtext("Name", ""), source_samplers(s)) for s in shaders]
            layers = {slots["diffusesampler2"] for shader, slots in sources if is_layer(shader, slots)}
            if len(layers) != 1:
                raise ValueError("No unique paint overlay sampler in this livery.")
            target, = layers
            lookup, root = textures, folder
            if embed is not None:
                sub = folder / f"layer-{ordinal}"
                sub.mkdir()
                maps = Dictionaries(sub)
                maps.collect(resource, embed, name+".yft")
                maps.finish()
                own = TextureLookup(sub)
                own.register_requests([target])
                if own.lookup(target)["status"] != "missing":
                    lookup, root = own, sub
            binding = lookup.lookup(target)
            if binding["status"] != "unused":
                raise ValueError("Overlay texture "+target+" is "+binding["status"]+".")
            path, = lookup.files[binding["texture"]]
            ref = image(root/path, (ordinal,binding["texture"]), overlay=True)
            if ref is None:
                raise ValueError("The secondary texture has no visible pixels.")
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            notices.append(f"{name}: {exc}")
            continue
        label = mod.findtext("modShopLabel", "").strip()
        links = list(dict.fromkeys(_names(mod,"linkedModels")))
        choice = len(rows)+1
        for link in links:
            pending[link].add(choice)
        rows.append(dict(name=label if label.lower() not in ("", "null") else name, index=ref["index"],
                         texCoord=1, sourceOrdinal=ordinal, model=name, sourceHash=digest,
                         kit=_text(kit,"kitName"), sampler=target, dictionary=binding.get("dictionary"),
                         linkedModels=links, turnOffBones=_names(mod,"turnOffBones")))
    # Each link is resolved once. The same geometry can be selected by
    # multiple variants. Its actual bone is declared in linkMods.
    joints = defaultdict(set)
    for m in kit.findall("linkMods/Item"):
        joints[_text(m,"modelName")].add(_text(m,"bone"))
    draws = []
    from gta5_reader import drawable
    for name, choices in pending.items():
        try:
            if len(joints[name]) != 1:
                raise ValueError("No unique attachment joint.")
            bone, = joints[name]
            resource, shaders, embed, digest = fragment(name)
            draw = drawable(resource, ET.Element("Linked"), resource.ptr(0x30))
            if embed is not None and resource.uint(embed+56,"H"):
                raise ValueError("Linked geometry uses a private texture dictionary.")
            if not len(shaders) or not any(len(node) for node in draw.iter("Geometries")):
                raise ValueError("Missing linked geometry.")
            for geom in draw.iter("Geometries"):
                for item in geom:
                    if not 0 <= int(item.find("ShaderIndex").get("value")) < len(shaders):
                        raise ValueError("Missing linked shader.")
            draws.append((name, bone, sorted(choices), draw, shaders, digest))
        except ValueError as exc:
            notices.append(f"{name}: {exc}")
    return rows, draws


def dictionary_layers(target, lookup, folder, image, series):
    """Only expand numbered siblings anchored by a bound, declared paint sampler."""
    keys = [(1,target)]
    match = re.fullmatch(r"(.+?)(\d+)(?:\.dds)?", target)
    if series and match:
        siblings = []
        for key in lookup.files:
            suffix = re.fullmatch(re.escape(match[1])+r"(\d{1,4})(?:\.dds)?", key)
            if suffix and 0 < int(suffix[1]) <= 256:
                siblings.append((int(suffix[1]), key))
        if siblings:
            keys = sorted(siblings)
    rows = []
    for ordinal, name in keys:
        binding = lookup.lookup(name)
        if binding["status"] != "unused":
            continue
        key = binding["texture"]
        path, = lookup.files[key]
        ref = image(folder/path, key, overlay=True)
        if ref is not None:
            rows.append(dict(name=name, index=ref["index"], texCoord=1, sourceOrdinal=ordinal,
                             sampler=name, dictionary=binding.get("dictionary")))
    return rows


def default_livery(options, meta):
    """Resolve the current paint's eligible variants in source order."""
    rows = meta.get("colorVariations") or []
    choice = meta.get("paintChoice", {}).get("variation",0)
    flags = rows[choice].get("liveries", []) if 0 <= choice < len(rows) else []
    for number, item in enumerate(options,1):
        ordinal = item["sourceOrdinal"]
        if 0 < ordinal <= len(flags) and str(flags[ordinal-1]).lower() in ("true", "1"):
            return number
    return 1


def split_unmapped(doc, output, unmapped):
    """Keep unassigned carbon faces on UV0 even when other faces use UV1."""
    plain = {}
    materials = doc["materials"]
    for mesh in doc["meshes"]:
        splits = []
        for j, prim in enumerate(mesh["primitives"]):
            if id(prim) not in unmapped:
                continue
            original = prim["material"]
            if "liveries" not in materials[original]["extras"]:
                continue
            # Keep source order for the mapped triangles. Both primitives
            # reference the same vertex streams if only the index set differs.
            triangles, bare = unmapped[id(prim)]
            if original not in plain:
                material = copy.deepcopy(materials[original])
                material["extras"].pop("liveries")
                material["extras"]["gta5UVBase"] = original
                material["name"] += f" · base UV [{original}]"
                plain[original] = len(materials)
                materials.append(material)
            if bare.all():
                prim["material"] = plain[original]
            else:
                prim["indices"] = output.accessor(triangles[~bare],"SCALAR",True)
                base = dict(prim, material=plain[original], indices=output.accessor(triangles[bare],"SCALAR",True),
                            extras=dict(prim["extras"], gta5UVSplit=j))
                splits.append(base)
        mesh["primitives"].extend(splits)
    return bool(plain)


def attachment_matrix(transform, points, references, axis):
    """Distinguish local rigid links from skinned parts already in bind pose."""
    if not references or np.allclose(transform, np.eye(4)):
        return transform
    # Compare against this joint only, not an arbitrary nearby body surface.
    positions = np.concatenate(references)
    lo, hi = positions.min(0), positions.max(0)
    def distance(candidate):
        xyz = points @ (axis@candidate[:3,:3]).T + axis@candidate[:3,3]
        gap = np.maximum(0, np.maximum(lo-xyz, xyz-hi))
        return np.linalg.norm(gap,axis=1).mean()
    identity = np.eye(4)
    if distance(identity) == 0 and distance(transform) > np.linalg.norm(hi-lo)*.1:
        return identity
    return transform


def attach(doc, linked_parts, rows):
    """Append optional surfaces after original primitives and retain the original joints."""
    hidden = defaultdict(set)
    for choice, row in enumerate(rows,1):
        for bone in row["turnOffBones"]:
            if all(link in {doc["materials"][p["material"]]["extras"]["gta5LinkedModel"]
                            for group in linked_parts.values() for p in group}
                   for link in row["linkedModels"]):
                hidden[bone].add(choice)
    for i, node in enumerate(doc["nodes"]):
        if "mesh" in node:
            if node["name"] in hidden:
                for prim in doc["meshes"][node["mesh"]]["primitives"]:
                    prim["extras"]["gta5LiveryHidden"] = sorted(hidden[node["name"]])
        elif i in linked_parts:
            node["mesh"] = len(doc["meshes"])
            doc["meshes"].append(dict(name=node["name"],primitives=[]))
        if i in linked_parts:
            doc["meshes"][node["mesh"]]["primitives"].extend(linked_parts[i])
