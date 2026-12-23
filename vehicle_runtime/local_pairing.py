"""User-scoped approval of one exact source-built pair for native evaluation."""
import hashlib
import json
import os
from pathlib import Path
import re
from .platform_support import local_app_data

from .compatibility import BUILD, COMPONENTS

RUNNER_PROFILES = {
    "larp-city": ("cb5d7f63daea6511946979887c7ffceb70fa6669", "larp", "1.2.5 reference"),
    "vodka-072": ("eeb86aeed707beb080e1be68b2aec411ac8d9cbd", "vodka", "0.7.2"),
}


REVISIONS = json.loads(Path(__file__).with_name("runner-revisions.json").read_text(encoding="utf-8"))
RUNNER_PROFILES.update({
    key: (entry["revision"], entry.get("binary", "vodka"), entry["version"])
    for key, entry in REVISIONS["profiles"].items()
})


# Exact Windows runner-bundle release. This is profile eligibility only:
# the host, all components and the separate SDK runtime still require local approval.
UPSTREAM_097 = {
    "profiles/1.0.2.1.json": "4716aff968e8541f5920d983673c901961a6a1db96353110e928ff70d6bdfa22",
    "profiles/natives.1.0.2.1.json": "2ae5631f14f1c71ba3309ec6371226841128af288c10c6068c3819b2e24e15fd",
    "vise_core.dll": "db3e5c593e59865d51eb7619873fc8bd6bfc9089377f1534d3e2aa052b435c0e",
    "xinput1_4.dll": "bd1106b3ab66c4a902d23bd49e8696b08c7a7633d85d8511d309f87137323d6d",
    "plugins/vise-menu.asi": "c51675c73b779aad2e5a64da1132e978f1524ee7d997ff38ef5c4fc7f0578aa5",
    "plugins/vise-vfs.asi": "ac7cb4a1170b564b922fe9d0ec7a910eafc1db81e2d14e47ead0b3aebebc8c3d"
}


def reviewed_profiles(pair, expected=COMPONENTS):
    """Match the selected policy, requiring the whole release for upstream VISE."""
    if set(pair) != set(expected):
        return False
    matches = [pair.get(k) == v for k, v in UPSTREAM_097.items()]
    if any(matches):
        return all(matches)
    return all(pair[k] == v for k, v in expected.items() if k.startswith("profiles/"))


def approval_path(executable):
    key = hashlib.sha256(str(executable.resolve()).casefold().encode("utf-8")).hexdigest()
    return local_app_data() / "VehicleForge" / "LocalRunnerApprovals" / f"{key}.json"


def approval(executable, fingerprint):
    """Resolve local policy by path and host hash, never by runner-supplied metadata."""
    try:
        path = approval_path(executable)
        if path.resolve() != path or path.stat().st_size > 32_768:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        revision, binary, _ = RUNNER_PROFILES[data["runner"]]
        if (data["schema"], data["titleBuild"], data["startupAbi"], data["upstreamRevision"],
            data["hostSha256"], executable.name.casefold(), data["scope"]) != (
            1, BUILD, 1, revision, fingerprint, binary + ".exe", "local-native-evaluation"
        ):
            return None
        pair = data["componentSha256"]
        if set(pair) != set(COMPONENTS) or not all(re.fullmatch("[a-f0-9]{64}", s) for s in pair.values()):
            return None
        if not reviewed_profiles(pair):
            return None
        return data
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None
