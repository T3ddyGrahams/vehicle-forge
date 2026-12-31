"""Resume local donor qualification. No game data is shipped or written into Git.

Run from the root using the configured Studio environment:
    python tools/qualify_donors.py --work <private-output-folder>
Each complete result is atomically saved before moving on to the next model.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/p) for p in ("compiler", "research", "studio", ".")]
import donor_probe
import donor_sources
import game_resources
from local_game_resources import LocalGameResources
import reference_data
import title_data


def stamp():
    digest = hashlib.sha256(donor_sources.INDEX_SHA.encode())
    for module in (donor_probe, title_data):
        digest.update(Path(module.__file__).read_bytes().replace(b"\r\n", b"\n"))
    for rel in ("research/startup_component", "research/startup_family", "research/component_catalog",
                "compiler/body_attachments", "compiler/drive_profiles", "compiler/handling_info", "compiler/reference_data",
                "compiler/donor_sources", "compiler/deformation_lattice", "compiler/wheel_topology"):
        digest.update((ROOT/(rel+".py")).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def run(work, names=(), *, fresh=False):
    env = reference_data.environment(game_resources.home(), compile_only=True)
    reader = LocalGameResources(env["title"])
    reader.verify_title()
    archive, fallback = reader.archive("packs.rpf"), Path(env["catalog"])
    stock = title_data.read_catalogue(archive)
    models = title_data.definitions(stock)
    donor_sources.verify_inventory(models)
    fingerprint = dict(code=stamp(), sources=reader.snapshot())
    names = sorted(set(names or models))
    if set(names) - models.keys():
        raise ValueError("Unknown identities")
    stage = work/"structure"
    game_resources.check_output(stage)
    results = {}
    start = time.monotonic()
    for i, name in enumerate(names, 1):
        path = stage/(name+".json")
        if not fresh and path.is_file() and not path.is_symlink():
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("stamp")==fingerprint and record.get("model")==name:
                results[name] = record["result"]
                continue
        result = donor_probe.probe(archive, fallback, stock, name)
        results[name] = result
        game_resources.write_json(path, dict(stamp=fingerprint,model=name,result=result))
        print(f"{i}/{len(names)} {name} {result['stage']} {result.get('reason','ok')}", flush=True)
    if reader.snapshot() != fingerprint["sources"]:
        raise ValueError("Resources changed during qualification")
    print(Counter(r["stage"] for r in results.values()), round(time.monotonic()-start,2), flush=True)
    return results


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("models", nargs="*")
    args = parser.parse_args()
    run(args.work.resolve(), args.models, fresh=args.fresh)
