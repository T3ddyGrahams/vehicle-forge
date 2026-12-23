import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from vehicle_runtime import library, platform_support


class PlatformSupportTests(unittest.TestCase):
    def test_windows_variables_are_honoured_on_every_platform(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": "/tmp/forge-local", "APPDATA": "/tmp/forge-roaming"}):
            self.assertEqual(platform_support.local_app_data(), Path("/tmp/forge-local"))
            self.assertEqual(platform_support.roaming_app_data(), Path("/tmp/forge-roaming"))

    @patch.object(platform_support, "IS_WINDOWS", False)
    def test_linux_defaults_use_only_absolute_xdg_locations(self):
        home = Path.cwd() / "home"
        env = {"XDG_DATA_HOME": str(home / "data"), "XDG_CONFIG_HOME": str(home / "config")}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(platform_support.local_app_data(), home / "data")
            self.assertEqual(platform_support.roaming_app_data(), home / "config")
        for env in ({}, {"XDG_DATA_HOME": "data", "XDG_CONFIG_HOME": "config"}):
            with patch.dict(os.environ, env, clear=True), patch.object(Path, "home", return_value=home):
                self.assertEqual(platform_support.local_app_data(), home / ".local/share")
                self.assertEqual(platform_support.roaming_app_data(), home / ".config")

    def test_encoder_uses_native_name_before_and_after_build(self):
        import import_reference_vehicle
        from tools import setup_sources
        for windows in (False, True):
            with self.subTest(windows=windows), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(platform_support, "IS_WINDOWS", windows):
                folder = Path(tmp).resolve() / "tools"
                folder.mkdir()
                base = folder / "vehicle-texture-dictionary"
                exe = base.with_suffix(".exe")
                expected = exe if windows else base
                with patch.object(setup_sources, "__file__", str(folder / "setup_sources.py")):
                    self.assertEqual(setup_sources.encoder_path(), expected)
                    exe.write_bytes(b"fixture")
                    self.assertEqual(platform_support.tool_path(base), expected)
                    self.assertEqual(platform_support.tool_path(exe), expected)
                    self.assertEqual(platform_support.find_tool(folder, base.name), expected)
                    base.write_bytes(b"fixture")
                    compiler = import_reference_vehicle.material_compiler(None, {"shaders": []}, folder, folder)
                    self.assertEqual(compiler.tool, expected)
                    self.assertEqual(setup_sources.encoder_path(), expected)

    def test_process_stamp_accepts_non_ascii_linux_names_and_ignores_zombies(self):
        from vehicle_runtime import package_status
        with patch.object(package_status, "os", name="os") as system, patch.object(Path, "read_bytes") as stat:
            system.name = "posix"
            for state, expected in ((b"S", 6789), (b"Z", None)):
                stat.return_value = b"123 (studio) \xff) " + state + b" 0" * 18 + b" 6789 0"
                self.assertEqual(package_status.process_stamp(123), expected)
            stat.return_value = b"invalid"
            self.assertIsNone(package_status.process_stamp(123))

    def test_no_window_flags_is_safe_on_posix(self):
        self.assertIsInstance(platform_support.no_window_flags(), int)
        self.assertEqual(platform_support.binary_name("tool"), "tool" + (".exe" if platform_support.IS_WINDOWS else ""))

    @unittest.skipIf(platform_support.IS_WINDOWS, "POSIX lock semantics")
    def test_library_lock_excludes_another_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            script = ("import sys, time; from pathlib import Path; "
                      "from vehicle_runtime import library; "
                      f"library.HOME=Path({str(home)!r}); "
                      "ctx=library.locked(); ctx.__enter__(); print('locked', flush=True); "
                      "sys.stdin.readline()")
            env = os.environ.copy()
            child = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, env=env)
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                with patch.object(library, "HOME", home):
                    with self.assertRaises(OSError):
                        with library.locked():
                            pass
            finally:
                if child.poll() is None:
                    child.stdin.write("\n")
                    child.stdin.flush()
                child.wait(timeout=10)
                child.stdin.close()
                child.stdout.close()
            with patch.object(library, "HOME", home):
                with library.locked():
                    pass


if __name__ == "__main__":
    unittest.main()
