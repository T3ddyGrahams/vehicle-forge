"""In-place runner updates using synthetic Windows headers and offline components."""
import unittest
from unittest.mock import patch

import test_layered_player as fixtures
from vehicle_runtime import (managed_player as managed, player, reference_host, runner_adapters,
                             runner_release, runner_update,
                             runners, stock_player as stock)
from vehicle_runtime.core import load, save


class RunnerUpdate(unittest.TestCase):
    original = fixtures.LayeredPlayer.original

    def setUp(self):
        fixtures.LayeredPlayer.setUp(self)
        self.old = "vodka-0.9.0"
        self.key, self.source, self.sha = self.original(self.old, " Überprüfung")
        managed.prepare(self.key, self.source, self.sha, **self.options, layered=True)
        self.base = runners.directory(self.key)
        self.record = self.base / "runner.json"
        self.config = self.base / "multi-host.json"
        self.host = runners.executable(self.key)
        self.proof = stock.approval_path(self.host)
        self.active = runners.HOME / "active-runner.json"
        save(self.active, dict(profile=self.key, target=self.old, other="keep"))
        self.files = [self.host, self.record, self.proof, self.active]
        self.prior = self.contents()
        self.new = fixtures.payload("future") + b"\0".join(runner_adapters.ADAPTERS["vodka"].markers)
        self.source.write_bytes(self.new)
        self.fingerprint = player.digest(self.source)
        self.target = runner_release.verify(self.source, "vodka", self.fingerprint, consent=True,
                                            independent=self.fingerprint, version="1.0.0")
        self.kwargs = dict(consent=True, progress=lambda _: None, cancelled=lambda: False)
        self.addCleanup(self.network.assert_not_called)

    def contents(self):
        return {p: p.read_bytes() for p in self.files}

    def update(self, **overrides):
        runner_update.apply(self.key, self.source, self.fingerprint, **(self.kwargs | overrides))

    def test_local_trust_is_explicit_and_never_carried_over_to_a_different_host(self):
        runner_adapters._receipt(self.fingerprint).unlink()
        runner_release.verify(self.source, "vodka", self.fingerprint, consent=True, version="1.0.0")
        with self.assertRaises(PermissionError):
            self.update(consent=False)
        self.assertNotIn("localTrust", load(self.record))
        self.update()
        self.assertEqual(load(self.record)["localTrust"], self.fingerprint)
        self.assertTrue(runners.inspect(self.key, display=True)["trusted_local"])
        self.assertEqual(runner_adapters.release(self.target)["source"], runner_adapters.UNVERIFIED)
        self.source.write_bytes(self.new + b" other")
        self.fingerprint = player.digest(self.source)
        runner_release.verify(self.source, "vodka", self.fingerprint, independent=self.fingerprint, consent=True)
        self.assertNotEqual(load(self.record)["localTrust"], self.fingerprint)
        self.update()
        self.assertNotIn("localTrust", load(self.record))

    def test_same_profile_offline_and_explicit_target(self):
        paths = [self.base / "Installed" / "vehicle" / "vehicle.zft",
                 self.base.parent / "session" / "data" / "save.dat",
                 self.base.parent / "session" / "cache" / "shaders",
                 self.base.parent / "session" / "lmb.toml",
                 self.root / "Projects" / "project.json"]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"keep")
        (self.host.parent / "mods").mkdir()
        receipt = self.host.parent / "forge-layer.json"
        save(receipt, {})
        paths.extend([receipt, self.source])
        unchanged = {path: (path.stat().st_ino, path.read_bytes()) for path in paths}
        self.assertEqual(runner_update.candidate(self.key, load(self.record)), (self.source, self.fingerprint))
        self.assertEqual(runners.add(self.source), self.key)
        managed.prepare(self.key, self.source, self.fingerprint, **self.options, layered=True)
        self.assertEqual(runners.active(), self.key)
        self.assertEqual(load(self.active), dict(profile=self.key, target=self.target, other="keep"))
        self.assertEqual(runners.executable(self.key), self.host)
        self.assertEqual(self.host.read_bytes(), self.new)
        self.assertEqual(managed.check_binding(self.base, load(self.record)), self.target)
        self.assertTrue(stock.approved(self.host, self.target, layered=True))
        self.assertFalse(stock.approved(self.host, self.old, layered=True))
        self.assertIsNone(runner_update.candidate(self.key, load(self.record)))
        self.assertEqual(unchanged, {path: (path.stat().st_ino, path.read_bytes()) for path in paths})
        old, = self.host.parent.parent.glob("previous-*/Player/vodka.exe")
        self.assertEqual(old.read_bytes(), self.prior[self.host])
        self.assertEqual(next(self.base.glob("runner.previous-*.json")).read_bytes(), self.prior[self.record])
        self.assertEqual(next(self.proof.parent.glob("*.previous-*.json")).read_bytes(), self.prior[self.proof])

    def test_earlier_inspection_cannot_shadow_migrated_library(self):
        inspection = "a" * 24
        root = runners.directory(inspection)
        root.mkdir(parents=True, exist_ok=True)
        save(root / "runner.json", dict(version=1, executable=str(self.source)))
        with patch.object(runners, "profiles", return_value=[inspection, self.key]):
            self.assertEqual(runners.add(self.source), self.key)
            self.update()
            self.assertEqual(runners.add(self.source), self.key)
            self.assertEqual(runners.active(), self.key)

    def test_existing_session_revalidated_without_restaging(self):
        save(self.config, {"process": self.host.name, "lastBody": "retained"})
        config = self.config.read_bytes()
        save(self.active, dict(profile="other", target=self.old))
        with patch.object(reference_host, "snapshot_current", return_value=False) as validate, \
                patch.object(reference_host, "stage") as stage:
            self.update()
        validate.assert_called_once_with(self.key)
        stage.assert_not_called()
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(load(self.active), dict(profile="other", target=self.old))

    def test_unknown_changed_or_incomplete_sources_and_modes(self):
        data = load(self.record)
        for override in (dict(layeredVfs=False), dict(originalVfs=False), dict(alternateOf="other"),
                         dict(executable=str(self.source)), dict(managedSourceSha256="0" * 64)):
            self.assertIsNone(runner_update.candidate(self.key, data | override))
        with patch.object(managed, "identify", side_effect=[self.old, "other-stock"]):
            self.assertIsNone(runner_update.candidate(self.key, data))
        self.source.write_bytes(fixtures.payload("unknown"))
        self.assertIsNone(runner_update.candidate(self.key, data))
        self.source.write_bytes(self.new)
        (self.source.parent / "shader-replace/sample.dxil").write_bytes(b"changed")
        self.assertIsNone(runner_update.candidate(self.key, data))
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.contents(), self.prior)

    def test_requires_intact_old_player_and_approval(self):
        for path in [self.proof, self.host, self.host.parent / "vise_core.dll"]:
            old = path.read_bytes()
            path.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                self.update()
            self.assertEqual(path.read_bytes(), b"modified")
            path.write_bytes(old)
        with self.assertRaises(PermissionError):
            self.update(consent=False)
        self.assertEqual(self.contents(), self.prior)

    def test_late_source_change_rejected_under_lock(self):
        materialize = stock.materialize

        def changed(*args, **kwargs):
            materialize(*args, **kwargs)
            self.source.write_bytes(fixtures.payload("changed again"))

        with patch.object(stock, "materialize", side_effect=changed), self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.contents(), self.prior)

    def test_rollback_after_reauthorization_or_catalog_failure(self):
        authorize = stock.authorize

        def interrupted(*args, **kwargs):
            authorize(*args, **kwargs)
            raise InterruptedError("cancelled after approval")

        with patch.object(stock, "authorize", side_effect=interrupted), self.assertRaises(InterruptedError):
            self.update()
        self.assertEqual(self.contents(), self.prior)
        save(self.config, {"process": self.host.name})
        with patch.object(reference_host, "snapshot_current", side_effect=ValueError("missing package")), \
                self.assertRaisesRegex(ValueError, "missing package"):
            self.update()
        self.assertEqual(self.contents(), self.prior)
        self.assertTrue(stock.approved(self.host, self.old, layered=True))
        self.assertEqual(load(self.config), {"process": self.host.name})
        with patch.object(reference_host, "snapshot_current", return_value=True):
            self.update()
        self.assertTrue(stock.approved(self.host, self.target, layered=True))

    def test_corrupt_layer_and_missing_installations_block_update(self):
        mods = self.host.parent / "mods"
        mods.mkdir()
        (mods / "third-party.dll").write_bytes(b"foreign")
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.contents(), self.prior)
        self.assertEqual((mods / "third-party.dll").read_bytes(), b"foreign")
        (mods / "third-party.dll").unlink()
        save(self.host.parent / "forge-layer.json", {})
        save(self.base / "catalog.json", [{"model": "not-installed"}])
        with self.assertRaisesRegex(ValueError, "missing|Missing"):
            self.update()
        self.assertTrue(mods.is_dir())
        self.assertEqual(self.contents(), self.prior)

    def test_user_switch_during_validation_does_not_overwrite_new_selection(self):
        save(self.config, {"process": self.host.name})

        def switch(key):
            save(self.active, dict(profile="other", target="different"))
            return True

        with patch.object(reference_host, "snapshot_current", side_effect=switch), \
                self.assertRaisesRegex(ValueError, "selected profile changed"):
            self.update()
        self.assertEqual(self.contents(), self.prior | {self.active: self.active.read_bytes()})
        self.assertEqual(load(self.active), dict(profile="other", target="different"))

    def test_late_cancellation_and_interrupted_selection_restore_all_records(self):
        def cancel_after_binding():
            return load(self.record)["managedSourceSha256"] == self.fingerprint

        with self.assertRaises(InterruptedError):
            self.update(cancelled=cancel_after_binding)
        self.assertEqual(self.contents(), self.prior)

        def stop_after_replace(path, value):
            save(path, value)
            if path == self.active:
                raise InterruptedError("interrupted during selection")

        with patch.object(runner_update, "save", side_effect=stop_after_replace), \
                self.assertRaisesRegex(InterruptedError, "selection"):
            self.update()
        self.assertEqual(self.contents(), self.prior)

    def test_darner_native_layer_reused_by_newer_compatible_release(self):
        path = self.root / "Darner ü" / "darner.exe"
        path.parent.mkdir()

        def release(version):
            path.write_bytes(fixtures.payload(version) + b"\0".join(runner_adapters.ADAPTERS["darner"].markers))
            sha = player.digest(path)
            target = runner_release.verify(path, "darner", sha, consent=True, independent=sha, version=version)
            return sha, target

        old, before = release("2027.01.01.01")
        key = runners.add(path)
        managed.prepare(key, path, old, **self.options, layered=True)
        host = runners.executable(key)
        native = host.parent / "native"
        (native / "mods").mkdir()
        receipt = native / "forge-layer.json"
        save(receipt, {})
        cache = native / "render.pack"
        cache.write_bytes(b"pack")
        cache_id = cache.stat().st_ino
        (native / "render.pack.from").write_bytes(runner_adapters._TITLE + b" nvidia-32 5 4")
        (native / "render.more.pack").write_bytes(b"stale")
        (native / "render.more.pack.from").write_bytes(runner_adapters._TITLE + b" nvidia-32 5 7")
        contents = receipt.read_bytes(), receipt.stat().st_ino
        new, after = release("2027.01.02.01")
        self.assertEqual(runners.add(path), key)
        self.assertTrue(runners.inspect(key, display=True)["runner_update"])
        managed.prepare(key, path, new, **self.options, layered=True)
        self.assertEqual((receipt.read_bytes(), receipt.stat().st_ino), contents)
        self.assertEqual(cache.stat().st_ino, cache_id)
        self.assertFalse((native / "render.more.pack").exists())
        self.assertFalse((host.parent / "mods").exists())
        self.assertEqual(runners.inspect(key)["profile_id"], after)
        self.assertFalse(stock.approved(host, before, layered=True))
        self.assertTrue(stock.approved(host, after, layered=True))

    def test_automatic_future_update_reuses_profile_without_published_digest(self):
        self.source.write_bytes(fixtures.payload("next") + b"\0".join(runner_adapters.ADAPTERS["vodka"].markers))
        new_sha = player.digest(self.source)
        marker = self.base / "Installed" / "vehicle" / "vehicle.zft"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_bytes(b"keep")
        self.assertEqual(runner_update.changed_source(self.key), self.source)
        self.assertEqual(runner_update.inspect_change(self.key, lambda:False), (self.source, new_sha))
        self.assertEqual(self.prior, self.contents())
        self.assertEqual(runners.add(self.source), self.key)
        target = managed.identify(self.source, new_sha)
        self.assertEqual(runner_adapters.release(target)["source"], runner_adapters.UNVERIFIED)
        managed.prepare(self.key, self.source, new_sha, **self.options, layered=True)
        self.assertEqual(runners.active(), self.key)
        self.assertEqual(load(self.active)["target"], target)
        self.assertEqual(marker.read_bytes(), b"keep")
        self.assertTrue(stock.approved(self.host, target, layered=True))
        self.assertIsNone(runner_update.changed_source(self.key))
        self.assertEqual(next(self.host.parent.parent.glob("previous-*/Player/vodka.exe")).read_bytes(),
                         self.prior[self.host])

    def test_corrupt_or_cancelled_automatic_update_keeps_previous_profile(self):
        self.source.write_bytes(fixtures.payload("invalid"))
        with self.assertRaises(InterruptedError):
            runner_update.inspect_change(self.key, lambda:True)
        with self.assertRaises(ValueError):
            runner_update.inspect_change(self.key, lambda:False)
        self.assertEqual(self.prior, self.contents())
