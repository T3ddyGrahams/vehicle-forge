"""Isolated, headless Play command for a reviewed Vehicle Forge launcher link."""
import base64
import ctypes
from pathlib import Path
import sys

if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Native runner operations require Windows.")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import project
        from vehicle_runtime.launcher_link import play
        options = [base64.b64decode(arg[1:], validate=True).decode("utf8") for arg in sys.argv[3:]]
        raise SystemExit(play(*sys.argv[1:3], *options))
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc) + "\nCheck the workspace and runner in Studio.",
                                         "Vehicle Forge", 16)
        raise SystemExit(1)
