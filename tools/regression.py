"""Run regression tests with synthetic resources and fresh user state."""
from pathlib import Path
import argparse, json, os, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--progress-results", type=Path, help="Record machine-readable per-test outcomes.")
args = parser.parse_args()
# Windows can expose a short profile alias in TEMP. Use the runner's
# scratch volume when available and give every child the same resolved base.
scratch = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()).resolve(strict=True)
with tempfile.TemporaryDirectory(dir=scratch) as session:
    env = dict(os.environ, LOCALAPPDATA=session, APPDATA=session,
               TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PYTHONPATH=os.pathsep.join(str(root/p) for p in (".","compiler","research","studio")))
    if os.name != "nt":
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            env[key] = str(Path(session) / key)
    subprocess.run([sys.executable, "tests/generate.py"], cwd=root, env=env, check=True)
    outcomes = {}
    failed = False
    for folder in ("studio","tests"):
        if args.progress_results is None:
            subprocess.run([sys.executable,"-m","unittest","discover","-s",folder,"-v"],
                           cwd=root, env=env, check=True)
        else:
            report = Path(session) / f"{folder}.json"
            result = subprocess.run([sys.executable, "tools/progress_unittest.py", folder, str(report)],
                                    cwd=root, env=env)
            failed |= result.returncode != 0
            if report.is_file():
                outcomes.update(json.loads(report.read_text(encoding="utf-8")))
    if args.progress_results is not None:
        args.progress_results.parent.mkdir(parents=True, exist_ok=True)
        args.progress_results.write_text(json.dumps({"tests": outcomes, "success": not failed}, sort_keys=True),
                                         encoding="utf-8")
        raise SystemExit(1 if failed else 0)
