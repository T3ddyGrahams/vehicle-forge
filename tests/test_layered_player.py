"""Synthetic original runners and sealed archives. No real host, network or user approvals."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from vehicle_runtime import library, managed_player as managed, player, runners, stock_player as stock
from vehicle_runtime.core import load


def payload(name):
    # Minimal x64 header read by executable_architecture. Never executable.
    return b"MZ" + bytes(58) + b"\x40\0\0\0PE\0\0\x64\x86" + name.encode()


class LayeredPlayer(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = self.root / "Local" / "VehicleForge"
        home.mkdir(parents=True)
        self.offline = self.root / "Offline"
        self.offline.mkdir()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(home.parent), APPDATA=str(self.root)))
        self.enterContext(patch.object(runners, "HOME", home))
        self.enterContext(patch.object(library, "HOME", home))
        self.enterContext(patch.object(player, "OFFLINE", self.offline))
        self.enterContext(patch("vehicle_runtime.platform_support.IS_WINDOWS", True))
        self.enterContext(patch("vehicle_runtime.reference_host.idle"))
        self.enterContext(patch.object(stock, "requirements", return_value={"agilityFiles": {}}))
        self.network = self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError))
        self.options = dict(consent=True, progress=lambda _: None, cancelled=lambda: False, original_vfs=True)
        # These synthetic archives represent the proxy-only generation. An
        # unrelated change to the bundled player must not add files to them.
        # NativeModService supplies its own entry and the corresponding pin.
        self.enterContext(patch.multiple(player, MOD_PIN="", STREAM_CATALOGUE=False,
                                         MOD_FOOTPRINT=0, LAYERED_FOOTPRINT=0))
        for layered, components in ((False, stock.UPSTREAM_097), (True, stock.FORGE_0910)):
            prefix = "LAYERED_" if layered else ""
            archive = self.offline / getattr(player, prefix + "ASSET")
            hashes = {}
            with zipfile.ZipFile(archive, "x") as z:
                notices = player.FORGE_NOTICES if layered else (*player.NOTICES, "plugins/vehicle_runtime.asi")
                for name in (*components, *notices):
                    data = payload(name if name.startswith("profiles/") else archive.stem + name)
                    z.writestr(archive.stem + "/" + name, data)
                    if name in components:
                        hashes[name] = sha256(data).hexdigest()
                if layered:
                    z.writestr(archive.stem + "/manifest.json", json.dumps(dict(
                        schema=1, version=player.FORGE_VERSION, source=player.FORGE_SOURCE,
                        upstream=player.FORGE_UPSTREAM, components=hashes)))
            self.enterContext(patch.dict(components, hashes))
            self.enterContext(patch.object(player, prefix + "PIN", player.digest(archive)))
            self.enterContext(patch.object(player, prefix + "SIZE", archive.stat().st_size))

    def original(self, target, suffix):
        lmb = target == "lmb-0.8.1"
        folder = self.root / (target + suffix)
        if lmb:
            folder /= "bin"
        (folder / "shader-replace").mkdir(parents=True)
        (folder / "shader-replace/sample.dxil").write_bytes(b"fixture")
        exe = folder / ("larp.exe" if lmb else "vodka.exe")
        exe.write_bytes(payload(target))
        if lmb:
            for name in stock._LMB_DIRS:
                (folder / name).mkdir()
                (folder / name / "example.txt").write_bytes(b"fixture")
            for name in stock._LMB_FILES:
                (folder / name).write_bytes(payload(name))
        fingerprint = player.digest(exe)
        runtime = stock._fingerprint(stock._runtime(exe, target))
        kind = "LARP More Better stock" if lmb else "Vodka 0.9.0 stock"
        self.enterContext(patch.dict(managed.HOSTS, {fingerprint: (kind, 0)}))
        self.enterContext(patch.dict(stock.PINS, {target: (fingerprint, runtime)}))
        return runners.add(exe), exe, fingerprint

    def reviewed_original(self, target):
        args = self.original(target, "/Install (Example) [A] ä/AppData/Local/larp-more-better")
        files = stock._runtime(args[1], target)
        inventory = self.root / (target + ".json")
        hashes = {name: player.digest(path) for name, path in files.items()}
        inventory.write_text(json.dumps({stock.PINS[target][1]: hashes}))
        self.enterContext(patch.object(stock, "INVENTORY", inventory))
        return args

    def test_published_inventory_matches_existing_trust_pins(self):
        inventories = load(stock.INVENTORY)
        self.assertEqual(set(inventories), {h for _, h in stock.PINS.values()})
        for target, (sha, aggregate) in stock.PINS.items():
            hashes = inventories[aggregate]
            self.assertEqual(stock._inventory_hash(hashes), aggregate)
            self.assertEqual(hashes[stock.adapters.adapter(target).executable], sha)

    def test_original_inventory_ignores_only_unstaged_files_and_never_uses_abi1(self):
        for target in ("lmb-0.8.1", "vodka-0.9.0"):
            with self.subTest(target=target):
                key, exe, sha = self.reviewed_original(target)
                root = managed.installation(exe)
                if target.startswith("lmb-"):
                    (root / "larp-launcher.exe").write_bytes(payload("launcher"))
                    self.assertFalse((root / "lmb.toml").exists())
                extra = "presets/Custom.ini" if target.startswith("lmb-") else "shader-replace/custom.dxil"
                for name in (extra, "shader-replace/foreign.dll"):
                    (exe.parent / name).write_bytes(payload("unreviewed"))
                self.assertEqual(runners.add(root), key)
                self.assertEqual(runners.add(exe.parent), key)
                with patch.object(managed, "archive", side_effect=AssertionError("legacy package probe")):
                    info = runners.inspect(key, display=True)
                    self.assertTrue(info["prepare_original"] and info["support_available"])
                    self.assertEqual((info["abi"], info["dependency_status"]), (0, "available"))
                    self.assertEqual(info["runtime_missing"], [])
                    self.assertNotIn("adapter", info["error"])
                    with self.assertRaisesRegex(ValueError, "Check and prepare"):
                        runners.require(key)
                    managed.prepare(key, exe, sha, **self.options, layered=True)
                host = runners.executable(key)
                self.assertEqual(runners.add(root), key)
                self.assertEqual(player.digest(host), sha)
                self.assertEqual(runners.inspect(key)["pairing_status"], "verified")
                for name in (extra, "shader-replace/foreign.dll"):
                    self.assertFalse((host.parent / name).exists())
                    self.assertEqual((exe.parent / name).read_bytes(), payload("unreviewed"))
                (host.parent / extra).write_bytes(b"unexpected private file")
                with self.assertRaisesRegex(ValueError, "runtime files changed"):
                    runners.inspect(key)

    def test_incomplete_appdata_bin_fails_closed_before_setup_and_allows_repair(self):
        key, exe, sha = self.reviewed_original("lmb-0.8.1")
        sdl = exe.with_name("SDL3.dll")
        original = sdl.read_bytes()
        for changed in (None, payload("different")):
            if changed is None:
                sdl.unlink()
            else:
                sdl.write_bytes(changed)
            row = runners.inspect(key, display=True)
            self.assertEqual(row["error"], row["installation_issue"])
            self.assertEqual(runners.target_error(row["profile_id"], row), row["error"])
            self.assertFalse(row["support_available"] or row["prepare_original"] or row["source_build"])
            self.assertEqual(row["dependency_status"], "missing")
            with self.assertRaisesRegex(ValueError, "SDL3.dll"):
                runners.require(key)
            with self.assertRaisesRegex(ValueError, "SDL3.dll"):
                managed.prepare(key, exe, sha, **self.options, layered=True)
            self.assertFalse(managed.folder_for(key).exists())
        sdl.write_bytes(original)
        self.assertTrue(runners.inspect(key)["prepare_original"])
        managed.prepare(key, exe, sha, **self.options, layered=True)
        self.assertTrue(runners.supports_startup(runners.inspect(key)))

    def test_corrupt_inventory_cannot_add_path_or_change_expected_hash(self):
        key, exe, sha = self.reviewed_original("lmb-0.8.1")
        db = load(stock.INVENTORY)
        for hashes in db.values():
            hashes["../unexpected.dll"] = "0"*64
        stock.INVENTORY.write_text(json.dumps(db))
        self.assertFalse(stock.available(exe, "lmb-0.8.1", sha))
        with self.assertRaisesRegex(ValueError, "inventory failed"):
            managed.prepare(key, exe, sha, **self.options, layered=True)

    def test_isolated_original_profiles_and_no_cross_approval(self):
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            with self.subTest(target=target):
                old = self.original(target, "-original")
                new = self.original(target, "-test")
                managed.prepare(*old, **self.options)
                previous = runners.executable(old[0])
                approval = stock.approval_path(previous)
                saved = approval.read_bytes()
                self.assertNotIn("layeredVfs", load(runners.directory(old[0]) / "runner.json"))
                managed.prepare(*new, **self.options, layered=True)
                host = runners.executable(new[0])
                profile = load(runners.directory(new[0]) / "runner.json")
                self.assertIs(profile["layeredVfs"], True)
                self.assertIs(profile["originalVfs"], True)
                self.assertEqual(player.digest(host), new[2])
                self.assertEqual(load(stock.approval_path(host))["scope"], stock.LAYERED_SCOPE)
                self.assertTrue(stock.approved(host, target, layered=True))
                self.assertFalse(stock.approved(host, target))
                self.assertFalse(stock.approved(previous, target, layered=True))
                self.assertTrue(stock.approved(previous, target))
                self.assertEqual(approval.read_bytes(), saved)
                self.assertIsNone(player.approval(host, new[2]))
                self.assertFalse((new[1].parent / "plugins").exists())
                self.assertFalse((host.parent / "plugins/vehicle_runtime.asi").exists())
                self.assertEqual(len(stock.FORGE_0910), 6)
                for path, enabled in ((host, True), (previous, False)):
                    ini = (path.parent / "vise-vfs.ini").read_text("ascii")
                    self.assertEqual("enable_xml_patches=true" in ini, enabled)
                with self.assertRaisesRegex(ValueError, "exact official"):
                    stock.verify(host, target)
                with self.assertRaisesRegex(ValueError, "separate profile"):
                    managed.prepare(*old, **self.options, layered=True)
                host.rename(host.with_suffix(".missing"))
                with self.assertRaisesRegex(ValueError, "separate profile"):
                    managed.prepare(*new, **self.options)
                self.assertFalse(host.exists())
                self.assertEqual(approval.read_bytes(), saved)
        self.network.assert_not_called()

    def test_requires_fresh_consent_rejects_mixed_components_and_diagnostics(self):
        target = "vodka-0.9.0"
        args = self.original(target, "")
        for override in (dict(original_vfs=False), dict(source_build="other"), dict(component="other")):
            with self.assertRaises(ValueError):
                managed.prepare(*args, **(self.options | override), layered=True)
        with self.assertRaises(PermissionError):
            managed.prepare(*args, **(self.options | dict(consent=False)), layered=True)
        self.assertFalse(managed.folder_for(args[0]).exists())
        managed.prepare(*args, **self.options, layered=True)
        host = runners.executable(args[0])
        stamp = stock.approval_path(host)
        stamp.write_text(json.dumps(stock._policy(host, target)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "different approval"):
            stock.authorize(host, target, consent=True, layered=True)
        self.assertFalse(stock.approved(host, target, layered=True))
        extra = host.parent / "plugins/vehicle_runtime.asi"
        extra.write_bytes(payload("diagnostic"))
        with self.assertRaisesRegex(ValueError, "exact verified"):
            stock.verify(host, target, layered=True)
        extra.unlink()
        (host.parent / "vise_core.dll").write_bytes(payload(Path(player.ASSET).stem + "vise_core.dll"))
        with self.assertRaisesRegex(ValueError, "exact verified"):
            stock.verify(host, target, layered=True)

    def test_foreign_path_and_malformed_selection_fail_closed(self):
        target = "vodka-0.9.0"
        first, second = (self.original(target, suffix) for suffix in ("-one", "-two"))
        for bad in (1, "false", None):
            with self.assertRaises(ValueError):
                managed.prepare(*first, **self.options, layered=bad)
        managed.prepare(*first, **self.options, layered=True)
        managed.prepare(*second, **self.options, layered=True)
        host = runners.executable(second[0])
        stamp = stock.approval_path(host)
        stamp.write_bytes(stock.approval_path(runners.executable(first[0])).read_bytes())
        self.assertFalse(stock.approved(host, target, layered=True))
        root = runners.directory(second[0])
        data = load(root / "runner.json")
        for changed in ({"originalVfs": False}, {"layeredVfs": "false"}):
            with self.assertRaisesRegex(ValueError, "mode"):
                managed.check_binding(root, data | changed)

    def test_offline_cache_separation_and_pinned_fetch(self):
        archive = self.offline / player.LAYERED_ASSET
        original = player.fetch(self.options["progress"], self.options["cancelled"])
        data = archive.read_bytes()
        archive.unlink()
        self.network.side_effect = None
        for bad in (data[:-1], data + b"x", bytes(len(data))):
            response = io.BytesIO(bad)
            response.url = player.LAYERED_URL
            self.network.return_value = response
            with self.assertRaises(ValueError):
                player.fetch(self.options["progress"], self.options["cancelled"], layered=True)
            self.assertFalse((player.cache_base(layered=True) / player.LAYERED_ASSET).exists())
        response = io.BytesIO(data)
        response.url = player.LAYERED_URL
        self.network.return_value = response
        cached = player.fetch(self.options["progress"], self.options["cancelled"], layered=True)
        self.network.assert_called_with(player.LAYERED_URL, timeout=30)
        self.network.side_effect = AssertionError
        self.assertNotEqual(cached.parent, original.parent)
        self.assertEqual(player.digest(original), player.PIN)
        self.assertEqual(player.fetch(self.options["progress"], self.options["cancelled"], layered=True), cached)
        with self.assertRaisesRegex(ValueError, "verification"):
            player.extract(original, self.root / "wrong", layered=True)
        with patch.dict(stock.FORGE_0910, {"vise_core.dll": "0"*64}):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                player.extract(cached, self.root / "corrupt", layered=True)

    def test_pinned_archive_also_requires_the_release_inventory(self):
        for problem in ("plugins/vehicle_runtime.asi", "manifest.json", "unknown.txt"):
            archive = self.offline / player.LAYERED_ASSET
            bad = self.root / (Path(problem).stem + ".zip")
            with zipfile.ZipFile(archive) as source, zipfile.ZipFile(bad, "x") as z:
                for name in source.namelist():
                    data = source.read(name)
                    if problem == "manifest.json" and name.endswith("/manifest.json"):
                        data = json.dumps(dict(json.loads(data), source="0" * 40)).encode()
                    z.writestr(name, data)
                if problem != "manifest.json":
                    z.writestr(archive.stem + "/" + problem, b"unexpected")
            with patch.object(player, "LAYERED_PIN", player.digest(bad)), self.assertRaises(ValueError):
                player.extract(bad, self.root / "bad-player", layered=True)
            self.assertFalse((self.root / "bad-player").exists())

    def test_selecting_original_recovers_without_overwriting_corrupt_runtime_or_approval(self):
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            with self.subTest(target=target):
                key, source, pin = self.original(target, "-repair")
                managed.prepare(key, source, pin, layered=True, **self.options)
                host = runners.executable(key)
                approval = stock.approval_path(host)
                self.assertEqual(runners.add(source), key)
                old = approval.read_bytes()
                plugin = host.parent / "plugins/vise-vfs.asi"
                plugin.write_bytes(b"modified")
                new = runners.add(source)
                self.assertNotEqual(new, key)
                self.assertEqual(runners.add(source), new)
                self.assertEqual(runners.executable(new), source)
                with self.assertRaises(PermissionError):
                    managed.prepare(new, source, pin, layered=True, **dict(self.options, consent=False))
                managed.prepare(new, source, pin, layered=True, **self.options)
                self.assertEqual(runners.add(source), new)
                self.assertEqual(plugin.read_bytes(), b"modified")
                self.assertEqual(approval.read_bytes(), old)
                self.assertNotEqual(approval, stock.approval_path(runners.executable(new)))
                self.assertEqual(player.digest(source), pin)

    def test_new_release_gets_an_independent_secondary(self):
        key, source, pin = self.original("vodka-0.9.0", "-version")
        managed.prepare(key, source, pin, **self.options)
        old = runners.add_alternate(key)
        with patch.object(player, "LAYERED_PIN", "0" * 64):
            new = runners.add_alternate(key)
            self.assertNotEqual(old, new)
            self.assertEqual(new, runners.add_alternate(key))
            with self.assertRaisesRegex(ValueError, "different Vise Forge version"):
                managed.prepare(old, source, pin, layered=True, **self.options)
        self.assertEqual(old, runners.add_alternate(key))
        self.assertTrue(stock.approved(runners.executable(key), "vodka-0.9.0"))
