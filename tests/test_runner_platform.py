"""Native runner actions must stop before touching profiles or invoking Windows APIs."""
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import build_runner, runner_dependencies
from vehicle_runtime import (
    game_environment, integration, launcher_link, platform_support, reference_host,
    runner_storage, runners, shared_game,
)


class OfflineRunnerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(platform_support, "IS_WINDOWS", False))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(runners, "HOME", self.root))
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.enterContext(patch.dict(os.environ, {"APPDATA": str(self.root)}))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("process started")))
        self.enterContext(patch.object(ctypes, "WinDLL", create=True,
                                       side_effect=AssertionError("Windows API called")))

    def test_no_runner_auto_activation_or_launcher_storage(self):
        exe = self.root / "RunnerBuilds/fixture/verified-pair/vodka.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        runners.detect()
        self.assertFalse((self.root / "active-runner.json").exists())
        self.assertFalse((self.root / "Runners").exists())
        with patch.object(runner_storage, "identity") as identify:
            self.assertIsNone(launcher_link.candidate("profile"))
            self.assertIsNone(runner_storage.launcher_storage(exe, self.root))
            self.assertIsNone(runner_storage.lmb_storage(exe, self.root))
            identify.assert_not_called()

    def test_native_setup_rejected_before_creating_output(self):
        argv = ["build_runner.py", "auto", "--upstream", ".", "--vise", ".",
                "--output", str(self.root), "--repair-runtime"]
        with patch.object(sys, "argv", argv), self.assertRaisesRegex(ValueError, "Windows"):
            build_runner.main()
        for action, args in (
            (build_runner.pairing, (self.root, self.root / "runner.exe", self.root, "auto", "rev")),
            (build_runner.repair_runtime, (self.root, "auto", "rev", "bin", None, None)),
            (build_runner.build_components, (self.root, None, None, None)),
            (runner_dependencies.prepare_agility, (self.root, (), self.root, {})),
            (runner_dependencies.stage_runtime, (self.root, None, None, "auto", "rev")),
            (runners.configure, ("profile", self.root)),
            (runners.update_host, ("profile", self.root)),
            (game_environment.prepare, (self.root, "profile")),
            (integration.change, ("profile",)),
        ):
            with self.subTest(action=action.__name__), self.assertRaisesRegex(ValueError, "Windows"):
                action(*args)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_deployment_and_launch_rejected_before_profile_checks(self):
        with patch.object(runners, "require") as inspect:
            for action, args in (
                (reference_host.idle, ({"process": "larp.exe"},)),
                (reference_host.stage, ()),
                (reference_host.launch_prepared, ()),
                (reference_host.launch, ()),
                (launcher_link.remember_installation, ("profile", self.root)),
                (launcher_link.connect, ("profile", "reviewed")),
                (launcher_link.standalone, ("profile",)),
                (launcher_link.build_entry, ("profile", self.root / "helper.exe")),
                (launcher_link.lmb_launcher, ("profile",)),
                (launcher_link.lmb_parent, (self.root / "helper.exe",)),
                (launcher_link.play, ("profile",)),
                (runner_storage.reuse, (self.root, self.root, {}, None, self.root)),
                (runner_storage.publish_provider, (self.root, self.root / "provider")),
            ):
                with self.subTest(action=action.__name__), self.assertRaisesRegex(ValueError, "Windows"):
                    action(*args)
            inspect.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_shared_game_guard_stops_before_process_or_handshake(self):
        with self.assertRaisesRegex(ValueError, "Windows"):
            with shared_game.shared_file_handles([]):
                self.fail("Windows file handles were opened")
        with self.assertRaisesRegex(ValueError, "Windows"):
            shared_game.guard_job()
        with self.assertRaisesRegex(ValueError, "Windows"):
            shared_game.supervise(self.root, self.root, [], self.root / "status.json")
        with self.assertRaisesRegex(ValueError, "Windows"):
            shared_game.launch_shared({}, self.root, [], cwd=self.root)
        self.assertEqual(list(self.root.iterdir()), [])
