"""Exercise stock discovery, title-independent trust and offline preparation."""
from pathlib import Path
import unittest
from unittest.mock import patch

import test_layered_player as fixtures
from vehicle_runtime import (managed_player, player, runner_adapters as adapters,
                             runner_selection, runners, stock_player)


class Capabilities(unittest.TestCase):
    def setUp(self):
        fixtures.LayeredPlayer.setUp(self)
        self.outer = self.root / "Moved installation" / "Darner 例" / "darner.exe"
        self.outer.parent.mkdir(parents=True)
        self.outer.write_bytes(fixtures.payload("launcher") + b"\0".join(adapters.ADAPTERS["darner"].markers))
        self.sha = player.digest(self.outer)
        self.target = "darner-2027.04.01.01"

    def test_only_outer_darner_is_selectable_and_a_filename_cannot_grant_trust(self):
        nested = self.outer.parent / "native"
        nested.mkdir()
        (nested / "darner.exe").write_bytes(self.outer.read_bytes())
        with patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(runner_selection.folder_candidates(self.outer.parent), ([], [self.outer]))
            self.assertEqual(runner_selection.folder_candidates(nested), ([], []))
            raw = runners.inspect(runners.add(self.outer), display=True)
            self.assertEqual(raw["compatibility"], "Untrusted")
            self.assertFalse(raw["recognized"] or raw["prepare_original"])
            self.outer.write_bytes(fixtures.payload("unknown"))
            self.assertEqual(runner_selection.folder_candidates(self.outer.parent), ([], []))

    def test_damaged_direct_installation_cannot_select_a_nested_backup(self):
        backup = self.outer.parent / "backup" / self.outer.name
        backup.parent.mkdir()
        backup.write_bytes(self.outer.read_bytes())
        self.outer.write_bytes(b"interrupted update")
        with patch.dict(adapters.DARNER, {self.target: self.sha}):
            found, hints, issues = runner_selection.folder_candidates(self.outer.parent, diagnostics=True)
            self.assertEqual((found, hints), ([], []))
            self.assertTrue(any("Invalid Windows executable" in item for item in issues))
            self.assertEqual(runner_selection.folder_candidates(backup.parent)[0], [backup])

    def test_missing_native_contract_or_wrong_architecture_stays_blocked(self):
        for token in (b"DARNER_DATA_DIR", b"darner_native.dll", adapters._TITLE, b"xinput1_4.dll"):
            original = self.outer.read_bytes()
            self.outer.write_bytes(original.replace(token, b"x"))
            self.assertTrue(adapters.probe(self.outer, "darner"))
            self.outer.write_bytes(original)
        self.outer.write_bytes(self.outer.read_bytes().replace(b"\x64\x86", b"\x4c\x01"))
        self.assertIn("x64", adapters.probe(self.outer, "darner"))

    def test_moonshot_tools_are_not_the_lmb_bin_contract(self):
        root = self.root / "New LMB"
        (root / "tools").mkdir(parents=True)
        for name in ("tools/larp_runtime.dll", "tools/larp-convert.exe", "larp-launcher.exe", "larp.exe"):
            (root / name).write_bytes(fixtures.payload(name))
        found, hints, problems = runner_selection.folder_candidates(root, diagnostics=True)
        self.assertFalse(found or hints)
        self.assertIn("Moonshot", problems[0])

    def test_two_releases_are_detected_without_inheriting_the_title_or_pair(self):
        old = self.root / "Earlier" / self.outer.name
        old.parent.mkdir()
        old.write_bytes(self.outer.read_bytes() + b"previous")
        with patch.dict(adapters.DARNER, {self.target: self.sha, "darner-2027.03.30.01": player.digest(old)}):
            self.assertCountEqual(runner_selection.folder_candidates(self.root)[0], [old, self.outer])
            key, other = runners.add(self.outer), runners.add(old)
            self.assertNotEqual(key, other)
            self.assertEqual(runners.inspect(key, display=True)["compatibility"], "Compatible")
            self.assertFalse(runners.supports_startup(runners.inspect(key)))
            with self.assertRaises(ValueError):
                managed_player.prepare(key, self.outer, self.sha, **self.options)
            managed_player.prepare(key, self.outer, self.sha, **self.options, layered=True)
            info = runners.inspect(key)
            self.assertEqual(info["version"], "2027.04.01.01")
            self.assertEqual(info["interfaces"]["arguments"], ["--execute"])
            self.assertEqual(info["game"], "unconfigured")
            self.assertFalse(info["abi"])
            self.assertTrue(info["original_vfs"])
            self.assertFalse(runners.inspect(other)["original_vfs"])
            with self.assertRaises(ValueError):
                runners.require(key)
            host = runners.executable(key)
            self.assertEqual(host.read_bytes(), self.outer.read_bytes())
            self.assertFalse((host.parent / "plugins").exists())
            for name in stock_player.FORGE_0910:
                self.assertTrue((host.parent / "native" / name).is_file())
            for name in ("winmm.dll", "native/unknown.asi", "native/vise_core.dll"):
                path = host.parent / name
                before = path.read_bytes() if path.exists() else None
                path.write_bytes(fixtures.payload("replacement"))
                with self.assertRaises(ValueError):
                    runners.inspect(key)
                if before is None:
                    path.unlink()
                else:
                    path.write_bytes(before)

    def test_classes_are_independent_of_version_strings(self):
        from vehicle_runtime.runner_identity import Evidence
        for profile in ("vodka-0.9.0", "lmb-0.8.1"):
            self.assertEqual(adapters.classify(dict(profile_id=profile, prepare_original=True)), "Verified")
            self.assertEqual(adapters.classify(dict(profile_id=profile, installation_issue="missing")), "Unsupported")
        self.assertEqual(adapters.classify(dict(identity=Evidence("darner", "2026.12.26.01"))), "Experimental")
        self.assertEqual(adapters.classify({}), "Untrusted")
