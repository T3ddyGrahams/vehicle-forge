"""Per-process Git trust for validated Forge-created local checkouts."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

from vehicle_runtime.filesystem import PERSISTENT_ACLS, volume_info


def ownership_required(path):
    return not volume_info(path)[1] & PERSISTENT_ACLS


def ordinary(path):
    path = Path(path).absolute()
    for part in reversed((path, *path.parents)):
        info = part.lstat()
        if part.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked source repositories are unsupported. Choose an ordinary local checkout.")
    if path.resolve(strict=True) != path:
        raise ValueError("Choose a canonical local checkout path.")
    return path


def marker_path(path):
    key = hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()
    from vehicle_runtime.platform_support import local_app_data
    return local_app_data()/"VehicleForge"/"ManagedSources"/(key+".json")


def validate_clone(path, origin, env):
    """Check only normal clone metadata before asking Git to trust the directory."""
    path = ordinary(path)
    dotgit = ordinary(path/".git")
    config = ordinary(dotgit/"config")
    if not dotgit.is_dir() or not config.is_file():
        raise ValueError("Expected an ordinary Git clone created by Studio.")
    for name in ("config.worktree", "info/grafts", "objects/info/alternates", "refs/replace"):
        if (dotgit/name).exists():
            raise ValueError("Unexpected Git metadata in the managed source. Choose a new checkout folder.")
    hooks = dotgit/"hooks"
    if hooks.exists():
        ordinary(hooks)
        if any(not item.name.endswith(".sample") for item in hooks.iterdir()):
            raise ValueError("Unexpected local Git hooks. Choose a clean managed checkout.")
    git = shutil.which("git", path=env.get("PATH")) or "git"
    result = subprocess.check_output([git,"config","--file",str(config),"--no-includes","--null","--list"],
                                     env=env,stderr=subprocess.STDOUT)
    entries = [item.decode("utf-8").split("\n",1) for item in result.split(b"\0") if item]
    allowed = {"core.repositoryformatversion","core.filemode","core.bare","core.logallrefupdates",
               "core.symlinks","core.ignorecase","remote.origin.url","remote.origin.fetch"}
    for key,value in entries:
        if key not in allowed and not re.fullmatch(r"branch\.[^.]+\.(remote|merge)",key):
            raise ValueError("Unexpected Git configuration in managed source. Choose a new checkout folder.")
        if key=="core.bare" and value!="false":
            raise ValueError("Managed source must be a working checkout.")
    origins=[value for key,value in entries if key=="remote.origin.url"]
    expected=str(origin)
    if origins!=[expected] and not (len(origins)==1 and Path(expected).is_absolute()
                                    and Path(origins[0]).resolve()==Path(expected).resolve()):
        raise ValueError("Managed source origin changed. Choose a clean checkout of the supported source.")
    return path


def append_safe_directory(env, path):
    result=dict(env)
    count=int(result.get("GIT_CONFIG_COUNT","0"))
    value=Path(path).as_posix()
    if not any(result.get(f"GIT_CONFIG_KEY_{i}")=="safe.directory" and
               result.get(f"GIT_CONFIG_VALUE_{i}")==value for i in range(count)):
        result[f"GIT_CONFIG_KEY_{count}"]="safe.directory"
        result[f"GIT_CONFIG_VALUE_{count}"]=value
        result["GIT_CONFIG_COUNT"]=str(count+1)
    return result


def new_clone_environment(path, origin, env, *, record=False):
    if not ownership_required(path):
        return env
    path=validate_clone(path,origin,env)
    if record:
        marker=marker_path(path)
        marker.parent.mkdir(parents=True,exist_ok=True)
        ordinary(marker.parent)
        if not volume_info(marker.parent)[1]&PERSISTENT_ACLS:
            raise ValueError("Managed source approval needs an AppData drive with ownership metadata.")
        data={"schema":1,"path":str(path),"origin":str(origin)}
        if marker.exists():
            ordinary(marker)
            if marker.stat().st_size>8192:
                raise ValueError("Invalid managed source record.")
            if json.loads(marker.read_text(encoding="utf-8"))!=data:
                raise ValueError("Managed source approval changed. Choose a new checkout folder.")
        else:
            with marker.open("x",encoding="utf-8") as stream:
                json.dump(data,stream)
    return append_safe_directory(env,path)


def managed_environment(paths, env=None):
    result=dict(os.environ if env is None else env)
    for candidate in paths:
        if candidate is None or not ownership_required(candidate):
            continue
        path=ordinary(candidate)
        marker=marker_path(path)
        if not marker.is_file():
            continue  # Let Git reject an arbitrary unowned checkout.
        ordinary(marker)
        if marker.stat().st_size>8192 or not volume_info(marker.parent)[1]&PERSISTENT_ACLS:
            raise ValueError("Invalid managed source record.")
        data=json.loads(marker.read_text(encoding="utf-8"))
        if data.get("schema")!=1 or data.get("path")!=str(path):
            raise ValueError("Invalid managed source record. Choose a new checkout folder.")
        result=new_clone_environment(path,data["origin"],result)
    return result


def apply_process_environment(scoped):
    """Add scoped keys to a builder process without rewriting existing values.

    On Windows rewriting an inherited empty environment value can remove it
    from the native environment, corrupting an existing GIT_CONFIG_COUNT list.
    """
    for key,value in scoped.items():
        if os.environ.get(key)!=value:
            os.environ[key]=value


def explain_git_error(detail):
    error=detail.casefold()
    if "dubious ownership" in error or "safe.directory" in error:
        return ("Git cannot verify the ownership of this source checkout. Studio can prepare its own validated sources on exFAT. "
                "For an existing untrusted checkout, select an owned NTFS checkout or choose a new workspace folder and let Studio download the source.")
    if any(word in error for word in ("could not resolve host","couldn't connect","failed to connect","connection timed out","network is unreachable")):
        return "The source download could not connect. Check your internet connection and retry."
    if "not a git repository" in error or "invalid reference" in error or "unknown revision" in error:
        return "The source checkout or revision is invalid. Select a supported source checkout or retry in a new workspace."
    if "authentication failed" in error or "repository not found" in error:
        return "Git could not access the required source repository. Check repository availability and authorized access."
    return "Git source preparation failed. Check source availability and drive access, then retry."
