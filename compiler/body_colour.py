"""Vehicle paint for rigid body surfaces with an independent palette binding."""
from native_materials import srgb


def paint_mask(rgb_data):
    """The native paint layer reads its colour weight from the third linear channel.

    The first two channels already contain the source metalness and roughness
    inputs. BC5 would discard this weight even on a constant-colour material.
    Only the explicitly palette-driven shader variant uses this conversion.
    """
    from io import BytesIO
    from PIL import Image
    with Image.open(BytesIO(rgb_data)) as image:
        r,g,_,a=image.convert("RGBA").split()
    out=BytesIO()
    Image.merge("RGBA",(r,g,Image.new("L",r.size,255),a)).save(out,format="PNG")
    return out.getvalue()


def eligible(row,material):
    """Layered vehicle paint does not replace a decal, effect or authored map."""
    return (row["role"] in ("paint","metallic_paint","clearcoat")
            and material.get("alphaMode","OPAQUE")=="OPAQUE" and row["linear"][3]==1
            and not any(row["emission"]) and not material.get("emissiveTexture")
            and not material.get("pbrMetallicRoughness",{}).get("baseColorTexture")
            and not material.get("_gtaSurface",{}).get("map")
            and not material.get("_glassCoverage") and not material.get("_lightMask"))


def classify(appearance,cfg):
    """Select a shared vehicle colour only on explicitly paint-compatible sections."""
    assigned = cfg.get("body_paint", {})
    if not isinstance(assigned, dict):
        raise ValueError("Body paint must identify source materials")
    rows = appearance["automotive"]
    palette = {}
    pending = set(assigned)
    for i, row in enumerate(rows):
        if str(i) not in assigned:
            continue
        entry = assigned[str(i)]
        if (not isinstance(entry,dict) or set(entry)!={"name","channel"} or
                entry["name"]!=row["name"] or entry["channel"]!="primary"):
            raise ValueError("The body material changed. Review vehicle paint in Materials.")
        material = appearance["materials"][i]
        if not eligible(row,material):
            raise ValueError("Vehicle paint requires an opaque untextured paint base. Keep decals, lenses and trim separate.")
        rgb = [srgb(x) for x in row["linear"][:3]]
        if rgb != palette.setdefault(entry["channel"],rgb):
            raise ValueError("One primary paint channel needs one colour. Detach trim with a different tint.")
        pending.remove(str(i))
        row.update(shader="4aa38282", surfaceProfile="nativeTwoLayer", vehicleChannel=entry["channel"])
        row["notes"].append("Primary respray enabled. The game uses a factory paint, so the preview colour is approximate.")
    if pending:
        raise ValueError("Body paint refers to a removed material. Review Materials.")
    return palette


def primary(rows):
    colors = [[srgb(x) for x in row["linear"][:3]] for row in rows or () if row.get("vehicleChannel")=="primary"]
    if not colors:
        return None
    if any(rgb!=colors[0] for rgb in colors):
        raise ValueError("Conflicting startup paint values")
    return colors[0]
