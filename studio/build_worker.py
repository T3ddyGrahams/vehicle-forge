"""Non-interactive Studio jobs. All compiler output goes to a single live log."""
import ctypes
import io
import re
import sys
import traceback

import build_events
import project
from reference_data import stock_ids
from game_resources import has_index
from vehicle_runtime import library, platform_support, reference_host, runners, studio_history


def contain_children():
    if not platform_support.IS_WINDOWS:
        # The Studio parent owns cancellation of the POSIX worker's process group.
        return
    # A non-inheritable kernel handle owned by this process until process exit.
    # Killing the worker also closes the last job handle and ends descendants.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION.BasicLimitInformation.LimitFlags
    info = ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000
    if not kernel.SetInformationJobObject(job, 9, info, ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(-1)):
        raise ctypes.WinError(ctypes.get_last_error())


def prepare_installed(key):
    if not (runners.directory(key)/"multi-host.json").is_file():
        print("Local library only. Connect a runner before playing.")
        return
    build_events.stage("Preparing and checking game startup")
    from startup_component import StartupCapacityError
    try:
        reference_host.prepare_startup(key, verify=True)
    except StartupCapacityError as exc:
        raise ValueError("Library saved. Startup capacity exceeded. "+str(exc)) from exc
    except Exception as exc:
        raise ValueError("Library saved. Game startup needs attention. Close the game and retry startup. "+str(exc)) from exc
    from vehicle_runtime.stock_player import LEGACY_LAYERED_SCOPE, LAYERED_NOTICE
    cfg = project.load(runners.directory(key)/"multi-host.json")
    if cfg.get("transport") == LEGACY_LAYERED_SCOPE:
        print("Installed vehicles verified.", LAYERED_NOTICE)
    else:
        print("Installed vehicles verified. Ready to launch.")


def review_install(work, key, source, model, owner=None):
    from vehicle_runtime.package_preflight import review
    report = review(source,key,model)
    current = report["revisions"].get(model)
    if current and not report["errors"]:
        report["differentProject"] = not studio_history.owns(runners.directory(key),model,owner,current)
    from vehicle_runtime import launcher_link
    link = launcher_link.candidate(key)
    if link:
        report["launcherLink"] = True
    project.save(work/"preflight.json",report)
    for field in ("notes","warnings","errors"):
        for message in report[field]:
            print(field+": "+message,flush=True)
    decision = sys.stdin.readline().strip()
    if report["errors"]:
        raise ValueError("Library unchanged. "+report["errors"][0])
    if decision not in ("install", "install-link"):
        print("Installation declined. Library unchanged.")
        return
    base = runners.directory(key)
    if key != runners.REFERENCE:
        info = runners.inspect(key)
        conflict = runners.target_conflict(key, info)
        if conflict:
            raise ValueError(conflict)
        if not runners.supports_startup(info) or info["missing"] or info["game"]=="unknown":
            raise ValueError(info["error"])
    if (base/"multi-host.json").exists():
        reference_host.idle(project.load(base/"multi-host.json"))
    (work/"commit").touch(exist_ok=False)
    build_events.stage("Installation")
    if current and current != report["revisions"][".incoming"] and ".recovery" not in report["revisions"]:
        print("Kept previous package:",studio_history.backup(base,model,current))
    library.publish(model,source,base,reviewed=report["revisions"])
    try:
        studio_history.record(base,model,owner,report["revisions"][".incoming"])
    except (ValueError,OSError) as exc:
        print("Warning: project link unavailable. Review the next update.",exc)
    if decision == "install-link" and link:
        try:
            launcher_link.connect(key, link)
            print("VODKA Play is linked. The original executable is unchanged.")
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            print("Installed. Launcher link unavailable:", exc, "Use Launch Game in Studio.")
    elif key != runners.REFERENCE and info.get("native_mod"):
        from vehicle_runtime.runner_adapters import direct_title
        if direct_title(info.get("profile_id")):
            print("Experimental private player. Use Launch Game in Studio.")
        else:
            print("Use Play in the original launcher with mods enabled. Studio can stay closed.")
    elif key != runners.REFERENCE and info.get("original_vfs"):
        print("Use Launch Game or choose Save Play shortcut in Runner setup to play with Studio closed.")
    elif key != runners.REFERENCE and not link and (base/"multi-host.json").is_file():
        try:
            print("Standalone Play:", launcher_link.standalone(key))
            try:
                launcher = launcher_link.lmb_launcher(key, create=True)
                if launcher:
                    print("LMB launcher (Forge profile):", launcher)
            except (OSError, ValueError, KeyError) as exc:
                print("LMB launcher unavailable:", exc, "Use Standalone Play.")
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            print("Standalone Play unavailable:", exc, "Use Launch Game in Studio.")
    prepare_installed(key)


