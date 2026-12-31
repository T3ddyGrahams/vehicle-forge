"""Profile-bound Windows entry point for launchers with configurable runner paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .core import ROOT, digest, load
from . import platform_support, runners
from .library import ordinary_path


def remember_installation(key, source):
    platform_support.require_windows_runner()
    from .runner_storage import identity
    host = runners.executable(key)
    if runners.managed_player.original_for(host):
        return
    target = identity(host)
    if not target or target != identity(source) or host == source:
        return
    record = runners.directory(key) / "runner.json"
    from .core import save
    save(record, dict(load(record), originalRunner=str(source)))


def stock_path(executable):
    managed = runners.managed_player.original_for(executable)
    if managed:
        return managed
    for key in runners.profiles():
        if key == runners.REFERENCE:
            continue
        try:
            data = load(runners.directory(key) / "runner.json")
            match = Path(data["executable"]) == executable
        except (OSError, KeyError, ValueError, TypeError):
            continue
        if match and data.get("originalRunner"):
            path = Path(data["originalRunner"])
            ordinary_path(path)
            from .runner_storage import identity
            if not identity(path) or identity(path) != identity(executable):
                raise ValueError("Selected runner installation changed. Review the profile in Studio.")
            return path


def portable_config(stock):
    """Check only the executable folder and a directly enclosing launcher root."""
    folder = stock.parent
    roots = (folder, folder.parent) if folder.name.casefold() == "bin" else (folder,)
    for root in roots:
        portable = root / "launcher-config.json"
        if portable.is_file() or (root / "vodka-portable.txt").is_file():
            ordinary_path(portable)
            return portable


def config_path(executable):
    stock = stock_path(executable)
    if stock:
        portable = portable_config(stock)
        if portable:
            return portable
    return Path(os.environ["APPDATA"]) / "app.skuza.vodka/launcher-config.json"


def entry(key):
    return runners.directory(key) / "Launcher" / "VehicleForgePlay.exe"


def original(path):
    if path.name.casefold() != "vehicleforgeplay.exe":
        return path
    record = path.with_suffix(".json")
    ordinary_path(record)
    data = load(record)
    if entry(data["key"]) != path or digest(path) != data["sha256"]:
        raise ValueError("Launcher integration changed. Restore the original runner path.")
    return Path(data["original"])


def candidate(key):
    """Offer only a verified launcher for this exact title, runner and profile."""
    if not platform_support.IS_WINDOWS or key == runners.REFERENCE or not os.environ.get("APPDATA"):
        return None
    try:
        from .runner_storage import launcher_storage
        if runners.managed_player.original_for(runners.executable(key)):
            # An original launcher must keep pointing at its original executable.
            return None
        cfg = load(runners.directory(key) / "multi-host.json")
        if cfg.get("archiveOverlay") != "startup-v1":
            return None
        game = Path(cfg["sharedGameSource"])
        match = launcher_storage(runners.executable(key), game)
        if match and "paths" in match[3] and Path(match[3]["paths"]["larpExe"]) == match[0]:
            return digest(config_path(runners.executable(key)))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def entry_source():
    return {"sourceRoot": str(ROOT), "python": str(sys.executable),
            "studioSite": getattr(sys, "_forge_site", "")}


def build_entry(key, destination):
    platform_support.require_windows_runner()
    # No shell, no arbitrary command line forwarding. The helper waits for the
    # actual runner so the launcher's Play state tracks the child lifetime.
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    script = ROOT / "studio/launcher_play.py"
    from .platform_support import child_options
    args = subprocess.list2cmdline(["-I", "-B", str(script), *child_options(), key])
    source = """
