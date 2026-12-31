"""Read the engine inputs of Qurt23's bundled templates, never their DSP data."""
from engine_sound import design


# The bundled descriptions specify these options in prose. They are not engine
# fields in the JSON. Do not equate any low-level physics value with boost or torque.
_DESCRIPTIONS = {
    "flat6": (6, "flat", "naturally_aspirated", "rear", "Flat 6"),
    "v8_turbo": (8, "v", "turbocharged", "front", "V8 Turbo"),
    "v10": (10, "v", "naturally_aspirated", "front", "V10"),
}


def engine_presets():
    """Only offer valid starting values. The existing draft generator stays in charge."""
    for name, (count, layout, aspiration, position, label) in _DESCRIPTIONS.items():
        try:
            path = design.TEMPLATES / (name + ".json")
            template = design.read_json(path)
            raw = template["engine"]
            if not isinstance(raw, dict) or raw.get("cylinders") != count:
                continue
            values = dict(raw)
            for key, option in (("layout", layout), ("aspiration", aspiration),
                                ("engine_position", position)):
                if values.setdefault(key, option) != option:
                    raise ValueError("Inconsistent template description")
            engine, _ = design.read_engine(values)
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            continue
        yield name, f"Qurt23 · {label} · {engine['displacement_l']:.3f} L", values
