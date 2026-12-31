"""Stock runner contracts. A structural match alone never grants execution."""
from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import mmap
import re

from . import player


class Status(StrEnum):
    VERIFIED = "Verified"
    COMPATIBLE = "Compatible"
    EXPERIMENTAL = "Experimental"
    UNSUPPORTED = "Unsupported"
    UNTRUSTED = "Untrusted"


@dataclass(frozen=True)
class Adapter:
    label: str
    executable: str
    config: str
    markers: tuple[bytes, ...]
    components: str = ""
    graphics: str = ""


_TITLE = b"b99f876b74d4a77f03af5f878223b27bd647b5c35a79d5decd9f716504239e93"
_COMMON = (_TITLE, b"xinput1_4.dll", b"D3D12Core.dll")
_LARP = _COMMON + (b"--execute", b"LARP_DATA_DIR", b"LARP_CACHE_DIR", b"LARP_NO_MODS",
                   b"LARP_SHADER_REPLACE", b"shader-replace")
ADAPTERS = {
    "continued": Adapter("VODKA Continued · Classic", "vodka-continued.exe", "launcher-config.json",
                         _LARP + (b"LARP_MODS_DIR", b"vodka-continued"), graphics="vodka-0.9.0"),
    "tequila": Adapter("Tequila · Classic", "tequila.exe", "launcher-config.json",
                       _LARP + (b"LARP_MODS_DIR", b"tequila"), graphics="vodka-0.9.0"),
    "vodka": Adapter("VODKA", "vodka.exe", "launcher-config.json",
                     _LARP + (b"LARP_MODS_DIR", b"vodka"), graphics="vodka-0.9.0"),
    "lmb": Adapter("LARP More Better", "larp.exe", "lmb.toml",
                   _LARP + (b"LARP_CONFIG", b"LARP_TTAS_SPINFIX", b"LARP_RECOMP_SYNC"),
                   graphics="lmb-0.8.1"),
    "darner": Adapter("Darner", "darner.exe", "folders.txt / settings.ini",
                      _COMMON + (b"DARNER_GAME_DIR", b"DARNER_DATA_DIR", b"DARNER_CACHE_DIR",
                                 b"darner-native.exe", b"darner_native.dll", b"render.pack",
                                 b"game_scarlett_master.exe", b"execute"), components="native"),
}

# Byte comparisons against the official single-file releases. These are origin
# pins, not evidence that a player completed a gameplay test.
DARNER = {
    "darner-2026.12.26.01": "6123c1d22903d987f9325cb4fb4a3a56f3a0195564e56394e9de61c49b67245c",
    "darner-2026.12.25.01": "8d4682890b4eab29722c6bb5cee10222394f2304fcde1ff04b975e34741ddc95",
}
UNVERIFIED = "unverified inventory"
ORIGIN_WARNING = "Runner origin unverified. Compatibility remains unconfirmed until tested in game."
GAMEPLAY = {"vodka-0.9.0", "lmb-0.8.1"}


_MOONSHOT = Adapter("LARP More Better · Moonshot", "larp.exe", "Private LMB session", ())


def direct_title(target):
    return adapter(target) is _MOONSHOT


_PORTABLE = Adapter("Portable runner", "", "Private session paths", _COMMON + (b"--execute",))


def adapter(target):
    family = (target or "").partition("-")[0]
    if family == "moonshot":
        return _MOONSHOT
    return _PORTABLE if family == "portable" else ADAPTERS.get(family)


def portable(target):
    return adapter(target) is _PORTABLE


def label(target):
    if portable(target):
        product = (release(target) or {}).get("product", "")
        if isinstance(product, str) and re.fullmatch(r"[\w .+()-]{1,64}", product):
            return product
    return adapter(target).label


def is_darner(target):
    return adapter(target) is ADAPTERS["darner"]


def args(target, title):
    if is_darner(target):
        from .darner import arguments
        return arguments(title)
    return ["run", str(title), "--execute", "--", "-skipToIIS"]


def component_root(folder, target):
    contract = adapter(target)
    return folder / contract.components if contract else folder


def generated(path):
    """The launcher's own second-stage executable is never a runner choice."""
    if path.parent.name.casefold() != "native":
        return False
    if path.name.casefold() in {"tequila.exe", "tequila-native.exe", "vodka-native.exe", "vodka-continued.exe"}:
        return True
    return path.name.lower() == "darner.exe" and (
        (path.parent.parent / "darner.exe").is_file() or (path.parent / "darner_native.dll").is_file())


def moonshot(path):
    return path.name.lower() == "larp.exe" and any(
        (path.parent / name).is_file() for name in ("larp_hal.dll", "larp_runtime.dll", "tools/larp_runtime.dll"))


