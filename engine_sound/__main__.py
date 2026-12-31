"""python -m engine_sound create | preview | cars | play"""
import argparse
import json
from pathlib import Path
import sys
import wave
import zipfile

import numpy as np

from .design import create, load, model_hash, read_json


def scenario():
    """Start, idle, two revs, a pull, a lift and the limiter: (seconds, rpm at the end as a share of the red line or None for idle, throttle, cut)"""
    return ((2.5, None, 0, 0), (0.5, 0.7, 0.8, 0), (1.4, None, 0, 0), (0.6, 0.95, 1, 0), (2.0, None, 0, 0), (4.0, 0.97, 1, 0),
            (0.07, 0.72, 1, 1), (3.0, 0.97, 1, 0), (3.0, 0.35, 0, 0), (1.5, None, 0, 0))


def preview(sound):
    from .control import DT, Starter
    from .synth import Engine
    engine, spec, starter, out = Engine(sound), sound["engine"], Starter(sound), []
    starter.cranking = DT
    out += [engine.step(*starter.step(0.0, 0.0)[:2], False, starter=True) for _ in range(90)]
    starter.catch()
    rpm = spec["idle_rpm"]
    for seconds, part, throttle, cut in scenario():
        first, last, count = rpm, part * spec["redline_rpm"] if part else spec["idle_rpm"], round(seconds / DT)
        for i in range(count):
            rpm = first + (last - first) * (i + 1) / count
            now, pedal, _, motor = starter.step(rpm, throttle)
            out.append(engine.step(now, pedal, True, cut=cut, starter=motor))
    return np.concatenate(out)


def project_engine(path):
    """Model ID and engine data of a Studio project or an exported .vehicle archive."""
    if path.suffix.lower() == ".vehicle" and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            entries = [item for item in archive.infolist() if item.filename == "vehicle.json"]
            if len(entries) != 1 or entries[0].file_size > 4 << 20:
                raise ValueError("Expected one vehicle.json of at most 4 MiB")
            project = json.loads(archive.read(entries[0]).decode("utf-8-sig"))
    else:
        project = read_json(path)
    if isinstance(project, dict) and "engineSound" in project:
        from .settings import installed_recipe
        return project["modelId"], installed_recipe(project)
    config = project.get("config") if isinstance(project, dict) else None
    if not isinstance(config, dict) or "engine" not in config:
        raise ValueError(f"{path.name}: config.engine is missing, see docs/ENGINE_SOUND.md")
    model_hash(project.get("model"))
    return project["model"], config["engine"]


def car_list(catalog, sounds):
    """Only allow exact, distinct entries from the active installed add-on catalog."""
    entries = read_json(catalog)
    if not isinstance(entries, list):
        raise ValueError("Expected a Vehicle Forge add-on catalog")
    installed = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("hash") != model_hash(entry.get("model")) or entry["hash"] in installed:
            raise ValueError("Invalid or conflicting add-on identity in catalog")
        installed[entry["hash"]] = entry["model"]
    lines = []
    for sound in sounds:
        key, model = sound["model_hash"], sound["model"]
        if installed.pop(key, None) != model:
            raise ValueError(f"{model}: duplicate or missing add-on in catalog")
        lines.append(f"{key} {model}\n")
    return "".join(lines)


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="python -m engine_sound", description="Engine sound calculated from engine data.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("create", help="calculate and check the sound of a project, about a minute")
    command.add_argument("project", type=Path)
    command.add_argument("output", type=Path)
    command = commands.add_parser("preview", help="write a WAV with start, idle, revs, pull, lift and overrun")
    command.add_argument("sound", type=Path)
    command.add_argument("output", type=Path)
    command = commands.add_parser("cars", help="write the car list of the telemetry plugin")
    command.add_argument("folder", type=Path)
    command.add_argument("--catalog", type=Path, required=True, help="active runtime catalog.json")
    command.add_argument("sounds", type=Path, nargs="+")
    command = commands.add_parser("play", help="play beside a running game until it ends (Windows)")
    command.add_argument("pid", type=int)
    command.add_argument("folder", type=Path)
    command.add_argument("--catalog", type=Path, required=True, help="active runtime catalog.json")
    command.add_argument("sounds", type=Path, nargs="+")
    options = parser.parse_args(arguments)
    try:
        if options.command == "create":
            if options.output.exists():
                raise ValueError(f"{options.output} already exists")
            sound = create(*project_engine(options.project))
            with options.output.open("x", encoding="utf-8", newline="\n") as out:
                out.write(json.dumps(sound, indent=1) + "\n")
            print(f"{options.output}: passed, estimated: {', '.join(sound['estimated']) or 'nothing'}")
        elif options.command == "preview":
            samples = np.rint(preview(load(options.sound)) * 32767).astype("<i2")
            with options.output.open("xb") as out, wave.open(out, "wb") as stream:
                stream.setnchannels(2)
                stream.setsampwidth(2)
                stream.setframerate(48000)
                stream.writeframes(samples.tobytes())
            print(f"{options.output}: {len(samples) / 48000:.1f} s")
        else:
            if len(options.sounds) > 256:
                raise ValueError("At most 256 cars can be monitored")
            sounds = [load(path) for path in options.sounds]
            lines = car_list(options.catalog, sounds)
            listing = options.folder / "cars.txt"
            if options.command == "cars":
                with listing.open("x", encoding="ascii", newline="\n") as out:
                    out.write(lines)
                print(f"{len(sounds)} cars listed")
            elif not 0 < options.pid <= 0xffffffff:
                raise ValueError("Invalid game process ID")
            elif listing.stat().st_size != len(lines) or listing.read_bytes() != lines.encode("ascii"):
                raise ValueError("Stale car list. Create a fresh telemetry folder")
            elif sys.platform != "win32":
                raise ValueError("Playback needs Windows")
            else:
                from .player import run
                print("Game ended. Blocks {}, dropouts {}".format(*run(options.pid, options.folder, sounds)))
    except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
