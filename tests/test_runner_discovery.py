"""Installation evidence is display-only, even for an in-place launcher update."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from vehicle_runtime import runners, runner_identity, runner_selection, stock_player


def image(extra=b"", machine=0x8664):
    return b"MZ" + bytes(58) + struct.pack("<I4sH", 64, b"PE\0\0", machine) + extra


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "download" / "nested" / "release"
        self.folder.mkdir(parents=True)
        self.home = self.root / "VehicleForge"
        self.home.mkdir()
        self.enterContext(patch.object(runners, "HOME", self.home))
        self.enterContext(patch.dict("os.environ", LOCALAPPDATA=str(self.root)))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no discovery execution")))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("offline discovery")))

    def test_pascal_launchers_and_unlisted_updates_are_not_trust(self):
        for name in ("vodka.exe", "vodka-avx1.exe", "PascalVODKA.exe"):
            path = self.folder / name
            (self.folder/"Run-Pascal.cmd").touch()
            (self.folder/"shader-replace").mkdir(exist_ok=True)
            for version in ("0.9.10", "0.9.14", "1.40.2"):
                path.write_bytes(image(version.encode()))
                (self.folder / "CHANGELOG.md").write_text(f"## {version} - update")
                self.assertEqual(runner_selection.folder_candidates(self.root/"download"), ([], [path]))
                key = runners.add(path)
                row = runners.inspect(key, display=True)
                self.assertEqual(row["identity"].title, "PascalVODKA " + version)
                self.assertEqual(row["compatibility_state"], "Experimental")
                self.assertFalse(row["profile_id"] or row["stock_target"] or row["prepare_original"])
                self.assertFalse(row["recognized"] or runners.supports_startup(row))
                self.assertIn(version, runners.diagnostics(key))
                with self.assertRaises(ValueError):
                    runners.require(key)
                self.assertEqual(path.read_bytes(), image(version.encode()))
            path.unlink()

    def test_manifests_are_evidence_only(self):
        path = self.folder / "vodka.exe"
        path.write_bytes(image())
        (self.folder/"shader-replace").mkdir()
        for key,(rev,_,version) in runner_identity.RUNNER_PROFILES.items():
            if key.startswith("pascalvodka-"):
                (self.folder / "runner-runtime.json").write_text(json.dumps({"revision":rev}))
                self.assertEqual(runner_identity.identify(path, runners.digest(path)).title, "PascalVODKA " + version)
                self.assertFalse(runners.inspect(runners.add(path))["recognized"])

    def test_renamed_programs_incomplete_unsupported_and_empty(self):
        scan = lambda: runner_selection.folder_candidates(self.folder, diagnostics=True)
        self.assertEqual(scan(), ([], [], []))
        (self.folder/"vodka-launcher.exe").touch()
        self.assertIn("launcher", scan()[2][0])
        path = self.folder/"vodka.exe"
        path.write_bytes(image(machine=0x14c))
        self.assertIn("x86", scan()[2][0])
        path.write_bytes(image())
        self.assertIn("Incomplete", scan()[2][0])
        (self.folder/"vodka-launcher.exe").unlink()
        self.assertIn("Unknown runner", scan()[2][0])
        renamed = path.rename(self.folder/"other.exe")
        with patch.dict(runners.HOSTS, {runners.digest(renamed):("Vodka 0.9.0 stock",0)}):
            self.assertIn("Unexpected", scan()[2][0])
            self.assertFalse(scan()[0])

    def test_known_then_changed_runtime_and_updated_profile(self):
        stock = self.folder/"vodka.exe"
        stock.write_bytes(image())
        (self.folder/"vodka-launcher.exe").touch()
        (self.folder/"shader-replace").mkdir()
        shader = self.folder/"shader-replace"/"a.dxil"
        shader.write_bytes(b"old")
        sha = runners.digest(stock)
        profile = "vodka-0.9.0"
        inputs = stock_player._fingerprint(stock_player._runtime(stock, profile))
        with patch.dict(runners.HOSTS, {sha:("Vodka 0.9.0 stock",0)}), patch.dict(stock_player.PINS, {profile:(sha,inputs)}):
            key = runners.add(stock)
            row = runners.inspect(key, display=True)
            self.assertTrue(row["prepare_original"])
            # A known executable retains its earlier managed evidence. The
            # independent mods route needs a separate gameplay result.
            from vehicle_runtime import player
            self.assertTrue(player.MOD_PIN and player.STREAM_CATALOGUE)
            self.assertEqual(row["compatibility_state"], "Mod connection available, gameplay unverified")
            with patch.multiple(player, MOD_PIN="", STREAM_CATALOGUE=False):
                legacy = runners.inspect(key, display=True)
                self.assertEqual(legacy["compatibility_state"], "Gameplay validated")
            shader.write_bytes(b"updated")
            changed = runners.inspect(key, display=True)
            self.assertFalse(changed["prepare_original"])
            self.assertIn("installation_issue", changed)
            saved = runners.directory(key)/"runner.json"
            saved.write_text(json.dumps(dict(version=1, executable=str(self.root/"other.exe"),
                                             originalRunner=str(stock), managedSourceSha256=sha)))
            original = saved.read_bytes()
            stock.write_bytes(image(b"automatic update"))
            with self.assertRaises(ValueError):
                runners.inspect(key)
            after = runners.add(stock)
            self.assertNotEqual(after, key)
            self.assertEqual(after, runners.add(stock))
            self.assertEqual(saved.read_bytes(), original)
            self.assertFalse(runners.inspect(after, display=True)["prepare_original"])

    def test_bin_update_never_uses_verified_backup(self):
        new = self.folder/"bin/larp.exe"
        old = self.folder/"backup/bin/larp.exe"
        for file in (old, new):
            (file.parent/"shader-replace").mkdir(parents=True)
            file.write_bytes(image(file.parent.parent.name.encode()))
        (self.folder/"lmb.toml").touch()
        with patch.dict(runners.HOSTS, {runners.digest(old):("Reviewed older runner",0)}):
            self.assertEqual(runner_selection.folder_candidates(self.folder), ([], [new]))
            key = runners.add(self.folder)
            self.assertEqual(runners.executable(key), new)
            self.assertFalse(runners.inspect(key, display=True)["prepare_original"])

    def test_local_product_version_and_launcher_are_evidence_only(self):
        path = self.folder/"vodka.exe"
        launcher = self.folder/"vodka-launcher.exe"
        launcher.touch()
        path.write_bytes(image())
        (self.folder/"shader-replace").mkdir()
        with patch.object(runner_identity, "pe_metadata", side_effect=lambda p:
                          ("pascalvodka", "0.7.5") if p == path else ("launcher", "0.9.14")):
            row = runners.inspect(runners.add(self.folder), display=True)
            self.assertEqual(row["identity"].title, "PascalVODKA 0.9.14")
            self.assertFalse(row["profile_id"] or row["abi"] or row["recognized"])
            self.assertIn("launcher version", runners.diagnostics(runners.add(path)))

    def test_new_family_versions_without_pins(self):
        for name, marker, family in (("larp.exe", "lmb.toml", "lmb"), ("vodka.exe","vodka-launcher.exe","vodka"),
                                     ("larp.exe","larp-city.exe","larp-city")):
            root = self.folder / family
            (root/"shader-replace").mkdir(parents=True)
            path = root/name
            path.write_bytes(image())
            (root/marker).touch()
            (root/"CHANGELOG.md").write_text("## v12.42.1")
            row = runners.inspect(runners.add(path), display=True)
            self.assertEqual(row["identity"].family, family)
            self.assertEqual(row["identity"].version, "12.42.1")
            self.assertFalse(row["recognized"] or row["support_available"] or row["abi"])
