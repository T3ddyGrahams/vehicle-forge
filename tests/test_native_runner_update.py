# SPDX-License-Identifier: GPL-3.0-only
"""In-place mod updates with non-runnable PE fixtures and local inventory records."""
import os
import unittest
from unittest.mock import patch

from tests import test_mod_service as fixtures, test_runner_contract as portable
from vehicle_runtime import (managed_player, mod_target, mod_transaction, player, runner_adapters,
                             runner_release, runner_update, runners)
from vehicle_runtime.core import load, save


class NativeRunnerUpdate(unittest.TestCase):
    original = fixtures.NativeModService.original
    reviewed_original = fixtures.NativeModService.reviewed_original
    plan = fixtures.NativeModService.plan
    apply = fixtures.NativeModService.apply
    ready = fixtures.NativeModService.ready

    def setUp(self):
        fixtures.NativeModService.setUp(self)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("never run a probe")))
        self.enterContext(patch.dict(os.environ, LARP_MODS_DIR=""))
        self.enterContext(patch.object(runner_release, "_open", side_effect=AssertionError("offline test")))
        self.publisher = self.enterContext(patch.object(
            runner_release, "_official", side_effect=runner_release._NoChecksum("no published checksum")))
        self.addCleanup(self.network.assert_not_called)

    def installed(self, family=fixtures.VODKA):
        if family == "portable":
            self.host = self.root / "Future runner" / "Next Engine.EXE"
            shaders = self.host.parent / "shader-replace"
            shaders.mkdir(parents=True)
            (shaders / "sample.dxil").write_bytes(b"fixture")
            self.host.write_bytes(portable.image(portable.signals()))
            self.family, self.original_sha = runner_release.inspect_selected(self.host, cancelled=lambda: False)
            self.key = runners.add(self.host)
            self.base = runners.directory(self.key)
            self.mods = self.host.parent / "mods"
            self.entry = self.mods / player.MOD_ENTRY
            self.vfs = self.mods / "VehicleForge/runtime/plugins/vise-vfs.asi"
            self.pair = mod_target.pairing(self.host, self.family)
        else:
            self.plan(family)
        self.ready()
        self.record = self.base / "runner.json"
        self.config = self.base / "multi-host.json"
        self.active = self.home / "active-runner.json"
        save(self.active, dict(profile=self.key, target=self.family))
        self.vehicle = self.base / "Installed/example/sentinel"
        self.vehicle.parent.mkdir(parents=True, exist_ok=True)
        self.vehicle.write_bytes(b"vehicle library")
        self.proof = mod_target._approval(self.pair)
        self.files = [self.active, self.record, self.config, self.vehicle, self.proof, self.entry,
                      self.vfs, self.mods / mod_transaction.MARK, self.archive]
        self.before = self.snapshot()

    def snapshot(self):
        return {p: (p.stat().st_ino, p.read_bytes()) for p in self.files}

    def upgrade(self, family=None, revision=b"update"):
        family = family or self.family.partition("-")[0]
        self.host.write_bytes(portable.image(runner_adapters.ADAPTERS[family].markers, attached=revision))
        return player.digest(self.host)

    def inspect(self):
        return runner_update.inspect_change(self.key, lambda: False)

    def test_native_update_is_only_an_offer_for_the_same_approved_location(self):
        for family in (fixtures.VODKA, fixtures.LMB):
            with self.subTest(family=family):
                self.installed(family)
                self.assertIsNone(self.inspect())
                sha = self.upgrade()
                self.assertEqual(runner_update.changed_source(self.key), self.host)
                self.assertEqual(self.inspect(), (self.host, sha))
                target = managed_player.identify(self.host, sha)
                self.assertEqual(runner_adapters.release(target)["source"], runner_adapters.UNVERIFIED)
                pair = mod_target.pairing(self.host, target)
                self.assertEqual(pair["mods"], str(self.mods))
                self.assertFalse(mod_target.approved(pair))
                self.assertTrue(mod_target.approved(self.pair))
                self.assertIsNone(runner_update.candidate(self.key, load(self.record)))
                self.assertEqual(self.snapshot(), self.before)
                self.assertEqual(self.inspect(), (self.host, sha))
                self.assertEqual(self.snapshot(), self.before)

    def test_portable_loader_can_update_without_published_digest(self):
        self.installed("portable")
        self.assertIsNone(self.inspect())
        self.host.write_bytes(portable.image(portable.signals(), attached=b"later release"))
        sha = player.digest(self.host)
        self.assertEqual(self.inspect(), (self.host, sha))
        target = managed_player.identify(self.host, sha)
        self.assertTrue(runner_adapters.portable(target))
        self.assertFalse(mod_target.approved(mod_target.pairing(self.host, target)))
        self.assertEqual(self.snapshot(), self.before)

    def test_missing_inventory_cannot_adopt_changed_files_for_an_unchanged_program(self):
        self.installed("portable")
        receipt = runner_adapters._receipt(self.original_sha)
        receipt.unlink()
        (self.host.parent / "shader-replace/sample.dxil").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.inspect()
        self.assertFalse(receipt.exists())
        self.assertEqual(self.snapshot(), self.before)

    def test_selecting_the_same_folder_cannot_authorize_changed_companions_after_receipt_loss(self):
        self.installed("portable")
        runner_adapters._receipt(self.original_sha).unlink()
        (self.host.parent / "shader-replace/sample.dxil").write_bytes(b"changed")
        target, _ = runner_release.inspect_selected(self.host, cancelled=lambda: False)
        changed = mod_target.pairing(self.host, target)
        self.assertNotEqual(changed["runtime"], self.pair["runtime"])
        with self.assertRaisesRegex(ValueError, "original inventory"):
            self.apply(reviewed=changed, repair=True)
        self.assertFalse(mod_target.approved(changed))
        self.assertEqual(self.snapshot(), self.before)

    def test_moved_program_never_probes_a_sibling_or_a_hint(self):
        self.installed()
        moved = self.host.rename(self.host.with_name("another.exe"))
        save(self.base / "pending-mod-location.json", dict(origin=str(self.host), path=str(moved)))
        with patch.object(runner_release, "inspect_selected") as check:
            self.assertIsNone(self.inspect())
            self.assertIsNone(runner_update.changed_source(self.key))
            check.assert_not_called()
        self.assertEqual(self.snapshot(), self.before)

    def test_different_family_and_publisher_mismatch_are_not_updates(self):
        self.installed()
        self.upgrade("tequila")
        with self.assertRaises(ValueError):
            self.inspect()
        self.upgrade()
        self.publisher.side_effect = ValueError("published checksum differs")
        with self.assertRaisesRegex(ValueError, "checksum differs"):
            self.inspect()
        self.assertEqual(self.snapshot(), self.before)

    def test_same_host_changed_companion_cannot_replace_the_inventory(self):
        self.installed()
        (self.host.parent / "shader-replace/sample.dxil").write_bytes(b"tampered")
        self.assertEqual(runner_update.changed_source(self.key), self.host)
        with self.assertRaises(ValueError):
            self.inspect()
        self.publisher.assert_not_called()
        self.assertEqual(self.snapshot(), self.before)

    def test_unrelated_modes_and_path_replacements_are_not_adopted(self):
        self.installed()
        self.upgrade()
        original = load(self.record)
        with patch.object(runner_release, "inspect_selected") as check:
            for field in ("managedSourceSha256", "requiredLayered", "originalVfs", "alternateOf",
                          "sourceBuild", "managedOnly"):
                with self.subTest(field=field):
                    save(self.record, dict(original, **{field: True}))
                    self.assertIsNone(self.inspect())
            renamed = self.host.with_name("other.exe")
            renamed.write_bytes(self.host.read_bytes())
            for override in (dict(mods=str(self.mods.parent)), dict(executable=str(renamed))):
                save(self.record, original | override)
                with self.assertRaises(ValueError):
                    self.inspect()
            save(self.record, original)
            save(self.config, dict(load(self.config), mods=str(self.mods.parent)))
            with self.assertRaises(ValueError):
                self.inspect()
            check.assert_not_called()
        self.assertEqual(self.vehicle.read_bytes(), b"vehicle library")

    def test_missing_old_authorization_or_changed_mod_requires_review(self):
        self.installed()
        self.upgrade()
        previous = load(self.proof)
        with patch.object(runner_release, "inspect_selected") as check:
            save(self.proof, {})
            with self.assertRaises(ValueError):
                self.inspect()
            save(self.proof, previous)
            self.vfs.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                self.inspect()
            check.assert_not_called()

    def test_profile_settings_changed_during_verification_are_never_overwritten(self):
        self.installed()
        self.upgrade()
        verify = runner_release.inspect_selected
        changed = dict(load(self.config), root=str(self.root / "other session"))

        def reconfigured(*args, **kwargs):
            result = verify(*args, **kwargs)
            save(self.config, changed)
            return result
        with patch.object(runner_release, "inspect_selected", side_effect=reconfigured), self.assertRaises(ValueError):
            self.inspect()
        self.assertEqual(load(self.config), changed)
        self.assertEqual(self.record.read_bytes(), self.before[self.record][1])
        self.assertEqual(self.vehicle.read_bytes(), b"vehicle library")

    def test_another_loader_search_root_with_a_conflict_is_never_adopted(self):
        self.installed(fixtures.LMB)
        self.upgrade()
        other = self.host.parent / "mods" / player.MOD_ENTRY
        other.parent.mkdir()
        other.write_bytes(b"other integration")
        with self.assertRaisesRegex(ValueError, "Another Vehicle Forge"):
            self.inspect()
        self.assertEqual(other.read_bytes(), b"other integration")
        self.assertEqual(self.snapshot(), self.before)

    def test_cancellation_and_late_changes_remain_non_mutating(self):
        self.installed()
        self.upgrade()
        with self.assertRaises(InterruptedError):
            runner_update.inspect_change(self.key, lambda: True)
        verify = runner_release.inspect_selected
        with patch.object(runner_release, "inspect_selected", wraps=verify) as check:
            with self.assertRaises(InterruptedError):
                runner_update.inspect_change(self.key, lambda: check.called)
        self.assertEqual(self.snapshot(), self.before)

        def changed(*args, **kwargs):
            result = verify(*args, **kwargs)
            self.upgrade(revision=b"changed again")
            return result
        with patch.object(runner_release, "inspect_selected", side_effect=changed), self.assertRaises(ValueError):
            self.inspect()
        self.assertEqual(self.snapshot(), self.before)
