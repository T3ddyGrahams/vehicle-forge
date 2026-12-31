"""GTA V stock paint indices for converted fragments. No game files needed at run time."""

# Numeric sRGB lookup by Index, low 24 bits of PrimarySecondaryColors.ColorHex.
# https://github.com/DurtyFree/gta-v-data-dumps/blob/903e799d411904c0149af5d4d31ab07b5996a0a9/vehicleColors.json
PALETTE = (
    "080808 0F0F0F 1C1E21 292C2E 5A5E66 777C87 515459 323B47 333333 1F2226 "
    "23292E 121110 050505 121212 2F3233 080808 121212 202224 575961 23292E "
    "323B47 0F1012 212121 5B5D5E 888A99 697187 3B4654 690000 8A0B00 6B0000 "
    "611009 4A0A0A 470E0E 380C00 26030B 630012 802800 6E4F2D BD4800 780000 "
    "360000 AB3F00 DE7E00 520000 8C0404 4A1000 592525 754231 210804 001207 "
    "001A0B 00211E 1F261E 003805 0B4145 418503 0F1F15 023613 162419 2A3625 "
    "455C56 000D14 001029 1C2F4F 001B57 3B4E78 272D3B 95B2DB 3E627A 1C3140 "
    "0055C4 1A182E 161629 0E316D 395A83 09142E 0F1021 152A52 324654 152563 "
    "223BA1 1F1FA1 030E2E 0F1E73 001C32 2A3754 303C5E 3B6796 F5890F D9A600 "
    "4A341B A2A827 568F00 57514B 291B06 262117 120D07 332111 3D3023 5E5343 "
    "37382B 221918 575036 241309 3B1700 6E6246 998D73 CFC0A5 1F1709 3D311D "
    "665847 F0F0F0 B3B9C9 615F55 241E1A 171413 3B372F 3B4045 1A1E21 5E646B "
    "000000 B0B0B0 999999 B56519 C45C33 47783C BA8425 2A77A1 243022 6B5F54 "
    "C96E34 D9D9D9 F0F0F0 3F4228 FFFFFF B01259 F69799 8F2F55 C26610 69BD45 "
    "00AEEF 000108 050008 080000 565751 320642 00080F 080808 320642 050008 "
    "6B0B00 121710 323325 3B352D 706656 2B302B 414347 6690B5 47391B 47391B "
    "FFD859 "
).split()
# matDiffuseColor = (2, layer, layer, ...). 5 is unpainted.
CHANNELS = {1: 0, 2: 1, 3: 2, 4: 3, 6: 4, 7: 5}


def linear(value):
    x = value / 255
    return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4


def paint_variations(doc):
    """Return original palette choices for resolved GTA channels only, in linear RGB."""
    meta = doc.get("extras")
    choices = meta.get("colorVariations") if isinstance(meta, dict) else None
    if not isinstance(choices, list):
        return {}
    channels = set()
    for material in doc.get("materials", ()):
        extra = material.get("extras")
        paint = extra.get("resolvedPaint") if isinstance(extra, dict) else None
        channel = paint.get("channel") if isinstance(paint, dict) else None
        if type(channel) is int and channel in CHANNELS.values():
            channels.add(channel)
    result = {}
    for number, item in enumerate(choices, start=1):
        ids = item.get("indices") if isinstance(item, dict) else None
        if not isinstance(ids, list):
            continue
        row = {}
        for channel in sorted(channels):
            idx = _swatch(ids, channel)
            if idx is not None:
                row[str(channel)] = [linear(v) for v in bytes.fromhex(PALETTE[idx])]
        if row:
            result[number] = row
    return result


def _channel(material):
    extra = material.get("extras")
    if (not isinstance(extra, dict) or not str(extra.get("sourceShader", "")).startswith("vehicle_")
            or "emissiveFactor" in material):
        return None
    vectors = extra.get("vectors")
    selector = extra.get("paintSelector") or (vectors.get("matDiffuseColor") if isinstance(vectors, dict) else None)
    if not isinstance(selector, dict):
        return None
    try:
        x, y, z = (float(selector[k]) for k in "xyz")
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return CHANNELS.get(y) if x == 2 and y == z else None


def _swatch(indices, channel):
    if isinstance(indices, list) and channel < len(indices):
        index = indices[channel]
        # Chrome is a shader effect. Its zero swatch would incorrectly paint it black.
        if type(index) is int and 0 <= index < len(PALETTE) and index != 120:
            return index
    return None


def source_choice(variations, channels):
    """Return a zero-based initial row and its evidence. Never sort or discard source rows."""
    controls = sorted(channels)
    if not controls or not variations:
        return 0, "preview"
    rows = [tuple(_swatch(item.get("indices"), c) for c in controls)
            if isinstance(item, dict) else (None,) * len(controls) for item in variations]
    declared = [i for i, item in enumerate(variations)
                if isinstance(item, dict) and item.get("isDefault") is True]
    if len(declared) == 1 and None not in rows[declared[0]]:
        return declared[0], "declared"
    if None not in rows[0] and len(set(rows)) == 1:
        return 0, "unique"
    # Without a known default, preview the most complete combination. Ties
    # keep source order, including intentionally dark colours. Do not mix rows.
    return min(range(len(rows)), key=lambda i: rows[i].count(None)), "preview"


def resolve_paint(doc, *, importing=False):
    """Bind selectors once. Loading an existing GLB must not change its baked colour."""
    meta = doc.get("extras")
    if (not isinstance(meta, dict) or not meta.get("sourceModel")
            or doc.get("asset", {}).get("generator") != "Vehicle Forge"):
        return
    variations = meta.get("colorVariations")
    if not isinstance(variations, list) or not variations:
        return
    targets = [(m, _channel(m)) for m in doc.get("materials", ())
               if "baseColorFactor" not in m.get("pbrMetallicRoughness", {})]
    number = 0
    if importing:
        number, reason = source_choice(variations, {c for _, c in targets if c is not None})
        meta["paintChoice"] = dict(variation=number, reason=reason)
    else:
        choice = meta.get("paintChoice")
        if isinstance(choice, dict):
            n = choice.get("variation")
            if type(n) is int and 0 <= n < len(variations):
                number = n
    item = variations[number]
    if not isinstance(item, dict):
        return
    for material, channel in targets:
        if channel is None:
            continue
        index = _swatch(item.get("indices"), channel)
        if index is None:
            continue
        rgb = PALETTE[index]
        pbr = material.setdefault("pbrMetallicRoughness", {})
        pbr["baseColorFactor"] = [*(linear(c) for c in bytes.fromhex(rgb)), 1.]
        material["extras"]["resolvedPaint"] = dict(variation=number, channel=channel, index=index, srgb=rgb)
