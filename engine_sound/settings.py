"""Per-model recipe for Qurt23's engine simulator. No device or DLL is needed to validate a request."""
from .design import EXHAUSTS, LAYOUTS, NUMBERS, POSITIONS, model_hash, read_engine

SYNTH = "synthesized"
MODE = "engine_sound_mode"
OPTIONS = {
    "aspiration": ("naturally_aspirated", "turbocharged"),
    "engine_position": tuple(POSITIONS),
    "exhaust": tuple(EXHAUSTS),
    "layout": tuple(dict.fromkeys(layout for _, layout in LAYOUTS)),
}
# Only aliases with explicit units. GTA drive force, inertia, top speed and
# audioNameHash are not engine measurements.
ALIASES = {"cylinderCount": "cylinders", "displacementL": "displacement_l", "idleRPM": "idle_rpm",
           "redlineRPM": "redline_rpm", "boostBar": "boost_bar", "torqueNm": "torque_nm",
           "enginePosition": "engine_position"}


def _mapping(data):
    return data if isinstance(data, dict) else {}


def source_values(project, doc):
    """Use only unambiguous supported measurements from the imported model."""
    gta = _mapping(project.get("gta5"))
    extras = _mapping(_mapping(doc).get("extras"))
    vehicle = _mapping(gta.get("vehicle"))
    values = {}
    for block in (gta.get("engine"), gta.get("sourceHandling"), vehicle, vehicle.get("engine"),
                  extras.get("engine"), _mapping(extras.get("vehicle")).get("engine"),
                  _mapping(_mapping(_mapping(doc).get("asset")).get("extras")).get("engine")):
        for key, v in _mapping(block).items():
            key = ALIASES.get(key, key)
            if key == "cylinders":
                if type(v) is not int or v not in {n for n, _ in LAYOUTS}:
                    continue
            elif key in NUMBERS:
                lo, hi = NUMBERS[key]
                if type(v) not in (int, float) or not lo <= v <= hi:
                    continue
            elif key not in OPTIONS or not isinstance(v, str) or v not in OPTIONS[key]:
                continue
            values.setdefault(key, set()).add(v)
    out = {k: next(iter(v)) for k, v in values.items() if len(v) == 1}
    if "cylinders" in out and (out["cylinders"], out.get("layout")) not in LAYOUTS:
        out.pop("layout", None)
    if out.get("aspiration") != "turbocharged":
        out.pop("boost_bar", None)
    return out


def automatic(measured):
    """Supply the three required inputs. Optional estimates stay with read_engine."""
    data = measured.copy()
    if "cylinders" not in data:
        allowed = [n for n, kind in LAYOUTS if "layout" not in data or kind == data["layout"]]
        count = data.get("displacement_l", 2.) / .5
        data["cylinders"] = min(allowed, key=lambda n: abs(n-count))
    data.setdefault("displacement_l", data["cylinders"] * .5)
    data.setdefault("redline_rpm", 6500)
    return data


def request(model, cfg):
    """Keep inactive legacy CLI values, and leave standard native packages unchanged."""
    mode = cfg.get(MODE, "donor")
    if mode == "donor":
        return None
    if mode != SYNTH:
        raise ValueError("Choose Donor Engine Sound or Synthesized Engine Sound.")
    raw = cfg.get("engine")
    info, _ = read_engine(raw)
    # Store only validated engine inputs, never a library path, plugin or external command.
    return dict(schema=1, modelHash=model_hash(model), mode=SYNTH, playback="native",
                engine={k: info[k] for k, value in raw.items() if value is not None})


def installed_recipe(item):
    if "engineSound" not in item:
        return None
    sound = item["engineSound"]
    if not isinstance(sound, dict) or type(sound.get("schema")) is not int:
        raise ValueError("Invalid engine sound recipe")
    expected = request(item.get("modelId"), {MODE: SYNTH, "engine": sound.get("engine")})
    if sound != expected or item.get("modelHash") != expected["modelHash"]:
        raise ValueError("Engine sound does not match this vehicle or runtime")
    return expected["engine"]


def gameplay_note(supported: bool | None = None) -> str:
    """Describe the selected engine recipe without promising an unverified runtime."""
    if supported is True:
        return "This session supports in-game synthesis. The selected native sound remains available as a fallback."
    if supported is False:
        return "In-game synthesis is unavailable in this session. The selected native sound plays instead."
    return ("In-game synthesis requires a compatible verified Vise Forge build and audio output. "
            "Otherwise the selected native sound plays.")


def output_supported() -> bool:
    """Probe the same shared PCM endpoint as the embedded player, without submitting audio."""
    import ctypes as c
    import sys

    if sys.platform != "win32":
        return False
    from .player import Format, RATE
    try:
        winmm = c.WinDLL("winmm.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        winmm.waveOutOpen.argtypes = [c.POINTER(c.c_void_p), c.c_uint, c.POINTER(Format),
                                     c.c_size_t, c.c_size_t, c.c_uint]
        winmm.waveOutClose.argtypes = [c.c_void_p]
        layout = Format(1, 2, RATE, RATE * 4, 4, 16, 0)
        if winmm.waveOutOpen(None, -1, c.byref(layout), 0, 0, 1):  # WAVE_FORMAT_QUERY
            return False
        device = c.c_void_p()
        if winmm.waveOutOpen(c.byref(device), -1, c.byref(layout), 0, 0, 0):
            return False
        return winmm.waveOutClose(device) == 0
    except (AttributeError, OSError):
        return False
