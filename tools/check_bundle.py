"""Check the actual PyInstaller collection before accepting a Windows build."""
import ast
import hashlib
from pathlib import Path
import sys


def verify(root, python_roots):
    work = root / "build/VehicleForge"
    dist = root / "dist/VehicleForge"
    entries = ast.literal_eval((work / "COLLECT-00.toc").read_text(encoding="utf8"))[0]
    allowed = {work / "VehicleForge.exe", root / "tools/vehicle-texture-dictionary.exe"}
    found = set()
    for dest, source, kind in entries:
        src = Path(source).resolve(strict=True)
        if "windowsapps" in src.as_posix().lower() or "imagecodecs" in str(src).lower():
            raise ValueError("Disallowed ambient dependency")
        if kind not in {"BINARY", "EXTENSION", "EXECUTABLE"}:
            continue
        if src not in allowed and not any(src.is_relative_to(base) for base in python_roots):
            raise ValueError("Unexpected binary origin for " + dest)
        output = (dist if kind == "EXECUTABLE" else dist / "_internal") / dest
        if not output.resolve().is_relative_to(dist) or output in found:
            raise ValueError("Unexpected output layout")
        if hashlib.sha256(output.read_bytes()).digest() != hashlib.sha256(src.read_bytes()).digest():
            raise ValueError("Binary changed during collection " + dest)
        found.add(output)
    actual = {p for p in dist.rglob("*") if p.suffix.lower() in {".exe", ".dll", ".pyd", ".asi"}}
    if not actual or actual != found:
        raise ValueError("Untracked or missing native file in bundle")
    for name in ("runner-revisions.json", "runner-dependencies.json"):
        relative = Path("vehicle_runtime") / name
        bundled = dist / "_internal" / relative
        if not bundled.is_file() or bundled.read_bytes() != (root / relative).read_bytes():
            raise ValueError(f"Missing or changed runner metadata in bundle: {name}")
    print("Verified binary origins", len(found))


if __name__ == "__main__":
    verify(Path.cwd().resolve(), [Path(p).resolve() for p in (sys.prefix, sys.base_prefix)])
