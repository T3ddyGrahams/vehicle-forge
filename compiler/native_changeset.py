# SPDX-License-Identifier: GPL-3.0-only
"""Use the locally built Vehicle Forge helper for the protected stock changeset."""
import hashlib
from pathlib import Path
import subprocess
import sys

from build_events import run_tool
from provider_inputs import materialize
from reference_data import changeset_from_bytes
from vehicle_runtime.platform_support import tool_path


def prepare_protected_changeset(title):
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    helper = tool_path(root / "tools" / "vehicle-texture-dictionary")
    from vehicle_runtime.helper_status import capabilities
    info=capabilities(helper)
    if info is None:
        raise ValueError("The current integrated resource reader is missing or cannot start. Return to Original game files, select Retry and let Studio prepare the native helper.")
    if not info["protectedReader"]:
        raise ValueError("This computer does not support the AVX2 instructions required by the protected resource reader. Select an existing authorized startup META/XML file or use an AVX2-capable Windows x64 computer.")
    try:
        result = run_tool(
            [str(helper), "--read-stock-changeset", str(title)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=120, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("The integrated resource reader timed out. Check drive access and retry; an authorized existing META/XML file remains available as a fallback.") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[:300]
        raise ValueError(detail or f"The local reader exited with status {result.returncode}.")
    data = changeset_from_bytes(result.stdout)
    return materialize(data, hashlib.sha256(data).hexdigest(), ".meta")
