# SPDX-License-Identifier: GPL-3.0-only
"""Read-only evidence for Studio-launched native mods. Never used to grant trust."""
from pathlib import Path
import re

from . import layered_startup, stock_vfs
from .core import load
from .package_storage import ordinary_path

INITIALIZED = "Runtime initialized"
REGISTERED = "Native add-ons registered"


def evaluate(lines, runtime, models, handling):
    """A stream ID alone proves neither an active catalogue nor a working vehicle."""
    boots = [line for line in lines if "vise_core bootstrap started;" in line]
    if len(boots) != 1 or not boots[0].endswith("; root=" + str(runtime)):
        return ""
    if any(line.startswith("[ERROR]") for line in lines):
        return ""
    catalogues = [match[1] for line in lines if (match := re.search(
        r"native map catalog load complete: files=[1-9]\d*, entries=([1-9]\d*)$", line))]
    handlers = [match[1] for line in lines if (match := re.search(
        r"live native handler verification: verified=(\d+), skipped=0$", line))]
    if len(catalogues) != 1 or handlers != catalogues:
        return ""
    if sum(s.endswith("plugin directory load complete: loaded=2, failed=0, plain=0") for s in lines) != 1:
        return ""
    if not models or not set(handling) <= set(models):
        return INITIALIZED
    expected = stock_vfs.stream_keys(models, handling)
    edits = sum(name.endswith(".zft") for name in expected) + bool(handling)
    patch = f"xml patch {layered_startup.TARGET} base=stock xml_patch: applied={edits} " \
            "skipped=0 missing=0 warnings=0 errors=0 conflicts=0"
    if (sum(s.endswith(patch) for s in lines) != 1 or not any(
            "[stream:intercepted_at_mount] vehicle_metadata.zmt (verified vehicle catalogue bound at native mount)"
            in s for s in lines)):
        return INITIALIZED
    mods = runtime / "mods"
    redirect = "redirect common:/sdk_addons/vehiclehandling.zmt -> " + str(mods / "common/sdk_addons/vehiclehandling.zmt")
    if handling and not any(s.endswith(redirect) for s in lines):
        return INITIALIZED
    try:
        stock_vfs.observed_slots(lines, mods / "stream/addon", expected)
    except ValueError:
        return INITIALIZED
    return REGISTERED


def binding(manifest):
    pair = manifest["pairing"]
    return dict(host=pair["hostSha256"], archive=pair["archiveSha256"], body=manifest["body"],
                session=manifest["files"]["VehicleForge/session/ready.txt"])


def current(base, manifest):
    """Never reuse an old log after restart, package update, or process ID recycling."""
    from .package_status import process_stamp
    try:
        receipt = base / "studio-active.json"
        if not receipt.is_file():
            return ""
        ordinary_path(receipt)
        if receipt.stat().st_size > 2 * 1024**2:
            return ""
        launch = load(receipt)
        if (not launch.get("stamp") or launch.get("native") != binding(manifest)
                or launch["revisions"] != manifest["revisions"]
                or launch["models"] != sorted(manifest["revisions"])
                or process_stamp(launch["pid"]) != launch["stamp"]):
            return ""
        runtime = Path(manifest["pairing"]["mods"]) / "VehicleForge/runtime"
        log = runtime / "vise.log"
        ordinary_path(log)
        info = log.stat()
        if (not log.is_file() or info.st_nlink != 1 or info.st_mtime_ns < launch["startedNs"]
                or not 0 < info.st_size <= 8 * 1024**2):
            return ""
        with log.open("rb") as stream:
            data = stream.read(info.st_size)
        return evaluate(data.decode("utf8", errors="replace").splitlines(), runtime,
                        launch["models"], launch["handling"])
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return ""
