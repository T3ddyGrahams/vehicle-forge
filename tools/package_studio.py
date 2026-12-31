"""Create signed Windows archives from an explicitly staged distribution, never a live workspace."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from vehicle_runtime import app_release as release


def download(tag):
    return release.REPO+"/releases/download/"+tag+"/"+release.filename(tag)


def refresh_readme(path, tag):
    text = path.read_text(encoding="utf-8")
    # Accept both the legacy inline slot and a badge on its own Markdown line.
    pattern = r"(?<=<!-- alpha-link -->)\n?.*?\n?(?=<!-- /alpha-link -->)"
    badge = ("[![Download Latest Alpha](https://img.shields.io/badge/Download_Latest_Alpha-"
             "Windows_x64-54dfc2?style=for-the-badge&labelColor=18232e)]("+download(tag)+")")
    # A leading HTML comment makes GitHub treat the entire line as raw HTML.
    text, count = re.subn(pattern, f"\n{badge}\n", text)
    release.require(count == 1, "Missing README download slot.")
    path.write_text(text, encoding="utf-8", newline="\n")


def sign(key, path, doc):
    data = json.dumps(doc, sort_keys=True, indent=2).encode("utf-8")
    release.write(path, data)
    ps = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-File", str(ROOT/"tools/sign_distribution.ps1"),
                    "-KeyPath", str(key), "-File", str(path)], check=True)
    release.authenticate(data, Path(str(path)+".sig").read_bytes())


def package(root, out, key, revision, runtime, *, tag=release.VERSION, kind="candidate"):
    release.require(kind in ("candidate", "release") and not out.exists() and not out.is_relative_to(root))
    release.require(not key.is_relative_to(root) and not (root/".git").exists())
    files = {}
    for p in root.rglob("*"):
        release.safe(p)
        if p.is_file():
            release.require(p.suffix.lower() not in (".dpapi", ".pfx", ".pem", ".key", ".lnk", ".log", ".pyc")
                            and ".git" not in p.parts, "Unexpected private or generated file.")
            files[p.relative_to(root).as_posix()] = release.checksum(p)
    release.validate_names(files)
    release.require(release.REQUIRED <= files.keys() and release.INDEX not in files)
    name = release.filename(tag)
    prefix = dict(schema=1, platform="Windows-x64", version=tag, package=name, revision=revision, kind=kind)
    release.require(files["Offline/Vise-Forge-"+runtime["version"]+"-windows-x64.zip"] == runtime["sha256"])
    release.require(re.fullmatch(r"[a-f0-9]{12,64}", revision))
    out.mkdir(parents=True)
    sign(key, root/release.INDEX, dict(prefix, files=files, runtime=runtime["version"], runtimeSha256=runtime["sha256"]))
    release.inspect(root, tag, kinds=(kind,))
    archive = out/name
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for relative in sorted([*files, release.INDEX, release.INDEX+".sig"]):
            z.write(root/relative, relative)
    with zipfile.ZipFile(archive) as z:
        release.require(z.testzip() is None)
        release.require(all(hashlib.sha256(z.read(p)).hexdigest() == sha for p, sha in files.items()))
    outer = dict(prefix, size=archive.stat().st_size, sha256=release.checksum(archive))
    sign(key, out/(name+".manifest.json"), outer)
    sums = "".join(release.checksum(p)+"  "+p.name+"\n" for p in sorted(out.iterdir()))
    release.write(out/"SHA256SUMS.txt", sums.encode("ascii"))
    return outer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-readme", action="store_true")
    parser.add_argument("--staged", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--runtime-manifest", type=Path)
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    if args.refresh_readme:
        refresh_readme(ROOT/"README.md", release.VERSION)
        return
    if not all((args.staged, args.output, args.key, args.revision, args.runtime_manifest)):
        parser.error("Provide the staged folder, empty output location, signing key, revision and runtime manifest.")
    root = args.staged.resolve(strict=True)
    source = (root/"vehicle_runtime/app_release.py").read_text(encoding="utf8")
    release.require(f'VERSION = "{release.VERSION}"' in source and release.PUBLIC in source)
    print(package(root, args.output.resolve(), args.key.resolve(strict=True), args.revision,
                  json.loads(args.runtime_manifest.read_bytes()), kind="release" if args.release else "candidate"))


if __name__ == "__main__":
    main()
