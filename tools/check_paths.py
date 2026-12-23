"""Fail closed on exact local path leaks in built files."""
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vehicle_runtime.platform_support import local_app_data

def check(label, data):
    lower = data.lower()
    for path in (Path.home(),Path.cwd(),local_app_data()):
        for text in (str(path),path.as_posix()):
            for encoding in ("utf-8","utf-16le"):
                if text.lower().encode(encoding) in lower:
                    raise SystemExit(f"Local build path in {label}")

root=Path(sys.argv[1])
for file in ([root] if root.is_file() else root.rglob("*")):
    if file.is_file():
        check(file.name,file.read_bytes())
        if file.suffix.lower()==".zip":
            with zipfile.ZipFile(file) as package:
                for name in package.namelist():
                    check(name,package.read(name))