def report_failure(exc):
    """Keep local diagnostics, but send an actionable status over the worker pipe."""
    detail = str(exc) or type(exc).__name__
    if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (32, 33):
        hint = "File access blocked. Close apps using the file or check permissions, then retry."
    elif isinstance(exc, FileNotFoundError):
        hint = "A required file is missing. Restore the file or reconnect its drive, then retry."
    else:
        hint = detail
    if hint != detail:
        print("File details:", detail)
    print("Error:", hint)


def run(work):
    stream = io.TextIOWrapper(open(work/"build.log", "ab", buffering=0),
                              encoding="utf8", write_through=True)
    sys.stdout = sys.stderr = stream
    job = {}
    try:
        job = project.load(work/"job.json")
        action, data = job["action"], job["data"]
        if action in platform_support.RUNNER_JOBS:
            platform_support.require_windows_runner()
        key = job.get("runner", runners.REFERENCE)
        base = runners.directory(key)
        if action in ("install", "copy", "restore", "stage", "launch") and runners.saved_target(key):
            conflict = runners.target_conflict(key, runners.inspect(key, display=True))
            if conflict:
                raise ValueError(conflict)
        if action in ("install", "copy", "restore", "remove"):
            if action == "install":
                from runner_status import format_status, unavailable_status
                try:
                    print(format_status(runners.inspect(key, display=True)), flush=True)
                except (OSError,ValueError,KeyError) as exc:
                    print(unavailable_status(str(exc)), flush=True)
            if action=="remove" and key != runners.REFERENCE:
                info=runners.inspect(key)
                if not runners.supports_startup(info) or info["missing"] or info["game"]=="unknown":
                    raise ValueError(info["error"])
            if (base/"multi-host.json").exists():
                reference_host.idle(project.load(base/"multi-host.json"))
        # The launched game must outlive the staging process.
        if action != "launch":
            contain_children()
        build_events.on_stage = lambda name: print("@@stage " + name)
        stage = build_events.stage
        if action == "requirements":
            project.native_build_inputs(data.get("template","phoenix"),
                                        retained=data.get("config",{}).get("retain_donor_windows",False))
            project.validate_with_output(data)
            print("Compiler inputs and project checked. Installation requires a compatible runner.")
        elif action == "validate":
            stage("Project validation")
            project.validate_with_output(data, source_only=True)
            if not has_index(project.HOME):
                print("Warning: offline source check only. Stock collisions require Local setup before compilation.")
            print("Source and project checked. Compile to verify serialized dependencies. Gameplay remains unverified.")
        elif action in ("compile", "install"):
            if action == "install":
                if runners.inspect(key, display=True).get("layered_vfs"):
                    project.environment(project.HOME, layered=True)
                else:
                    project.environment(project.HOME)
            name = job.get("scratch") or ""
            scratch = work/name if re.fullmatch("scratch-[a-z0-9_]+", name) else None
            if scratch:
                library.ordinary_path(scratch)
            path = project.compile_project(data, scratch=scratch)
            stage("Package validation")
            print("Package:", path)
            if action == "install":
                review_install(work,key,path,data["model"],job.get("owner"))
            else:
                library.check_build(path)
        elif action == "restore":
            stage("Verifying saved package")
            source = studio_history.saved_path(base,data)
            review_install(work,key,source,data["model"])
        elif action == "copy":
            source=runners.directory(data["from"])
            model=data["model"]
            if source==base or not re.fullmatch("[a-z][a-z0-9_]{1,47}",model):
                raise ValueError("Choose another profile and a valid model")
            stage("Package validation")
            review_install(work,key,library.installed(source)/model,model)
        elif action == "remove":
            stage("Uninstalling " + data)
            library.publish(data,base=base)
            prepare_installed(key)
        elif action in ("stage", "launch"):
            stage("Preparing startup resources")
            if action == "launch":
                stage("Launching host")
                print("Host PID:", reference_host.launch_prepared(key))
            else:
                reference_host.prepare_startup(key,verify=True)
        else:
            raise ValueError("Unknown job: " + action)
        return 0
    except Exception as exc:
        with (work/"developer.log").open("w",encoding="utf8") as diagnostic:
            traceback.print_exc(file=diagnostic)
        report_failure(exc)
        if job.get("action")=="launch":
            print("Check Runner profiles, Original game files & resources and the startup status. Close any running game before retrying.")
        print("Developer diagnostics:",work/"developer.log")
        return 1
