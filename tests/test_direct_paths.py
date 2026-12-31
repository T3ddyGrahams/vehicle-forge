# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the direct child's settings and loader handoff without starting a process."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_layered_player as layered, test_runner_contract as fixtures
from vehicle_runtime import (mod_service, mod_target, runner_contract, runner_storage,
                             stock_player)


class DirectSession(unittest.TestCase):
    inspect = fixtures.PortableRunner.inspect

    def setUp(self):
        fixtures.PortableRunner.setUp(self)
        self.game = self.root / "Game"
        self.game.mkdir()
        self.base = self.root / "Workspace" / "Profile" / "VehicleForge"
        self.session = self.base.parent / "session"
        self.enterContext(patch.object(mod_service, "runtime_data", return_value=self.base))
        self.enterContext(patch("vehicle_runtime.game_environment.source_title",
                                return_value=self.game / "fixture.exe"))
        self.enterContext(patch.object(runner_storage, "launcher_storage", return_value=None))

    def prepare(self, target, original, inherited, extra=None):
        mods = mod_target.locations(original, target)[0]
        pair = dict(path=str(original), runner=target, mods=str(mods))
        cfg = mod_service._configuration(self.base, pair)
        self.assertEqual(Path(cfg["root"]), self.session)
        mod_service._paths(cfg, create=True)
        env = stock_player.launch_environment(inherited)
        env.update(cfg["environment"])
        runner_storage.startup_options(target, env)
        preferences = []
        runner_storage.private_storage(original, original, self.game, env, lambda _: None,
                                       extra is not None, preferences)
        stock_player.runtime_paths(original, env)
        args = extra if extra is not None else preferences or cfg["arguments"][3:]
        args = runner_contract.direct_paths(pair, self.session, env, args)
        return env, args

    def portable(self):
        self.path.write_bytes(fixtures.image(fixtures.signals(b"SUSPECT") + (
            b"SUSPECT_CONFIG", b"SUSPECT_PIPELINE_CACHE_DIR", b"SUSPECT_HOMEVICTORY_SUSPECT_HOME")))
        return self.inspect()[0]

    def test_portable_mod_and_all_writable_options_stay_in_their_own_roots(self):
        target = self.portable()
        inherited = {"SUSPECT_" + key: "foreign" for key in (
            "HOME", "DATA_DIR", "CACHE_DIR", "MODS_DIR", "CONFIG", "PIPELINE_CACHE_DIR",
            "GAME_DIR", "PLUGIN_HOST", "PROGRESS_FILE", "CONTROLS_INI")}
        inherited.update(VICTORY_SUSPECT_HOME="foreign", SUSPECT_VSYNC="1")
        before = inherited.copy()
        env, args = self.prepare(target, self.path, inherited)
        self.assertEqual(inherited, before)
        self.assertNotIn("foreign", env.values())
        self.assertEqual(args, ("--", "-skipToIIS"))
        for key, path in (("DATA_DIR", "data"), ("CACHE_DIR", "cache"),
                          ("HOME", "."), ("CONFIG", "runner.toml"),
                          ("PIPELINE_CACHE_DIR", "cache/pipelines")):
            self.assertEqual(Path(env["SUSPECT_" + key]), self.session / path)
        self.assertEqual(Path(env["SUSPECT_MODS_DIR"]), self.path.parent / "mods")
        self.assertEqual(env["SUSPECT_VSYNC"], "1")
        self.assertFalse(any(key.startswith("LARP_") for key in env))
        self.assertFalse((self.path.parent / "mods").exists())

    def test_renamed_fork_uses_only_advertised_settings(self):
        target, _ = self.inspect()
        exe = self.path.rename(self.path.with_name("Another client.exe"))
        env, _ = self.prepare(target, exe, {"FUTURE_CONFIG": "foreign", "FUTURE_HOME": "foreign"})
        self.assertEqual(Path(env["FUTURE_MODS_DIR"]), exe.parent / "mods")
        self.assertNotIn("FUTURE_CONFIG", env)
        self.assertNotIn("FUTURE_HOME", env)
        self.assertNotIn("FUTURE_PIPELINE_CACHE_DIR", env)
        with self.assertRaisesRegex(ValueError, "Clean Launch"):
            self.prepare(target, exe, {"FUTURE_NO_MODS": "1"})

    def test_private_settings_reject_a_second_hardlink(self):
        target = self.portable()
        self.session.mkdir(parents=True)
        config = self.session / "runner.toml"
        config.write_bytes(b"untouched")
        # Also exercise the refusal on drives where hardlinks cannot be created.
        original_stat = Path.stat

        def linked(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if path == config and kwargs.get("follow_symlinks", True):
                return os.stat_result((*info[:3], 2, *info[4:]))
            return info

        with patch.object(Path, "stat", linked), self.assertRaisesRegex(ValueError, "unlinked"):
            self.prepare(target, self.path, {})
        self.assertEqual(config.read_bytes(), b"untouched")

    def test_private_home_cannot_add_an_unreviewed_search_root(self):
        target = self.portable()
        (self.session / "mods").mkdir(parents=True)
        (self.session / "mods/unreviewed.dll").write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "mods folder empty"):
            self.prepare(target, self.path, {})

    def test_lmb_initial_and_existing_launch_redirects_options_without_changing_originals(self):
        target = "lmb-0.8.1"
        _, exe, _ = layered.LayeredPlayer.original(self, target, "-direct")
        source = exe.parent.parent / "lmb.toml"
        env, _ = self.prepare(target, exe, {"LARP_CONFIG": "foreign", "LARP_MODS_DIR": "foreign"})
        self.assertFalse(source.exists())
        self.assertEqual(Path(env["LARP_CONFIG"]), self.session / "lmb.toml")
        self.assertNotIn("LARP_MODS_DIR", env)
        external = self.root / "ExternalCache"
        external.mkdir()
        original = f"[meta]\nconsole = 'series-s'\ncache_dir = '{external}'\n".encode()
        source.write_bytes(original)
        result, args = self.prepare(target, exe, {}, (
            "--config", str(source), "--progress-file", str(source.parent / "logs/prewarm-progress.json"),
            "--console", "series-s", "--"))
        self.assertEqual(Path(result["LARP_CACHE_DIR"]), self.session / "cache")
        self.assertEqual(Path(result["LARP_PIPELINE_CACHE_DIR"]), self.session / "cache/pipelines")
        self.assertEqual(result["LARP_TTAS_SPINFIX"], "0")
        self.assertEqual(result["LARP_RECOMP_SYNC"], "0")
        self.assertEqual(Path(args[1]), self.session / "lmb.toml")
        self.assertEqual(Path(args[3]), self.session / "logs/prewarm-progress.json")
        self.assertEqual(args[4:], ("--console", "series-s", "--"))
        self.assertEqual(Path(args[1]).read_bytes(), original)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(list(external.iterdir()), [])

    def test_classic_uses_reviewed_mod_directory_and_no_unrelated_config(self):
        target = "vodka-0.9.0"
        _, exe, _ = layered.LayeredPlayer.original(self, target, "-direct")
        env, _ = self.prepare(target, exe, {"LARP_CONFIG": "foreign", "LARP_MODS_DIR": "stale"})
        self.assertEqual(Path(env["LARP_MODS_DIR"]), exe.parent / "mods")
        self.assertEqual(Path(env["LARP_DATA_DIR"]), self.session / "data")
        self.assertEqual(Path(env["LARP_CACHE_DIR"]), self.session / "cache")
        self.assertNotIn("LARP_CONFIG", env)
        self.assertNotIn("LARP_PIPELINE_CACHE_DIR", env)
        with self.assertRaisesRegex(ValueError, "Unsupported launcher option"):
            self.prepare(target, exe, {}, ("--config", "outside"))
