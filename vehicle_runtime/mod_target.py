"""Resolve and authorize one exact native loader without modifying its runner."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from . import player, runner_adapters, runner_contract, stock_player
from .compatibility import BUILD
from .core import HOME, load
from .mod_bundle import OWNER, components
from .package_storage import ordinary_path


def _extra_location(value, option):
    """Validate an optional loader search root before looking for another provider."""
    root = Path(value)
    message = f"{option} must point to a local folder. Check it or use the managed profile."
    if (not root.is_absolute() or root == root.parent or ".." in root.parts or
            value.startswith(("//", "\\\\")) or value != value.strip()):
        raise ValueError(message)
    if os.name == "nt":
        import ctypes
        # Reject UNC, devices and mapped shares before any directory lookup.
        if (len(root.drive) != 2 or not root.drive[0].isalpha() or
                ctypes.windll.kernel32.GetDriveTypeW(root.anchor) not in (2, 3, 6)):
            raise ValueError(message)
    # Check ancestors top down. A junction to an external location must
    # never be followed while looking for an extra provider.
    try:
        ordinary_path(root)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        raise ValueError(message) from exc
    return root


def _loader(executable, target):
    """Recognize the search protocol, never the origin, trust or gameplay state."""
    spec = runner_adapters.adapter(target)
    if not spec or spec.components:
        # A generated child may load the mod under a different executable hash.
        return None
    if runner_adapters.portable(target):
        return runner_contract.portable_loader(executable)
    if spec is runner_adapters.ADAPTERS["lmb"] or runner_adapters.direct_title(target):
        return "", ()
    if b"LARP_MODS_DIR" in spec.markers:
        return "LARP", ()
    return None


def loader_supported(executable, target):
    """Structural preflight only. Always use pairing for a real installation."""
    return _loader(Path(executable), target) is not None


def _home_locations(homes):
    # Current and legacy home options override the default per-user directories.
    for name in homes:
        option = name + "_HOME"
        if value := os.environ.get(option):
            return [_extra_location(value, option) / "mods"]
    if homes and (local := os.environ.get("LOCALAPPDATA")):
        root = _extra_location(local, "LOCALAPPDATA")
        return [root / name.replace("_", "") / "mods" for name in homes]
    return []


def locations(executable: Path, target: str) -> tuple[Path, ...]:
    """First choice and other actual search roots. Never install to the global root."""
    loader = _loader(executable, target)
    if loader is None:
        return ()
    namespace, homes = loader
    parent = executable.parent
    roots = [parent / "mods"]
    if not namespace:
        if runner_adapters.direct_title(target):
            roots.append(parent / "bin/mods")
        roots.append(parent.parent / "mods")
        if parent.name.casefold() == "bin":
            roots.reverse()
        if local := os.environ.get("LOCALAPPDATA"):
            roots.append(_extra_location(local, "LOCALAPPDATA") / "larp/mods")
    else:
        option = namespace + "_MODS_DIR"
        if extra := os.environ.get(option):
            roots.append(_extra_location(extra, option))
        if runner_adapters.portable(target):
            # A fork can search the launcher folder first, even for flat installs.
            # Never write there or to a custom or per-user folder.
            roots.append(parent.parent / "mods")
            roots.extend(_home_locations(homes))
    return tuple(dict.fromkeys(roots))


def _other_providers(root, *, selected=False):
    try:
        ordinary_path(root)
    except FileNotFoundError:
        return
    if not root.is_dir():
        raise ValueError(f"{root} is not a mods folder.")
    for item in root.iterdir():
        name = item.name.casefold()
        if selected and name in (player.MOD_ENTRY.casefold(), OWNER.casefold()):
            continue
        if name in {player.MOD_ENTRY.casefold(), OWNER.casefold(), "vehicleforge.asi",
                    "vise_core.dll", "vise-vfs.asi", "vise-menu.asi", "vise.asi"}:
            raise ValueError(f"Another Vehicle Forge or VISE integration exists in {root}. "
                             "Use that installation or the separate managed profile.")


def resolve(executable, target):
    """Check original release inputs independently of the mod and its receipt."""
    executable = Path(executable)
    ordinary_path(executable)
    if not executable.is_absolute() or executable.resolve(strict=True) != executable:
        raise ValueError("Select the original local runner executable.")
    roots = locations(executable, target)
    if not roots:
        raise ValueError("This runner needs the separate managed player.")
    stock_player._inputs(executable, target, source=True)
    # Inspect before offering the mods route. A missing, supported SDK is
    # repairable. Merely choosing an executable must never install anything.
    from . import graphics_runtime
    graphics_runtime.inspect(executable, expected=stock_player._graphics(target)["agilityFiles"])
    root = roots[0]
    ordinary_path(root, missing=True)
    for folder in roots:
        _other_providers(folder, selected=folder == root)
    for name in ("vise_core.dll", "xinput1_4.dll", "plugins/vise-vfs.asi", "plugins/vise-menu.asi"):
        if (executable.parent / name).exists():
            raise ValueError("Another native provider is present. Use the separate managed player.")
    return root


def pairing(executable, target):
    root = resolve(executable, target)
    pins = stock_player.PINS.get(target) or runner_adapters.pins(target)
    return dict(schema=1, titleBuild=BUILD, scope="runner-native-mod", startupAbi=0,
                path=str(executable), mods=str(root), runner=target, hostSha256=pins[0],
                runtime=pins[1], components=components(), archiveSha256=player.LAYERED_PIN)


def _approval(pair):
    key = hashlib.sha256(json.dumps(pair, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return HOME / "LocalRunnerApprovals/native" / (key + ".json")


def approved(pair):
    path = _approval(pair)
    player.regular(path)
    return path.is_file() and path.stat().st_size <= 32768 and load(path) == pair


def authorize(executable, target, *, reviewed=None):
    """No implicit reuse between the managed proxy and a native entry point."""
    pair = pairing(executable, target)
    if approved(pair):
        return pair
    if reviewed != pair:
        raise PermissionError("Confirm the exact original runner, native mod location and component set.")
    path = _approval(pair)
    player.regular(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ordinary_path(path.parent)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            pending = Path(tmp) / "decision.json"
            pending.write_text(json.dumps(pair), encoding="utf-8")
            pending.rename(path)
    if not approved(pair):
        raise ValueError("Check the saved mod pairing before installing.")
    return pair