using System;
using System.Diagnostics;
using System.Windows.Forms;
class VehicleForgePlay {
    static int Main(string[] args) {
        try {
            string cmd = %s;
            // LMB probes CPU and NVIDIA capabilities before Play. Decline
            // unsupported commands without starting Python or blocking its UI.
            if (args.Length != 0) {
                if (args.Length < 3 || args[0] != "run" || args[2] != "--execute")
                    return 1;
                cmd += " \\"" + System.IO.Path.GetFullPath(args[1]) + "\\"";
                for (int i = 3; i < args.Length; i++)
                    cmd += " x" + Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(args[i]));
            }
            var info = new ProcessStartInfo(%s, cmd);
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WorkingDirectory = %s;
            using (var child = Process.Start(info)) {
                child.WaitForExit();
                return child.ExitCode;
            }
        } catch (Exception e) {
            MessageBox.Show(e.Message, "Vehicle Forge");
            return 1;
        }
    }
}
""" % tuple(json.dumps(str(value), ensure_ascii=True) for value in (args, sys.executable, ROOT))
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        cs = Path(temp) / "Play.cs"
        cs.write_text(source, encoding="utf-8-sig")
        exe = cs.with_suffix(".exe")
        if not compiler.is_file():
            raise ValueError("Windows .NET Framework compiler is unavailable")
        result = subprocess.run([str(compiler), "/nologo", "/target:winexe", "/reference:System.Windows.Forms.dll",
                        "/out:" + str(exe), str(cs)], cwd=temp, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError("Cannot build the standalone Play command")
        exe.rename(destination)


ENTRY_VERSION = 4


def _upgrade_entry(key, target):
    import shutil
    record = target.with_suffix(".json")
    data = load(record)
    if data.get("version", 1) >= ENTRY_VERSION and all(
            data.get(k) == v for k,v in entry_source().items()):
        return
    linked = target.parent / "LMB/bin/larp.exe"
    paths = [target, record]
    if os.path.lexists(linked):
        ordinary_path(linked)
        if digest(linked) != data["sha256"]:
            raise ValueError("LMB profile changed. Use Studio Play.")
        paths.insert(0, linked)
    work = Path(tempfile.mkdtemp(dir=target.parent))
    replaced = []
    try:
        pending = work / target.name
        build_entry(key, pending)
        pending.with_suffix(".json").write_text(json.dumps(dict(
            data, sha256=digest(pending), version=ENTRY_VERSION, **entry_source())), encoding="utf8")
        if linked in paths:
            shutil.copyfile(pending, work / linked.name)
        for path in paths:
            backup = work / (path.name + ".old")
            shutil.copyfile(path, backup)
            if (load(backup) != data if path == record else digest(backup) != data["sha256"]):
                raise ValueError("Play profile changed during update.")
        for path in paths:
            (work / path.name).replace(path)
            replaced.append(path)
    except BaseException:
        for path in reversed(replaced):
            (work / (path.name + ".old")).replace(path)
        raise
    else:
        shutil.rmtree(work)


def standalone(key, host=None):
    """Create one visible Play command for an approved, bound profile."""
    platform_support.require_windows_runner()
    runners.require(key)
    host = host or str(stock_path(runners.executable(key)) or runners.executable(key))
    target = entry(key)
    target.parent.mkdir(exist_ok=True)
    ordinary_path(target.parent)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=target.parent) as work:
            pending = Path(work) / target.name
            build_entry(key, pending)
            with pending.with_suffix(".json").open("x", encoding="utf8") as out:
                json.dump(dict(key=key, original=host, sha256=digest(pending), version=ENTRY_VERSION, **entry_source()), out)
            pending.with_suffix(".json").rename(target.with_suffix(".json"))
            pending.rename(target)
    ordinary_path(target)
    if original(target) != Path(host):
        raise ValueError("A different runner is linked. Keep using Studio for this profile.")
    _upgrade_entry(key, target)
    return target


def connect(key, reviewed):
    platform_support.require_windows_runner()
    from .reference_host import idle
    runners.require(key)
    idle({"process": "vodka-launcher.exe"})
    path = config_path(runners.executable(key))
    ordinary_path(path)
    if not reviewed or candidate(key) != reviewed:
        raise ValueError("Launcher settings changed. Close the launcher and review the installation again.")
    cfg = load(path)
    host = cfg["paths"]["larpExe"]
    target = standalone(key, host)
    shaders = Path(host).parent / "shader-replace"
    if not cfg["paths"].get("shaderReplace") and shaders.is_dir():
        ordinary_path(shaders)
        cfg["paths"]["shaderReplace"] = str(shaders)
    cfg["paths"]["larpExe"] = str(target)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        new = Path(work) / path.name
        new.write_text(json.dumps(cfg, indent=2), encoding="utf8")
        if digest(path) != reviewed:
            raise ValueError("Launcher settings changed during installation.")
        backup = target.parent / ("launcher-" + reviewed + ".json")
        if not backup.exists():
            with backup.open("xb") as out:
                out.write(path.read_bytes())
        ordinary_path(backup)
        if digest(backup) != reviewed or digest(path) != reviewed:
            raise ValueError("Unable to verify the launcher backup.")
        new.replace(path)


# The 0.8.1 portable package uses version.json and a fixed bin/larp.exe.
# Never adapt a manifest-pinned release or replace files in an installation.
LMB_FILES = {
    "larp-launcher.exe": "1ec50381afcfe71178a49cf4d50ea440fb8c2d2cc5729ed33f763c30f5afd866",
    "bin/version.json": "4d7ffc1f930fb20c7a5b43ef2c8c3f3d70f5e8553400d09c58d95a4f0bd6f254",
}


def verify_lmb_files(root):
    ordinary_path(root)
    for name in ("launcher-manifest.json", "launcher-manifest.json.sig"):
        if os.path.lexists(root / name):
            raise ValueError("This LMB release requires its signed engine. Use Studio Play.")
    for name, expected in LMB_FILES.items():
        ordinary_path(root / name)
        if digest(root / name) != expected:
            raise ValueError("Unrecognized LMB launcher release. Use Studio Play.")


def lmb_graphics(source, root):
    # Launcher preflight resolves these runtime libraries relative to itself.
    import shutil
    inventory = source / "bin/SHA256SUMS.txt"
    ordinary_path(inventory)
    if digest(inventory) != "c8e048ee9129c666ca38aa2e087ca0d7e5483eac26fe4ab2764734755ab3f83b":
        raise ValueError("Unrecognized LMB runtime inventory.")
    for line in inventory.read_text(encoding="utf-8").splitlines():
        checksum, name = line.split(maxsplit=1)
        if not name.startswith(("bin/streamline/", "bin/dlss/")):
            continue
        src, dst = source / name, root / name
        ordinary_path(src)
        if digest(src) != checksum:
            raise ValueError("LMB graphics runtime changed. Repair the original installation.")
        dst.parent.mkdir(exist_ok=True)
        ordinary_path(dst.parent)
        if not dst.exists():
            with src.open("rb") as inp, dst.open("xb") as out:
                shutil.copyfileobj(inp, out)
        ordinary_path(dst)
        if digest(dst) != checksum:
            raise ValueError("The LMB launcher runtime needs repair.")


def lmb_launcher(key, *, create=False):
    platform_support.require_windows_runner()
    import shutil
    from .runner_storage import identity
    host = runners.executable(key)
    if identity(host) != "lmb-0.8.1":
        return None
    stock = stock_path(host)
    if not stock:
        return None
    source = stock.parent.parent
    verify_lmb_files(source)
    helper = standalone(key) if create else entry(key)
    ordinary_path(helper)
    if original(helper) != stock:
        raise ValueError("Review the linked LMB installation in Studio.")
    root = helper.parent / "LMB"
    cfg = load(runners.directory(key) / "multi-host.json")
    title = Path(cfg["arguments"][1])
    if create and not root.exists():
        with tempfile.TemporaryDirectory(dir=helper.parent) as temp:
            stage = Path(temp) / "LMB"
            (stage / "bin").mkdir(parents=True)
            for name in LMB_FILES:
                shutil.copyfile(source / name, stage / name)
            shutil.copyfile(helper, stage / "bin/larp.exe")
            (stage / "game-dir.txt").write_text(str(title), encoding="utf-8")
            lmb_graphics(source, stage)
            verify_lmb_files(stage)
            if digest(stage / "bin/larp.exe") != digest(helper):
                raise ValueError("Play helper changed while preparing LMB.")
            stage.rename(root)
    verify_lmb_files(root)
    linked = root / "bin/larp.exe"
    ordinary_path(linked)
    if digest(linked) != digest(helper):
        raise ValueError("LMB profile changed. Use Studio Play.")
    return root / "larp-launcher.exe"


def lmb_parent(executable):
    platform_support.require_windows_runner()
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    pid = os.getppid()
    # A Windows venv starts the base interpreter through its own launcher.
    for depth in range(2):
        handle = wintypes.HANDLE(api.OpenProcess(0x1000, False, pid))
        if not handle:
            raise ctypes.WinError()
        try:
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            if not api.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                raise ctypes.WinError()
            if Path(path.value) == executable:
                return pid
            if depth or Path(path.value) != Path(sys.executable):
                break
            info = (ctypes.c_size_t * 6)()
            query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
            if query(handle, 0, ctypes.byref(info), ctypes.sizeof(info), None):
                break
            pid = info[5]
        finally:
            api.CloseHandle(handle)
    raise ValueError("Start Play from the prepared LMB launcher.")


def checked_options(options, root=None):
    """Only allow the two launchers' Play contract, never arbitrary host switches."""
    rest = list(options)
    seen = set()
    while rest:
        flag = rest.pop(0)
        if flag == "--":
            if rest in ([], ["-skipToIIS"]):
                return tuple(options)
            raise ValueError("Unsupported game launch arguments.")
        if flag in seen or not rest:
            raise ValueError("Invalid launcher options.")
        seen.add(flag)
        value = rest.pop(0)
        if flag == "--console" and value in ("series-s", "series-x"):
            continue
        if flag in ("--stream-budget", "--card-budget") and value.isascii() and value.isdecimal() and int(value) <= 0xffffffff:
            continue
        if root and flag in ("--config", "--progress-file"):
            path = root / ("lmb.toml" if flag == "--config" else "logs/prewarm-progress.json")
            if Path(value) == path:
                ordinary_path(path, missing=flag == "--progress-file")
                if path.exists() and path.stat().st_nlink != 1:
                    raise ValueError("Use an unlinked launcher settings or progress file.")
                continue
        raise ValueError("Unsupported launcher option: " + flag)
    return tuple(options)


