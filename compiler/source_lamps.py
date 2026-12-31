"""Shared source light evidence for import, material planning and native bindings."""
import numpy as np


def extras(record):
    """glTF extras also allow arrays, scalars and null."""
    data = record.get("extras")
    return data if isinstance(data, dict) else {}


def gta5_lamp_role(channel, front):
    """GTA V Colour0 alpha is a byte identifier, never opacity or a bone ID."""
    if isinstance(channel, bool) or not isinstance(channel, (int, np.integer)):
        return ""
    if channel in (1, 2): return "low"
    if channel in (3, 4): return "tail"
    if channel in (5, 6, 7, 8): return "indicator"
    if channel in (9, 10, 11): return "brake"
    if channel in (12, 13): return "reverse"
    if channel in (14, 15) and front: return "daytime"
    return ""


def signal_shader(name):
    """Only the GTA light shader uses Colour0 alpha for vehicle switching."""
    return isinstance(name,str) and "lightsemissive" in name.casefold()


def rear_channels(doc, lamps):
    """Collect independently verified active rear functions per physical side."""
    info = extras(doc)
    if (type(info.get("sourceLightingVersion")) is not int or info["sourceLightingVersion"]!=1
            or not isinstance(info.get("sourceModel"),str) or not info["sourceModel"].strip()
            or not gta5_lighting(doc)):
        return {}
    result = {}
    for lamp in lamps.values():
        role = lamp.get("role")
        if (role not in ("tail","brake") or lamp.get("yaw")!=180.
                or gta5_lamp_role(lamp.get("sourceChannel"),False)!=role
                or lamp.get("unresolved") or lamp["material"]<0):
            continue
        mat = doc["materials"][lamp["material"]]
        if (signal_shader(extras(mat).get("sourceShader")) and any(mat.get("emissiveFactor",()))
                and not mat.get("_authoredEmission")):
            result.setdefault(role,set()).add(lamp["side"])
    return result


def static_texture_strength(doc, pair, mat):
    """Power of an unchannelled GTA emitter using its diffuse image as artwork.

    Call only on an identified exterior lamp island with a separately verified
    source switch. Retain the imported texture, never borrow the bulb's power.
    """
    info = extras(mat)
    kind = info.get("sourceShader")
    if (not isinstance(kind,str) or not kind.casefold().startswith("vehicle_")
            or "emissive" not in kind.casefold().split("_") or signal_shader(kind)
            or mat.get("alphaMode","OPAQUE")!="OPAQUE" or "emissiveFactor" in mat
            or "emissiveTexture" in mat or mat.get("_authoredEmission") or "unmappedEmission" in info):
        return None
    bindings = info.get("samplerBindings")
    diffuse = bindings.get("diffusesampler") if isinstance(bindings,dict) else None
    if not isinstance(diffuse,dict) or diffuse.get("status")!="bound":
        return None
    node,index = pair
    prim = doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"][index]
    if "_GTA5_COLOUR0" not in prim["attributes"] or source_channel(prim,True) is not None:
        return None
    params = info.get("vectors",{})
    prop = params.get("emissiveMultiplier",{}) if isinstance(params,dict) else None
    if not isinstance(prop,dict):
        return None
    # Unit gain passes the image through when the source has no scalar.
    strength = mat.get("extensions",{}).get("KHR_materials_emissive_strength",{}).get(
        "emissiveStrength",prop.get("x",1.))
    try:
        strength = float(strength)
    except (ValueError,TypeError,OverflowError):
        return None
    return strength if 0.<=strength<=100. else None


def passive_insert(doc, pair, mat):
    """A retained diffuse material is not a switch, even on a lamp assembly."""
    metadata = extras(mat)
    kind = metadata.get("sourceShader")
    if (not isinstance(kind,str) or not kind.casefold().startswith("vehicle_")
            or "emissive" in kind.casefold() or not isinstance(metadata.get("samplerBindings"),dict)
            or "emissiveTexture" in mat or any(mat.get("emissiveFactor",()))
            or mat.get("_authoredEmission") or "unmappedEmission" in metadata):
        return False
    node,index = pair
    prim = doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"][index]
    return ("_GTA5_COLOUR0" in prim["attributes"] and
            not gta5_lamp_role(source_channel(prim,True),False))


def has_switch_stream(doc, primitive):
    """Require the original control shader and the raw per-vertex stream together."""
    index = primitive.get("material")
    materials = doc.get("materials", ())
    return ("_GTA5_COLOUR0" in primitive.get("attributes", {})
            and type(index) is int and 0 <= index < len(materials)
            and extras(materials[index]).get("sourceShader") == "vehicle_lightsemissive")


def gta5_lighting(doc, primitive=None):
    """A re-export can change the generator and retain the original light streams.

    Older first-party scenes may have only per-primitive annotations. For an
    unknown writer require the versioned conversion and matching shader/data.
    A similarly named custom field on an unrelated mesh is not evidence.
    """
    info = extras(doc)
    if "sourceModel" not in info:
        return False
    if doc.get("asset", {}).get("generator") == "Vehicle Forge":
        return True
    version = info.get("sourceLightingVersion")
    if (type(version) is not int or version != 1
            or not isinstance(info["sourceModel"], str) or not info["sourceModel"].strip()):
        return False
    if primitive is not None:
        return has_switch_stream(doc, primitive)
    return any(has_switch_stream(doc, p) for m in doc.get("meshes", ()) for p in m["primitives"])


def source_channel(primitive, gta, lamp=None):
    """Use checked island data before falling back to older tagged primitives."""
    if not gta:
        return None
    if lamp is not None and "sourceChannel" in lamp:
        value = lamp["sourceChannel"]
    else:
        value = extras(primitive).get("gta5LightChannel")
    return value if type(value) is int and 0 < value <= 255 else None


def colour_stream(doc, blob, primitive, count):
    """Read the preserved raw bytes, including normalized byte re-exports."""
    from glb_geometry import entry, rows
    key = primitive["attributes"].get("_GTA5_COLOUR0")
    if key is None:
        return None
    accessor = entry(doc["accessors"], key)
    normalized = accessor["componentType"] == 5121 and bool(accessor.get("normalized"))
    values = rows(doc, blob, key, "VEC4", (5121, 5126), normalized=normalized)
    if len(values) != count:
        raise ValueError("Invalid source lamp colour count")
    return np.asarray(values)


def channel_stream(doc, blob, primitive, count):
    colours = colour_stream(doc, blob, primitive, count)
    return None if colours is None else colours[:, 3]


def island_channel(tag, values, ids):
    """Return (channel, conflict). Preserve a real zero as unassigned."""
    if values is None:
        return tag, False
    group = values[ids]
    first = group[0]
    if not (0 <= first <= 255 and first == int(first) and (group == first).all()):
        return None, True
    if tag is not None and tag != first:
        return None, True
    return int(first) or None, False
