# SPDX-License-Identifier: GPL-3.0-only
"""Prepare a private Studio runtime layer from a reviewed Vise Forge production build.

Run against the source tree used to stage Studio. Copy both output files into
that *new* staging directory. Never patch a running Studio or a saved profile.
The digest and revision come from the trusted local build, not from discovery
of an archive on the end user's machine.
"""
import argparse
import ast
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vehicle_runtime import player
from vehicle_runtime.runtime_capability import exported_function


def _pins(archive, sha256, source):
    if (not re.fullmatch("[a-f0-9]{64}", sha256) or not re.fullmatch("[a-f0-9]{40}", source)
            or not player.exact(archive, sha256)):
        raise ValueError("Check the reviewed build SHA-256 and source revision.")
    with zipfile.ZipFile(archive) as z:
        player.check_entries(z, root=archive.stem)
        prefix = archive.stem + "/"
        names = {*player.FORGE_0910, player.MOD_ENTRY}
        files = names | set(player.FORGE_NOTICES) | set(player.MOD_NOTICES)
        if set(z.namelist()) != {prefix + k for k in files | {"manifest.json"}}:
            raise ValueError("Unexpected private runtime contents.")
        if (z.getinfo(prefix + "manifest.json").file_size > 32768
                or any(not 0 < item.file_size <= 16 * 1024**2 for item in z.infolist())):
            raise ValueError("Unexpected private component size.")
        manifest = json.loads(z.read(prefix + "manifest.json"))
        ver = manifest["version"]
        components = manifest["components"]
        if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-forge\.[0-9]+", ver)
                or archive.name != f"Vise-Forge-{ver}-windows-x64.zip"
                or manifest != dict(schema=1, version=ver, source=source,
                                    upstream=player.FORGE_UPSTREAM, components=components)
                or set(components) != names
                or any(components[k] != h for k, h in player.FORGE_0910.items() if k.startswith("profiles/"))):
            raise ValueError("Check the matching runtime, source and supported game profiles.")
        # Read both entry paths, even though no installation can ever use both.
        import hashlib
        sizes = {}
        for name in sorted(files):
            data = z.read(prefix + name)
            sizes[name] = len(data)
            if name in names and hashlib.sha256(data).hexdigest() != components[name]:
                raise ValueError("Private component failed verification: " + name)
            if name == "plugins/vise-menu.asi" and b"VISE_FORGE_SCENE_PLAN" in data:
                raise ValueError("Test scenes are not permitted in a Studio build.")
            if name == player.MOD_ENTRY and not all(exported_function(data, e) for e in (
                    "VehicleForgeSession2", "VehicleForgeStreamCatalogue1")):
                raise ValueError("The reviewed mod entry lacks session streaming.")
            if name == "plugins/vise-vfs.asi" and not exported_function(data, "ViseForgeStreamCatalogue1"):
                raise ValueError("The reviewed VFS component lacks catalogue streaming.")
    return dict(FORGE_VERSION=ver, FORGE_SOURCE=source, LAYERED_URL="", LAYERED_PIN=sha256,
                LAYERED_SIZE=archive.stat().st_size,
                FORGE_0910={k: components[k] for k in sorted(player.FORGE_0910)},
                MOD_PIN=components[player.MOD_ENTRY], STREAM_CATALOGUE=True,
                LAYERED_FOOTPRINT=sum(sizes.values()) - sizes[player.MOD_ENTRY],
                MOD_FOOTPRINT=sum(sizes.values()) - sizes["xinput1_4.dll"])


def _render(source, values):
    """Update only named, top-level build declarations in the new copy."""
    lines = source.splitlines(keepends=True)
    found = set()
    for node in reversed(ast.parse(source).body):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        key = getattr(node.targets[0], "id", None)
        if key in values:
            if key in found:
                raise ValueError("Duplicate runtime declaration: " + key)
            found.add(key)
            value = values[key]
            literal = repr(value) if isinstance(value, bool) else json.dumps(value, indent=4)
            lines[node.lineno-1:node.end_lineno] = [f"{key} = {literal}\n"]
    if found != set(values):
        raise ValueError("Missing runtime declarations in this source snapshot.")
    result = "".join(lines)
    compile(result, "player.py", "exec")
    return result


def stage(archive, output, sha256, source):
    output = output.absolute()
    if output.exists() or output.is_symlink() or output.resolve() != output:
        raise ValueError("Choose a new private staging directory.")
    archive = archive.absolute()
    values = _pins(archive, sha256, source)
    module = Path(player.__file__)
    rendered = _render(module.read_text("utf-8"), values)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        draft = Path(temp) / "layer"
        dest = draft / "Offline" / archive.name
        dest.parent.mkdir(parents=True)
        shutil.copyfile(archive, dest)
        if not player.exact(dest, sha256):
            raise ValueError("The runtime archive changed during preparation.")
        staged = draft / "vehicle_runtime" / module.name
        staged.parent.mkdir()
        staged.write_text(rendered, "utf-8", newline="\n")
        draft.rename(output)
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()
    print(json.dumps(stage(args.archive, args.output, args.sha256, args.source), indent=2))