def managed_binding(key):
    """Bind the shortcut to the installation and title, independent of Studio selection."""
    platform_support.require_windows_runner()
    import hashlib
    from .stock_player import SCOPE, LAYERED_SCOPE, eligible
    if key == runners.REFERENCE or key not in runners.profiles():
        raise ValueError("This runner profile is no longer available. Open Runner setup.")
    info = runners.inspect(key)
    base = runners.directory(key)
    cfg = load(base/"multi-host.json")
    target = info["profile_id"]
    scope = LAYERED_SCOPE if info.get("layered_vfs") else SCOPE
    if (not info.get("original_vfs") or info["abi"] or info["error"] or cfg.get("transport") != scope
            or not eligible(target, info["sha256"]) or runners.target_conflict(key, info)):
        raise ValueError("Prepare this original runner in Studio before creating a Play shortcut.")
    # Revisions, graphics settings, saves and arguments are deliberately read at play time.
    data = [key, target, info["sha256"], str(info["original_path"]), info["path"],
            cfg["sharedGameSource"], cfg["privateArchive"], cfg["root"]]
    if scope == LAYERED_SCOPE:
        # Do not let a shortcut for an old player silently switch runtimes.
        from .player import LAYERED_PIN
        data.extend((scope, LAYERED_PIN))
    return target, hashlib.sha256(json.dumps(data).encode()).hexdigest()


