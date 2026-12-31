"""Static PE discovery and a complete private setup without running a candidate."""
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import test_layered_player as fixtures
from vehicle_runtime import (managed_player, player, runner_adapters as adapters,
                             runner_contract, runner_release, runner_selection, runner_update,
                             runners, stock_player)


def image(markers, *, machine=0x8664, flags=0x22, attached=b""):
    """Non-runnable PE fixture with a single mapped section and optional overlay."""
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I4sHH12xHHH", data, 60, 64, b"PE\0\0", machine, 1, 240, flags, 0x20B)
    struct.pack_into("<H", data, 64 + 24 + 68, 3)
    section = 64 + 24 + 240
    payload = b"\0".join(markers)
    struct.pack_into("<8s8xII12xI", data, section, b".text", len(payload), len(data), 0x60000020)
    return bytes(data) + payload + attached


def signals(prefix=b"FUTURE"):
    return adapters._COMMON + (b"--execute",) + tuple(
        prefix + key for key in (b"_DATA_DIR", b"_CACHE_DIR", b"_NO_MODS", b"_MODS_DIR"))


class PortableRunner(unittest.TestCase):
    def setUp(self):
        fixtures.LayeredPlayer.setUp(self)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("never run a probe")))
        self.enterContext(patch.object(runner_release, "_open", side_effect=AssertionError("offline test")))
        self.enterContext(patch("vehicle_runtime.platform_support.local_app_data", return_value=runners.HOME.parent))
        self.base = self.root / "install"
        self.path = self.base / "build" / "bin" / "Next Engine.EXE"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(image(signals()))
        shaders = self.path.parent / "shader-replace"
        shaders.mkdir()
        (shaders / "compiled.dxil").write_bytes(b"fixture")

    def inspect(self):
        return runner_release.inspect_selected(self.path, cancelled=lambda: False)

    def test_nested_executable_selection_and_inventory_on_rename(self):
        for selected in (self.base, self.path.parent, self.path):
            self.assertEqual(runner_selection.folder_candidates(selected), ([], [self.path]))
        target, digest = self.inspect()
        self.assertTrue(adapters.portable(target))
        self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
        self.path = self.path.rename(self.path.with_name("New name.exe"))
        self.assertEqual(self.inspect(), (target, digest))
        self.assertEqual(runner_selection.folder_candidates(self.base), ([self.path], []))
        row = runners.inspect(runners.add(self.path), display=True)
        self.assertTrue(row["prepare_original"] and row["origin_unverified"])
        self.assertEqual(row["compatibility"], "Experimental")
        (self.path.parent / "shader-replace/compiled.dxil").write_bytes(b"later")
        with self.assertRaises(ValueError):
            self.inspect()

    def test_reject_helpers_wrong_architecture_and_false_signals(self):
        for name in ("Launcher.exe", "RunnerUpdater.exe", "client-unins000.exe",
                     "install-setup.exe", "CrashReporter.exe", "crashpad_handler.exe"):
            self.path.with_name(name).write_bytes(self.path.read_bytes())
        self.path.with_name("demo.exe").write_bytes(image((b"tool",), attached=self.path.read_bytes()))
        self.path.with_name("wrong.exe").write_bytes(image(signals(), machine=0xaa64))
        self.path.with_name("unused.exe").write_bytes(image(signals(), flags=0x2022))
        self.path.with_name("partial.exe").write_bytes(image(signals()[:-2]))
        self.path.with_name("unrelated.exe").write_bytes(image((b"--execute",)))
        self.path.with_name("short.exe").write_bytes(self.path.read_bytes()[:-1])
        self.assertEqual(runner_selection.folder_candidates(self.base), ([], [self.path]))
        for rejected in self.path.parent.glob("*.exe"):
            if rejected != self.path:
                with self.subTest(path=rejected.name), self.assertRaises(ValueError):
                    runner_release.inspect_selected(rejected, cancelled=lambda: False)
        with patch("vehicle_runtime.runner_identity.pe_metadata",
                   side_effect=lambda p, roles=False: ("Crash Reporter" if roles else "A Project", "")):
            self.assertEqual(runner_selection.folder_candidates(self.path), ([], []))

    def test_conflicting_namespaces_and_incomplete_tree(self):
        self.path.write_bytes(image(signals() + signals(b"ANOTHER")))
        self.assertEqual(runner_selection.folder_candidates(self.path), ([], []))
        self.path.write_bytes(image(signals()))
        (self.path.parent / "shader-replace/compiled.dxil").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.inspect()

    def test_local_checksum_never_proves_origin_or_permits_a_mismatch(self):
        manifest = self.path.with_name("build-info.json")
        manifest.write_text(json.dumps({"sha256": "a" * 64}))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.inspect()
        self.assertFalse(adapters._receipt(player.digest(self.path)).exists())
        manifest.write_text(json.dumps({"sha256": player.digest(self.path)}))
        target, _ = self.inspect()
        self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
        self.path.write_bytes(image(signals() + (b"tamper",)))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.inspect()

    def test_separate_graphics_not_mixed_with_source_inventory(self):
        target, before = self.inspect()
        self.assertTrue(adapters.release(target)["needsGraphics"])
        key = runners.add(self.path)
        private = fixtures.payload("d3d")
        from hashlib import sha256
        spec = {"agilityFiles": {"D3D12Core.dll": sha256(private).hexdigest()}}

        def install(_, stage, actual, progress, cancelled):
            self.assertEqual(actual, spec)
            (stage / "D3D12").mkdir()
            (stage / "D3D12/D3D12Core.dll").write_bytes(private)

        with patch.object(stock_player, "requirements", return_value=spec), \
                patch("vehicle_runtime.player_component._graphics", side_effect=install):
            managed_player.prepare(key, self.path, before, **self.options, layered=True)
            host = runners.executable(key)
            stock_player.verify(host, target, layered=True)
            (host.parent / "D3D12/D3D12Core.dll").write_bytes(b"corrupted")
            with self.assertRaises(ValueError):
                stock_player.verify(host, target, layered=True)
        self.assertFalse((self.path.parent / "D3D12").exists())

    def test_multiple_candidates_include_verified_and_unverified_siblings(self):
        self.inspect()
        extra = self.base / "Next.exe"
        extra.write_bytes(image(signals(b"OTHER")))
        (self.base / "shader-replace").mkdir()
        (self.base / "shader-replace/a").write_bytes(b"test")
        self.assertEqual(runner_selection.folder_candidates(self.base), ([self.path], [extra]))
        self.assertEqual(runner_selection.folder_candidates(extra), ([], [extra]))
        self.assertEqual(runner_selection.folder_candidates(self.path), ([self.path], []))
        with self.assertRaises(ValueError):
            runners.add(self.base)

    def test_renamed_known_release_checks_original_publisher_and_companions(self):
        self.path.write_bytes(image(adapters.ADAPTERS["continued"].markers))
        with patch.object(runner_release, "_official", side_effect=ValueError("checksum mismatch")) as check:
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                self.inspect()
            self.assertEqual(check.call_args.args[1], "continued")
            self.assertIn(adapters.ADAPTERS["continued"].executable, check.call_args.args[4])
        with patch.object(runner_release, "_official", return_value="10.1.2"):
            target, _ = self.inspect()
        self.assertEqual(adapters.release(target)["source"], "official release")
        self.assertEqual(stock_player.installation_issue(self.path, target), "")

    def test_bundled_runtime_isolation_launch_and_transactional_update(self):
        (self.path.parent / "shader-replace/compiled.dxil").unlink()
        for name in ("SDL3.dll", "D3D12/D3D12Core.dll", "licenses/Runtime.txt"):
            file = self.path.parent / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(fixtures.payload(name))
        (self.path.parent / "user.ini").write_bytes(b"private")
        target, before = self.inspect()
        key = runners.add(self.path)
        managed_player.prepare(key, self.path, before, **self.options, layered=True)
        exe = runners.executable(key)
        self.assertTrue(stock_player.approved(exe, target, layered=True))
        self.assertNotEqual(exe, self.path)
        self.assertFalse((exe.parent / "user.ini").exists())
        self.assertEqual((exe.parent / "runner-notices/Runtime.txt").read_bytes(), fixtures.payload("licenses/Runtime.txt"))
        env = stock_player.launch_environment({"FUTURE_GAME_DIR": "stale", "FUTURE_CONFIG": "stale",
                                               "FUTURE_CACHE_DIR": "stale", "FUTURE_MODS_DIR": "stale"})
        env.update(LARP_DATA_DIR="private", LARP_CACHE_DIR="cache")
        stock_player.runtime_paths(exe, env)
        self.assertEqual(env["FUTURE_DATA_DIR"], "private")
        self.assertEqual(env["FUTURE_CACHE_DIR"], "cache")
        self.assertNotIn("stale", env.values())
        self.assertNotIn("FUTURE_SHADER_REPLACE", env)
        with self.assertRaisesRegex(ValueError, "Clean Launch"):
            runner_contract.launch_paths(exe, {"FUTURE_NO_MODS": "1"})
        vehicle = runners.directory(key) / "Installed/vehicle/vehicle.zft"
        vehicle.parent.mkdir(parents=True)
        vehicle.write_bytes(b"installed")
        self.path.write_bytes(image(signals() + (b"new compatible revision",)))
        source, after = runner_update.inspect_change(key, lambda: False)
        self.assertNotEqual(before, after)
        managed_player.prepare(key, source, after, **self.options, layered=True)
        self.assertEqual(runners.add(source), key)
        self.assertEqual(vehicle.read_bytes(), b"installed")
        self.assertEqual(player.digest(runners.executable(key)), after)
        row = runners.inspect(key, display=True)
        self.assertTrue(row["origin_unverified"] and row["layered_vfs"])
        self.assertEqual(row["pairing_status"], "verified")
