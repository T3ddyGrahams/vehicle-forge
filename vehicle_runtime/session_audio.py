"""Bind a per-vehicle recipe to the corresponding verified session and output device."""
import hashlib
from pathlib import Path

from . import runtime_capability


def selection(base, rows, archive, *, layered):
    """Mute only the dedicated cloned motor routes whose recipes can play."""
    from engine_audio import session, synthesis_data
    requested = layered and any("engineSound" in row for row in rows)
    enabled = False
    if requested and runtime_capability.trusted_export(base, "plugins/vise-menu.asi", "ViseForgeEngineAudio1"):
        from engine_sound.settings import output_supported
        enabled = output_supported()
    voices = session(rows, enabled=enabled, archive=archive)
    if voices and not layered:
        raise ValueError("Native audio needs Vise Forge")
    data = synthesis_data(rows, voices, archive=archive)
    return voices, data


def recipes(index):
    """The recipe file belongs to the player. Never mount it in the game's VFS."""
    from engine_audio import SYNTH_FILE
    voices = index.get("nativeAudio", {})
    if not isinstance(voices, dict):
        raise ValueError("Invalid audio selections")
    count = 0
    for voice in voices.values():
        if isinstance(voice, dict):
            if (set(voice) != {"voice", "synthesis"} or type(voice["synthesis"]) is not int
                    or voice["synthesis"] != 1 or not isinstance(voice["voice"], str)):
                raise ValueError("Invalid synthesized voice")
            count += 1
        elif not isinstance(voice, str):
            raise ValueError("Invalid native voice")
    if count > 256 or (count and index.get("layeredVfs") is not True):
        raise ValueError("Invalid engine playback configuration")
    if (SYNTH_FILE in index["stagedFiles"]) != bool(count):
        raise ValueError("Engine recipes differ from the selected vehicles")
    return {SYNTH_FILE} if count else set()


def verify(base, rows, provider, index, cfg):
    """Recreate expected bytes from installed packages, independently of the index."""
    from engine_audio import SYNTH_FILE
    from .stock_player import LAYERED_SCOPE
    from .library import ordinary_path
    layered = cfg.get("transport") == LAYERED_SCOPE
    archive = None
    if layered and any("engineSound" in row for row in rows):
        from .reference_host import game_inputs
        archive = Path(game_inputs(cfg)["archive"])
    voices, data = selection(base, rows, archive, layered=layered)
    if index.get("nativeAudio", {}) != voices:
        raise ValueError("Engine audio changed. Rebuild startup with Vise Forge before launch.")
    if data is None:
        if SYNTH_FILE in index.get("stagedFiles", {}) or (provider / SYNTH_FILE).exists():
            raise ValueError("Unexpected engine recipe file")
        return None
    path = provider / SYNTH_FILE
    ordinary_path(path)
    digest = hashlib.sha256(data).hexdigest()
    if (not recipes(index) or index["stagedFiles"][SYNTH_FILE] != digest or
            path.stat().st_size != len(data) or path.stat().st_nlink != 1 or path.read_bytes() != data):
        raise ValueError("Engine recipe changed. Rebuild startup before launch.")
    return digest
