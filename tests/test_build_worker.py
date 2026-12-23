"""Windows integration checks for real child processes, without game assets."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(os.name == "nt", "Windows process semantics")
class WorkerTests(unittest.TestCase):
    def test_hidden_tool_streams_and_tree_cancellation(self):
        import ctypes
        # Run containment in a disposable worker, never in the test runner.
        child = """import ctypes, sys, os, time
print('window', ctypes.windll.kernel32.GetConsoleWindow())
print('stderr marker', file=sys.stderr)
print('pid', os.getpid())
time.sleep(30)
"""
        worker = f"""import project, build_events, sys
sys.path.insert(0,str(project.ROOT))
from build_worker import contain_children
contain_children()
build_events.on_stage = print
build_events.run_tool([sys.executable, '-c', {child!r}], check=True)
"""
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/"worker.log"
            with log.open("wb") as stream:
                proc = subprocess.Popen([sys.executable, "-c", worker],
                    cwd=Path(__file__).resolve().parent, stdout=stream, stderr=subprocess.STDOUT,
                    env=dict(os.environ, PYTHONUNBUFFERED="1"),
                    creationflags=subprocess.CREATE_NO_WINDOW)
                handle = None
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.OpenProcess.restype = ctypes.c_void_p
                try:
                    deadline = time.monotonic() + 10
                    while proc.poll() is None and time.monotonic() < deadline:
                        if b"pid " in log.read_bytes().rstrip() and log.read_bytes().endswith(b"\n"):
                            break
                        time.sleep(.02)
                    text = log.read_text()
                    self.assertIn("window 0", text)
                    self.assertIn("stderr marker", text)
                    pid = int(text.split("pid ")[1])
                    handle = ctypes.c_void_p(kernel.OpenProcess(0x100000, False, pid))
                    self.assertTrue(handle)
                    self.assertEqual(258, kernel.WaitForSingleObject(handle, 0))
                finally:
                    proc.terminate()
                    proc.wait(5)
                    if handle:
                        result = kernel.WaitForSingleObject(handle, 5000)
                        kernel.CloseHandle(handle)
                        self.assertEqual(0, result)


class OfflineWorkerTests(unittest.TestCase):
    def test_no_runner_jobs_or_setup_prompt_on_linux(self):
        from unittest.mock import Mock, patch
        import build_console
        from vehicle_runtime import platform_support
        with patch.object(platform_support, "IS_WINDOWS", False), \
             patch.object(build_console.QMessageBox, "information") as info:
            window = Mock(proc=None)
            for action in ("launch", "stage", "install", "copy", "remove"):
                with self.subTest(action=action):
                    build_console.BuildConsole.start_job(window, action)
                    info.assert_called_once()
                    info.reset_mock()
            window.console.show.assert_not_called()
            window.sync.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux process and session semantics")
    def test_cancel_signals_the_workers_own_group(self):
        import build_console
        from unittest.mock import Mock
        child = """import signal, time, sys
from pathlib import Path
def cancelled(*args):
    Path("stopped").touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, cancelled)
Path("ready").touch()
time.sleep(20)
"""
        worker = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = build_console.start_worker([sys.executable, "-c", worker], cwd=root)
            try:
                self.assertEqual(os.getpgid(proc.pid), proc.pid)
                self.assertNotEqual(os.getpgrp(), proc.pid)
                def wait_for(marker):
                    deadline = time.monotonic() + 5
                    while not (root / marker).exists() and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertTrue((root / marker).exists(), marker)
                wait_for("ready")
                window = Mock(proc=proc, work=root)
                build_console.BuildConsole.cancel_job(window)
                proc.wait(timeout=5)
                wait_for("stopped")
                self.assertIs(window.cancelled, True)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

    @unittest.skipUnless(sys.platform == "linux", "Linux command line entry points")
    def test_cli_rejects_play_before_log_or_workspace_changes(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, LOCALAPPDATA=tmp, APPDATA=tmp)
            for args in (["studio/main.py", "--startup", "launch", str(Path(tmp)/"log")],
                         ["studio/main.py", "--launch-active"], ["studio/launcher_play.py"]):
                result = subprocess.run([sys.executable, "-B", *args], cwd=root,
                                        capture_output=True, env=env, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"require Windows", result.stderr)
                self.assertEqual(list(Path(tmp).iterdir()), [])
