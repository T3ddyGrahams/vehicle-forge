"""Read-only installation evidence. None of these hints grants startup privileges."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from .local_pairing import RUNNER_PROFILES
from .package_storage import ordinary_path


@dataclass(frozen=True)
class Family:
    display: str
    binaries: tuple
    markers: tuple
    products: tuple
    launchers: tuple = ()


# More specific derivatives precede their base. Versions are intentionally absent.
FAMILIES = {
    "continued": Family("VODKA Continued", ("vodka-continued.exe",),
                        ("vodka-continued-launcher.exe",), ("vodka continued", "vodka-continued"),
                        ("vodka-continued-launcher.exe",)),
    "tequila": Family("Tequila", ("tequila.exe",), ("tequila-launcher.exe",),
                      ("tequila",), ("tequila-launcher.exe",)),
    "darner": Family("Darner", ("darner.exe",), (".darner-root", "darner-settings.txt"), ("darner",)),
    "pascalvodka": Family("PascalVODKA", ("pascalvodka.exe", "vodka-avx1.exe", "vodka.exe", "larp.exe"),
                         ("Run-Pascal.cmd", "Run-Pascal-AVX1.cmd", "meshemu"), ("pascalvodka", "pascal vodka")),
    "lmb": Family("LARP More Better", ("larp.exe", "larp-znver5.exe"),
                  ("lmb.toml", "lmb-launcher.exe", "larp-znver5.exe"), ("larp more better", "larpmorebetter"),
                  ("lmb-launcher.exe", "larp-launcher.exe")),
    "larp-city": Family("LARP City", ("larp.exe",), ("larp-city.exe",), ("larp city", "larpcity"), ("larp-city.exe",)),
    "vodka": Family("VODKA", ("vodka.exe", "larp.exe"),
                    ("vodka-launcher.exe", "vodka-portable.txt"), ("vodka",), ("vodka-launcher.exe",)),
}
NAMES = {n for family in FAMILIES.values() for n in family.binaries}
VERSION = r"\d{1,4}\.\d{1,4}\.\d{1,5}"


def _read(path):
    try:
        ordinary_path(path)
        if path.is_file() and path.stat().st_size <= 1024 * 1024:
            with path.open("rb") as stream:
                return stream.read(65536).decode("utf-8-sig", "replace")
    except (OSError, ValueError):
        pass
    return ""


def _exists(path):
    try:
        ordinary_path(path)
        return path.is_dir() or path.is_file()
    except (OSError, ValueError):
        return False


def pe_metadata(path, *, roles=False):
    """Fixed version and localized product strings, without executing the program."""
    if os.name != "nt":
        return "", ""
    import ctypes as c
    try:
        ordinary_path(path)
        api = c.WinDLL("version.dll", winmode=0x800)
        size = api.GetFileVersionInfoSizeW(str(path), None)
        if not 0 < size <= 1048576:
            return "", ""
        buf, ptr, length = c.create_string_buffer(size), c.c_void_p(), c.c_uint()
        if not api.GetFileVersionInfoW(str(path), 0, size, buf):
            return "", ""
        def query(key):
            return api.VerQueryValueW(buf, key, c.byref(ptr), c.byref(length)) and ptr.value
        version = product = ""
        if query("\\") and length.value >= 16:
            words = c.cast(ptr, c.POINTER(c.c_uint32))
            if words[0] == 0xFEEF04BD and words[2]:
                version = f"{words[2] >> 16}.{words[2] & 65535}.{words[3] >> 16}"
        if query("\\VarFileInfo\\Translation") and length.value >= 4:
            pair = c.cast(ptr, c.POINTER(c.c_uint16))
            table = f"{pair[0]:04x}{pair[1]:04x}"
            fields = ("FileDescription", "OriginalFilename", "InternalName") if roles else ("ProductName",)
            labels = []
            for field in fields:
                if query(f"\\StringFileInfo\\{table}\\{field}") and 0 < length.value <= 256:
                    labels.append(c.wstring_at(ptr, length.value).strip("\0"))
            product = " ".join(labels)
            if not roles:
                product = product.casefold()
        return product, version
    except (OSError, ValueError):
        return "", ""


def _profile(path, fingerprint):
    try:
        report = json.loads(_read(path.parent.parent / "pairing-report.json"))
        key = report["runner"]
        if (report["hostSha256"] == fingerprint and key in RUNNER_PROFILES and
                report["upstreamRevision"] == RUNNER_PROFILES[key][0]):
            return key, "build report"
    except (ValueError, KeyError, TypeError):
        pass
    try:
        revision = json.loads(_read(path.parent / "runner-runtime.json"))["revision"]
        matches = [k for k, (rev, _, _) in RUNNER_PROFILES.items() if rev == revision]
        if len(matches) == 1:
            return matches[0], "runtime manifest"
    except (ValueError, KeyError, TypeError):
        pass
    return "", ""


@dataclass(frozen=True)
class Evidence:
    family: str = ""
    version: str = ""
    source: str = ""
    problem: str = ""
    product: str = ""

    @property
    def title(self):
        if not self.family:
            return "Unknown runner"
        label = self.product or (FAMILIES[self.family].display if self.family in FAMILIES else "Portable runner")
        return " ".join(filter(None, (label, self.version)))

    @property
    def message(self):
        if self.problem:
            return f"{self.title} · {self.problem}"
        if not self.family:
            return "Unknown runner. A filename alone cannot identify the installation. Select the complete runner folder."
        stage = "Experimental. " if self.family == "pascalvodka" else ""
        return (f"{self.title} · {stage}This executable revision has no verified automatic integration. "
                "Keep this installation for setup or select an already verified profile. Offline editing is available.")


def identify(path, fingerprint):
    """Untrusted descriptive evidence only. Re-read on every scan, including launcher updates."""
    from .runner_adapters import moonshot
    if moonshot(path):
        from .moonshot import inspect
        try:
            version, _ = inspect(path)
            return Evidence("moonshot", version, "Native Setup", product="LARP More Better · Moonshot")
        except (ValueError, OSError) as exc:
            return Evidence("moonshot", problem=str(exc), product="LARP More Better · Moonshot")
    folder, name = path.parent, path.name.casefold()
    roots = [folder]
    if folder.name.casefold() == "bin":
        roots.append(folder.parent)
    key, source = _profile(path, fingerprint)
    version = ""
    product, binary_version = pe_metadata(path)
    from .runner_contract import contract, layout_issue
    # A launcher may supply an installed version independently of the
    # program's crate version. Never use a manifest URL or executable path.
    from .runner_manifest import installed
    try:
        version_hint = installed(path, path.name)
    except (OSError, ValueError):
        version_hint = ""  # A recognized program is checked again by the verifier.
    # Prefer strong file evidence over leftover launcher settings or an obsolete filename.
    # Known profiles retain the existing checks and update metadata.
    if not key:
        protocol, _ = contract(path, product=product)
        if protocol == "portable":
            label = product.title() if re.fullmatch(r"[\w .+()-]{1,64}", product) else ""
            return Evidence(protocol, version_hint or binary_version, "Portable runtime interface",
                            layout_issue(path, fingerprint), label)
        if protocol and name not in FAMILIES[protocol].binaries:
            return Evidence(protocol, version_hint or binary_version, "Runner interface")
    try:
        # Launcher configuration can outlive an update. Never follow a path supplied by it.
        configured = json.loads(_read(folder/"launcher-config.json"))["paths"]["larpExe"]
        launcher_match = isinstance(configured, str) and Path(configured) == path
    except (ValueError, KeyError, TypeError):
        launcher_match = False
    docs = "\n".join(_read(root / "README.md")[:3072].casefold() for root in roots)
    if name == "darner.exe":
        from .runner_adapters import probe
        if not probe(path, "darner"):
            return Evidence("darner", binary_version, "Native launcher interface")
    family = next((f for f in FAMILIES if key == f or key.startswith(f + "-")), "")
    if family:
        version = RUNNER_PROFILES[key][2]
    else:
        for code, rule in FAMILIES.items():
            if name not in rule.binaries:
                continue
            if (any(p in product for p in rule.products)
                    or any(_exists(root / marker) for root in roots for marker in rule.markers)
                    or any(re.search(r"(?m)^#\s+(?:\W*)?" + re.escape(p) + r"\b", docs) for p in rule.products)
                    or (code == "pascalvodka" and ("meshemu" in docs and "pascal" in docs or
                        (name in ("pascalvodka.exe", "vodka-avx1.exe") and launcher_match)))
                    or (code == "vodka" and launcher_match)
                    or (code == "lmb" and _exists(folder / "presets") and _exists(folder / "SDL3.dll"))
                    or (code in ("continued", "tequila") and _exists(folder / "shader-replace"))
                    or (code == "vodka" and name == "vodka.exe" and _exists(folder / "shader-replace"))):
                family, source = code, "product or installation layout"
                break
        if not family:
            if not key and protocol:
                return Evidence(protocol, version_hint or binary_version, "Runner interface")
            return Evidence()
        # A launcher can update a runner with a different internal crate version.
        for root in roots:
            change = re.search(r"(?im)^#{1,4}\s+\[?v?(" + VERSION + r")\b", _read(root / "CHANGELOG.md"))
            launcher = root / "vodka-launcher.exe"
            if family in ("vodka", "pascalvodka") and _exists(launcher):
                version = pe_metadata(launcher)[1]
                if version:
                    source = "launcher version"
                    break
            if change:
                version, source = change[1], "installation changelog"
                break
        if version_hint:
            version, source = version_hint, "installation manifest"
        if not version and binary_version:
            version, source = binary_version, "file version"
    if name not in FAMILIES[family].binaries:
        return Evidence(family, version, source, "Unexpected executable name. Choose the original installation.")
    if family in ("pascalvodka", "vodka", "lmb", "continued", "tequila") and not (
            _exists(folder / "shader-replace") and (folder/"shader-replace").is_dir()):
        return Evidence(family, version, source, "Incomplete installation. Select the complete folder including shader-replace.")
    return Evidence(family, version, source)


def compatibility_state(row):
    """Display classification only. Launch and setup always recheck the full existing policy."""
    hint = row.get("identity")
    if hint and not hint.family and not row.get("profile_id"):
        return "Unknown runner"
    if hint and hint.problem:
        return "Recognized but incompatible"
    if (row.get("profile_id") or "").startswith("pascalvodka-") or (hint and hint.family == "pascalvodka"):
        return "Experimental"
    if row.get("native_offer") or row.get("native_bound"):
        return "Mod connection available, gameplay unverified" if not row.get("native_repair") else "Mod connection needs review"
    if row.get("prepare_original") or row.get("original_vfs"):
        from .runner_adapters import GAMEPLAY
        return "Gameplay validated" if row.get("profile_id") in GAMEPLAY else "Compatible, gameplay unverified"
    if row.get("support_available") or row.get("player_eligible") or (
            row.get("abi") == 1 and row.get("pairing_status") == "verified"
            and row.get("dependency_status") not in ("missing", "unavailable")):
        return "Compatible, gameplay unverified"
    return "Recognized but incompatible" if row.get("recognized") or hint else "Unknown runner"
