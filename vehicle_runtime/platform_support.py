# SPDX-License-Identifier: GPL-3.0-only
"""Small platform helpers shared by Studio and the offline compiler."""
import os
from pathlib import Path
import subprocess
import sys

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
RUNNER_JOBS = frozenset(("install", "copy", "remove", "stage", "launch"))


def require_windows_runner():
    if not IS_WINDOWS:
        raise ValueError("Native runner operations require Windows.")


def local_app_data():
    """Per-user application data root (LOCALAPPDATA on Windows, XDG data on Linux)."""
    if IS_WINDOWS:
        return Path(os.environ["LOCALAPPDATA"])
    value = os.environ.get("LOCALAPPDATA")
    if value:
        return Path(value)
    value = os.environ.get("XDG_DATA_HOME")
    if value and Path(value).is_absolute():
        return Path(value)
    return Path.home() / ".local" / "share"


def roaming_app_data():
    """Per-user configuration root (APPDATA on Windows, XDG config on Linux)."""
    if IS_WINDOWS:
        return Path(os.environ["APPDATA"])
    value = os.environ.get("APPDATA")
    if value:
        return Path(value)
    value = os.environ.get("XDG_CONFIG_HOME")
    if value and Path(value).is_absolute():
        return Path(value)
    return Path.home() / ".config"


def no_window_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def binary_name(name):
    return name + (".exe" if IS_WINDOWS else "")


def find_tool(tools, name):
    return tool_path(Path(tools) / name)


def open_path(target):
    """Open a file, folder or URL with the desktop's default handler."""
    value = str(target)
    if IS_WINDOWS:
        os.startfile(value)
        return
    command = ["open", value] if IS_MACOS else ["xdg-open", value]
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as exc:
        raise ValueError(f"Cannot open {value}: {exc}") from exc


def tool_path(path):
    """Use the host filename even before the tool exists or when both builds coexist."""
    path = Path(path)
    name = path.stem if path.suffix.lower() == ".exe" else path.name
    return path.with_name(binary_name(name))
