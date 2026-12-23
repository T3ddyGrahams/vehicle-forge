"""Hold Windows read-sharing handles for every shared title file until runner exit."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import ctypes
from ctypes import wintypes
import os
import subprocess
from .platform_support import no_window_flags, require_windows_runner


@contextmanager
def shared_file_handles(paths):
    """The child inherits the handles, so they survive Studio/worker termination."""
    require_windows_runner()
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,
                     wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    close=kernel.CloseHandle
    close.argtypes=[wintypes.HANDLE]
    close.restype=wintypes.BOOL
    invalid=ctypes.c_void_p(-1).value
    with ExitStack() as stack:
        handles=[]
        for path in paths:
            handle=create(str(path),0x80000000,1,None,3,0,None)
            if handle==invalid or not handle:
                raise OSError(ctypes.get_last_error(),"Cannot protect shared GameData file. Close the game or tools using it.",str(path))
            stack.callback(close,handle)
            os.set_handle_inheritable(handle,True)
            handles.append(handle)
        startup=subprocess.STARTUPINFO()
        startup.lpAttributeList={"handle_list":handles}
        yield startup



def guard_job():
    """Keep the original file locks across a host-initiated relaunch."""
    require_windows_runner()
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.CreateJobObjectW.restype=wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
    kernel.QueryInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD,ctypes.c_void_p]
    job=kernel.CreateJobObjectW(None,None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits=ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p)==8 else 112)
    ctypes.c_uint32.from_buffer(limits,16).value=0x2000
    if not kernel.SetInformationJobObject(job,9,limits,ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job,wintypes.HANDLE(-1)):
        raise ctypes.WinError(ctypes.get_last_error())
    def active():
        accounting=ctypes.create_string_buffer(48)
        if not kernel.QueryInformationJobObject(job,1,accounting,ctypes.sizeof(accounting),None):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.c_uint32.from_buffer(accounting,40).value
    # The non-inherited handle stays open until this guard exits.
    return active


def supervise(source,view,command,status,overlay=False):
    require_windows_runner()
    import sys
    import time
    from .game_environment import validate_view,validate_overlay
    validate=validate_overlay if overlay else validate_view
    from project import save
    published=False
    try:
        active=guard_job()
        paths=validate(source,view)
        with shared_file_handles(paths) as startup:
            validate(source,view)
            child=subprocess.Popen(command,startupinfo=startup,close_fds=True,
                                   creationflags=no_window_flags(),stdout=sys.stdout,stderr=subprocess.STDOUT)
            save(status,{"pid":child.pid})
            published=True
            while active()>1:
                time.sleep(0.25)
    except Exception as exc:
        if not published:
            save(status,{"error":str(exc)})
        raise


def launch_shared(config,source,command,**kwargs):
    require_windows_runner()
    import json
    import sys
    import tempfile
    import time
    from types import SimpleNamespace
    from .game_environment import validate_view,validate_overlay
    overlay=config.get("archiveOverlay")=="startup-v1"
    view=Path(config["privateArchive"]).parent if overlay else Path(config["arguments"][1]).parent
    (validate_overlay if overlay else validate_view)(source,view)
    # The guard is independent of the short-lived Studio build worker.
    folder=Path(kwargs["cwd"])/"logs"
    # Reserve a private directory, not an empty status file. On Windows,
    # polling an existing file can deny the child's atomic replacement.
    with tempfile.TemporaryDirectory(prefix="game-guard-",dir=folder) as handshake:
        status=Path(handshake)/"status.json"
        root=Path(__file__).resolve().parents[1]
        args=[str(source),str(view),command,str(status),overlay]
        bootstrap=("import sys,json;from pathlib import Path;"
                   "sys.path[:0]=[sys.argv[1],sys.argv[1]+'/studio',sys.argv[1]+'/compiler'];"
                   "from vehicle_runtime.shared_game import supervise;"
                   "s,v,c,p,o=json.loads(sys.argv[2]);supervise(Path(s),Path(v),c,Path(p),o)")
        guard=subprocess.Popen([sys.executable,"-c",bootstrap,str(root),json.dumps(args)],
                               **kwargs)
        try:
            for _ in range(200):
                try:
                    result=json.loads(status.read_text(encoding="utf-8"))
                except (OSError,ValueError):
                    if guard.poll() is not None:
                        raise ValueError("Shared GameData guard exited before launch. See runner log.")
                    time.sleep(0.1)
                    continue
                if "error" in result:
                    raise ValueError(result["error"])
                return SimpleNamespace(pid=result["pid"],supervisor=guard)
            raise ValueError("Shared GameData guard did not finish setup. Close other game tools and retry.")
        except BaseException:
            guard.terminate()
            raise
