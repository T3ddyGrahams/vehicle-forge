"""Read-only public input check. Never load a runner or consult local approvals."""
from pathlib import Path
import argparse
import json
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools.check_bundle import verify
from vehicle_runtime import compatibility, player, player_component, source_player, stock_player
from vehicle_runtime.runner_selection import executable_architecture


def check_executable(path, expected):
    player.regular(path)
    sha = player.digest(path)
    name, abi = compatibility.HOSTS.get(sha, ("unknown", 0))
    manifest = compatibility.PROFILES.get(name)
    if manifest:
        manifest.validate(abi)
    if not manifest or manifest.profile_id != expected or executable_architecture(path) != "x64":
        raise ValueError(f"Unverified original for {expected}.")
    missing = []
    if "startup-v1" not in manifest.capabilities:
        missing.append("startup-v1")
    if "archive-overlay-v1" not in manifest.capabilities:
        missing.append("archive-overlay-v1")
    pin = player_component.review(expected)
    public = bool(pin and pin.url)
    # Missing ABI-1 capabilities remain visible. A byte-identical private
    # player can use a separate transport, subject to volume and pairing checks.
    direct = stock_player.available(path, expected, sha)
    return dict(profile=expected, executable=path.name, sha256=sha, startupAbi=abi,
                missing=missing, originalVfs=direct, requiresGameHardlinks=direct,
                needsPrivateHost=bool(missing and not direct and expected in player.HOSTS.values()),
                publicComponent=public, preparation="original-vfs" if direct else
                "verified-download" if public else "no-public-package",
                recipe=source_player.recipe(expected))


def check(archive, vodka, lmb):
    files = verify(archive)
    with zipfile.ZipFile(archive) as source:
        inventory = "vehicle_runtime/stock-runtime.json"
        if source.read("vehicle-forge-main/" + inventory).replace(b"\r\n", b"\n") != (ROOT / inventory).read_bytes().replace(b"\r\n", b"\n"):
            raise ValueError("Check the same runner inventory as the ZIP.")
        for module in ("compatibility", "player", "managed_player", "source_player", "player_component", "runner_selection",
                       "runner_dependencies", "local_pairing", "stock_player", "stock_vfs", "runners",
                       "reference_host", "game_environment", "package_storage"):
            rel = "vehicle_runtime/" + module + ".py"
            if source.read("vehicle-forge-main/" + rel).replace(b"\r\n", b"\n") != (ROOT / rel).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("Check the same source revision as the ZIP.")
    folder = lmb / "bin" if (lmb / "bin").is_dir() else lmb
    inputs = [check_executable(vodka / "vodka.exe", "vodka-0.9.0"),
              check_executable(folder / "larp.exe", "lmb-0.8.1")]
    # Studio selects the standard LMB executable. Report the alternative separately.
    if (folder / "larp-znver5.exe").is_file():
        inputs.append(check_executable(folder / "larp-znver5.exe", "lmb-0.8.1"))
    return dict(files=files, sourceSha256=player.digest(archive), runners=inputs,
                vise=dict(url=player.URL, bytes=player.SIZE, sha256=player.PIN,
                          components=sorted(player.UPSTREAM_097)),
                preflight="blocked" if any(r["missing"] and not (r["publicComponent"] or r["originalVfs"])
                                           for r in inputs[:2]) else "requires-native-validation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "vodka", "lmb"):
        parser.add_argument(name, type=lambda s: Path(s).absolute())
    result = check(**vars(parser.parse_args()))
    print(json.dumps(result, indent=2))
    return 2 if result["preflight"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