def managed_play(key, binding):
    from . import reference_host
    if managed_binding(key)[1] != binding:
        raise ValueError("This shortcut belongs to a different installation. Create it again in Runner setup.")
    return reference_host.launch_prepared(key, wait=True)


def save_play_shortcut(key, folder):
    """Write a new Windows Shell link. Never alter a launcher setting or existing shortcut."""
    from .platform_support import child_options
    from .managed_player import installation
    target, binding = managed_binding(key)
    folder = Path(folder)
    ordinary_path(folder)
    base = runners.directory(key)
    cfg = load(base/"multi-host.json")
    original_host = stock_path(runners.executable(key))
    if not original_host or not folder.is_dir() or not folder.is_absolute():
        raise ValueError("Select an existing folder for the shortcut.")
    protected = [installation(original_host), Path(cfg["sharedGameSource"]),
                 Path(cfg["privateArchive"]).parent, runners.executable(key).parent]
    if any(folder.resolve().is_relative_to(p.resolve()) for p in protected):
        raise ValueError("Choose a shortcut folder outside the game and runner installations.")
    from .runner_selection import description
    label = description(target).partition(" ·")[0]
    dest = folder / f"Play {label} - Vehicle Forge ({key[:6]}).lnk"
    ordinary_path(dest, missing=True)
    if dest.exists():
        raise ValueError("This shortcut already exists. Move it or choose another folder.")
    python = Path(sys.executable).with_name("pythonw.exe")
    script = ROOT / "studio/launcher_play.py"
    if not python.is_file() or not script.is_file():
        raise ValueError("Reopen Vehicle Forge from the extracted folder to repair this shortcut.")
    args = subprocess.list2cmdline(["-I", "-B", "-X", "utf8", str(script), *child_options(), "--managed", key, binding])
    # Pass paths as data, including Unicode, spaces, quotes and parentheses.
    command = """
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($env:VF_LINK)
$link.TargetPath = $env:VF_PROGRAM
$link.Arguments = $env:VF_OPTIONS
$link.WorkingDirectory = $env:VF_ROOT
$link.IconLocation = $env:VF_ICON
$link.Description = $env:VF_LABEL
$link.Save()
$read = $shell.CreateShortcut($env:VF_LINK)
if ($read.TargetPath -ne $env:VF_PROGRAM -or $read.Arguments -cne $env:VF_OPTIONS -or
    $read.WorkingDirectory -ne $env:VF_ROOT) { throw 'Shortcut verification failed' }
"""
    system = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)/"Play.lnk"
        env = dict(os.environ, VF_PROGRAM=str(python), VF_LINK=str(stage), VF_ROOT=str(ROOT),
                   VF_LABEL=f"Play {label} with installed Vehicle Forge add-ons",
                   VF_ICON=str(ROOT/"assets/branding/app.ico"), VF_OPTIONS=args)
        result = subprocess.run([str(system), "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, creationflags=platform_support.no_window_flags(),
                                capture_output=True, timeout=30)
        if result.returncode or not stage.is_file():
            raise ValueError("Windows could not create the shortcut. Use Launch Game in Studio.")
        ordinary_path(stage)
        if managed_binding(key) != (target, binding):
            raise ValueError("Runner changed during setup. Select it again.")
        stage.rename(dest)  # Windows rename refuses an existing destination.
    from .maintenance import record_link
    record_link(runners.HOME, dest)
    return dest


def play(key, title=None, *options):
    platform_support.require_windows_runner()
    from . import reference_host
    if key == runners.REFERENCE or key not in runners.profiles():
        raise ValueError("Select an available runner profile in Studio.")
    base = runners.require(key)
    conflict = runners.target_conflict(key, runners.inspect(key))
    if conflict:
        raise ValueError(conflict)
    cfg = load(base / "multi-host.json")
    if title is not None:
        if not Path(title).samefile(cfg["arguments"][1]):
            raise ValueError("The launcher selected a different game. Review Original game files in Studio.")
        from .runner_storage import identity
        if identity(runners.executable(key)) == "lmb-0.8.1":
            launcher = lmb_launcher(key)
            if not launcher:
                raise ValueError("Open the LMB launcher from the prepared Forge profile.")
            if any(os.getenv(k) == "1" for k in ("VISE_DISABLE_BOOTSTRAP", "VISE_XINPUT_NO_BOOTSTRAP", "LARP_NO_MODS")):
                raise ValueError("Turn off Clean Launch to play with add-ons.")
            pid = lmb_parent(launcher.parent / "bin/larp.exe")
            token = reference_host.play_helper.set(pid)
            try:
                return reference_host.launch_prepared(key, wait=True, options=checked_options(options, launcher.parent))
            finally:
                reference_host.play_helper.reset(token)
        if Path(load(config_path(runners.executable(key)))["paths"]["larpExe"]) != entry(key):
            raise ValueError("Launcher profile changed. Review the selected runner in Studio.")
        from .runner_storage import launcher_storage
        if not launcher_storage(runners.executable(key), Path(cfg["sharedGameSource"])):
            raise ValueError("Restore the matching launcher data and cache paths before playing.")
    if title is not None:
        return reference_host.launch_prepared(key, wait=True, options=checked_options(options))
    return reference_host.launch_prepared(key, wait=True)
