"""Resolve managed storage without redirecting AppData, Qt, or runner profiles."""
import json
from pathlib import Path
import re

SETTINGS = "workspace-v1.json"


def state(home):
    try:
        data = json.loads((home/SETTINGS).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": 1, "active": "", "locations": {}}
    if (not isinstance(data, dict) or data.get("schema") != 1
            or not isinstance(data.get("locations"), dict)
            or not isinstance(data.get("active"), str)
            or data["active"] and data["active"] not in data["locations"]):
        raise ValueError("Invalid workspace settings. Restore " + str(home/SETTINGS))
    if "returned" in data and (not isinstance(data["returned"], str) or
                               not re.fullmatch("[0-9a-f]{32}", data["returned"])):
        raise ValueError("Invalid returned package store")
    returned = data.get("returnedStores", [])
    if not isinstance(returned,list) or not all(isinstance(p,str) and
            re.fullmatch("reference|[0-9a-f]{24}",p) for p in returned):
        raise ValueError("Invalid returned installation settings")
    stores = data.get("stores", {})
    legacy = data.get("legacy", {})
    if not isinstance(stores, dict) or not isinstance(legacy, dict):
        raise ValueError("Invalid workspace package mapping")
    for key, value in data["locations"].items():
        names = stores.get(key, [])
        if not isinstance(names, list) or not all(isinstance(name, str) and
                re.fullmatch("reference|[0-9a-f]{24}", name) for name in names):
            raise ValueError("Invalid workspace package mapping")
        if not isinstance(legacy.get(key, []), list) or any(p not in names for p in legacy.get(key, [])):
            raise ValueError("Invalid legacy package mapping")
        if (not re.fullmatch("[0-9a-f]{32}", key) or not isinstance(value, str)
                or not Path(value).is_absolute() or value.startswith("\\\\")
                or ".." in Path(value).parts or Path(value) == home):
            raise ValueError("Invalid workspace path")
    return data


def location(home):
    data = state(home)
    return Path(data["locations"].get(data["active"], home))


def verify(path, key):
    from vehicle_runtime.package_storage import check_folder
    try:
        check_folder(path)
        check_folder(path/"Builds"/(".vf-installed-"+key))
        check_folder(path/"Projects")
    except (OSError, ValueError) as exc:
        raise ValueError(f"Workspace unavailable at {path}. Reconnect its drive or change Settings > Workspace.") from exc
    return path


def cache_root(home):
    """Resolve the selected drive even in the stdlib-only setup process."""
    data = state(home)
    key = data["active"]
    if not key:
        return home
    root = Path(data["locations"][key])
    for folder in (root, root / "Projects", root / "Builds" / (".vf-installed-" + key)):
        if not folder.is_dir() or folder.resolve() != folder:
            raise ValueError(f"Workspace unavailable at {root}. Reconnect its drive or change Settings > Workspace.")
    return root


def inactive_project(home, file):
    """External projects stay editable. Never silently write back to a former managed library."""
    if not file:
        return False
    data = state(home)
    selected = root(home)
    for folder in (home, *map(Path, data["locations"].values())):
        if folder != selected and any(Path(file).is_relative_to(folder/name) for name in ("Projects", "Recovery")):
            return True
    return False


def root(home):
    data = state(home)
    key = data["active"]
    return verify(Path(data["locations"][key]), key) if key else home