def probe(path, family, *, verified_name=False):
    """Read-only negative checks. Do not execute --help, parse arbitrary manifests or infer provenance."""
    from . import runner_contract
    contract = adapter(family)
    if not contract or generated(path) or runner_contract.helper(path.name):
        return "Select the original program in the installation folder."
    if direct_title(family):
        # The full manifest pair and binary contract are checked by stock_player._runtime.
        return "" if moonshot(path) else "Restore the complete LMB Native Setup folder."
    if portable(family) or (not verified_name and path.name.casefold() != contract.executable):
        from .runner_identity import pe_metadata
        actual, _ = runner_contract.contract(path, product=pe_metadata(path)[0])
        if actual != family:
            return "Runner interface could not be confirmed. Select the complete x64 runner."
        if portable(family):
            return runner_contract.layout_issue(path, player.digest(path))
    if moonshot(path):
        return "Moonshot uses another runtime. Choose a separate supported installation."
    if family in ("continued", "tequila") and not (path.parent / "shader-replace").is_dir():
        return "Select the complete Classic installation including shader-replace."
    player.regular(path)
    if player.executable_architecture(path) != "x64" or path.stat().st_size > 512 * 1024**2:
        return "A complete Windows x64 runner is required."
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data.find(_TITLE) < 0:
            return "No evidence of support for the required game build."
        for token in contract.markers:
            if token != _TITLE and data.find(token) < 0:
                return "Runner interface could not be confirmed (" + token.decode() + ")."
    return ""


def dynamic(target):
    return bool(re.fullmatch(r"[a-z]+-stock-[0-9a-f]{64}", target or "") and adapter(target))


def _receipt(sha):
    # Local, user-scoped evidence lives outside both the source and staged player.
    from .platform_support import local_app_data
    return local_app_data() / "VehicleForge" / "LocalRunnerApprovals" / "Stock" / (sha + ".json")


def release(target):
    if not dynamic(target):
        return None
    sha = target.rsplit("-", 1)[1]
    path = _receipt(sha)
    player.regular(path)
    if path.is_file() and path.stat().st_size <= 4096:
        data = json.loads(path.read_bytes())
        if (isinstance(data, dict) and data.get("schema") == 1 and data.get("target") == target
                and data.get("source") in ("official release", "independent SHA-256", UNVERIFIED)
                and re.fullmatch("[0-9a-f]{64}", str(data.get("runtime", "")))
                and re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){2,3}|unknown", str(data.get("version", "")))):
            return data
        raise ValueError("Invalid local runner verification. Verify this release again.")
    return None


def version(target):
    if target in DARNER:
        return target.split("-", 1)[1]
    if dynamic(target):
        return (release(target) or {}).get("version", "unknown")
    from .local_pairing import RUNNER_PROFILES
    return RUNNER_PROFILES[target][2]


def match(path, sha):
    """Match the outer executable to an exact inventory. Origin is tracked separately."""
    if not re.fullmatch("[0-9a-f]{64}", sha) or generated(path):
        return None
    from .runner_contract import helper
    if path.suffix.casefold() != ".exe" or path.parent.name.casefold() == "native" or helper(path.name):
        return None
    for target, digest in DARNER.items():
        if sha == digest:
            return target
    receipt = _receipt(sha)
    if not receipt.is_file():
        return None
    player.regular(receipt)
    record = json.loads(receipt.read_bytes()) if receipt.stat().st_size <= 4096 else None
    if not isinstance(record, dict):
        raise ValueError("Invalid local runner verification. Verify this release again.")
    direct = "moonshot-stock-" + sha
    if record.get("target") == direct and moonshot(path) and release(direct):
        return direct
    generic = "portable-stock-" + sha
    if record.get("target") == generic and release(generic):
        return generic
    for family, spec in ADAPTERS.items():
        target = family + "-stock-" + sha
        if record.get("target") != target or not release(target):
            continue
        if path.name.casefold() == spec.executable:
            return target
        if (not any(path.name.casefold() == item.executable for item in ADAPTERS.values())
                and not (path.parent / spec.executable).exists()):
            # A renamed program is accepted only with the approved inventory
            # reconstituted under the original distribution name.
            from .stock_player import installation_issue
            if not installation_issue(path, target):
                return target
    return None


def pins(target):
    if target in DARNER:
        sha = DARNER[target]
        return sha, hashlib.sha256(json.dumps({"darner.exe": sha}, separators=(",", ":")).encode()).hexdigest()
    data = release(target)
    if data:
        return target.rsplit("-", 1)[1], data["runtime"]
    return None


def classify(row):
    """Keep title selection and VISE approval independent from host compatibility."""
    target, hint = row.get("profile_id"), row.get("identity")
    if row.get("installation_issue") or (hint and hint.problem):
        return Status.UNSUPPORTED
    if row.get("origin_unverified"):
        return Status.EXPERIMENTAL
    if row.get("native_offer") or row.get("native_bound"):
        return Status.COMPATIBLE if not row.get("native_repair") else Status.EXPERIMENTAL
    if row.get("original_vfs") or row.get("prepare_original"):
        return Status.VERIFIED if target in GAMEPLAY else Status.COMPATIBLE
    if row.get("abi") == 1 and row.get("pairing_status") == "verified":
        return Status.EXPERIMENTAL if (target or "").startswith("pascal") else Status.COMPATIBLE
    if row.get("player_eligible") or row.get("support_available"):
        return Status.COMPATIBLE
    if hint and hint.family:
        return Status.UNTRUSTED if row.get("reviewable") else Status.EXPERIMENTAL
    return Status.UNSUPPORTED if row.get("recognized") else Status.UNTRUSTED
