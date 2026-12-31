"""Keep project texture replacements portable without inflating the ZIP manifest."""
import base64
from copy import deepcopy
import hashlib
import re

from glb_geometry import safe_asset, read_limited
from material_sources import image_bytes, MAX_TEXTURE_BYTES


def _assignments(config):
    edits = config.get("material_edits", {})
    if not isinstance(edits, dict):
        raise ValueError("Invalid material edits.")
    for edit in edits.values():
        if not isinstance(edit, dict) or not isinstance(edit.get("textures", {}), dict):
            raise ValueError("Invalid project texture assignments.")
        slots = edit.get("textures", {})
        for key, value in slots.items():
            if isinstance(value, str):
                yield slots, key, value


def _budget(remaining, size):
    # Shared ZIP members expand to one data URI per assignment on project save.
    if size > remaining:
        raise ValueError("Project texture assignments would expand beyond 1 GiB.")
    return remaining - size


def store(config, archive):
    if not config.get("material_edits"):
        return config
    config = dict(config, material_edits=deepcopy(config["material_edits"]))
    copied = {}
    remaining = 1 << 30
    for slots, key, uri in _assignments(config):
        remaining = _budget(remaining, len(uri))
        if uri not in copied:
            if not uri.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
                raise ValueError("A project replacement requires an embedded PNG or JPEG.")
            data, ext = image_bytes(None, {}, b"", {"uri": uri})
            if ext not in ("jpg", "png"):
                raise ValueError("Invalid embedded texture.")
            name = "assets/forge-materials/" + hashlib.sha256(data).hexdigest() + "." + ext
            if name not in archive.namelist():
                archive.writestr(name, data)
            copied[uri] = name
        slots[key] = copied[uri]
    return config


def restore(config, root):
    images = {}
    remaining = 1 << 30
    for slots, key, name in _assignments(config):
        if name.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
            remaining = _budget(remaining, len(name))
            continue
        match = re.fullmatch(r"assets/forge-materials/([0-9a-f]{64})\.(png|jpg)", name)
        if not match:
            raise ValueError("Invalid project texture path.")
        if name not in images:
            data = read_limited(safe_asset(root, name), MAX_TEXTURE_BYTES, "Project texture")
            if hashlib.sha256(data).hexdigest() != match[1]:
                raise ValueError("A material texture changed during exchange.")
            view = {"bufferViews": [{"buffer": 0, "byteLength": len(data)}]}
            if image_bytes(None, view, data, {"bufferView": 0})[1] != match[2]:
                raise ValueError("A material texture has the wrong file type.")
            mime = "image/png" if match[2] == "png" else "image/jpeg"
            images[name] = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
        remaining = _budget(remaining, len(images[name]))
        slots[key] = images[name]
