# SPDX-License-Identifier: GPL-3.0-only
"""Find exactly one mod destination without starting a runner or writing to search roots."""
import os
import unittest
from unittest.mock import patch

from tests import test_runner_contract as fixtures
from vehicle_runtime import mod_target, player, runner_adapters, runner_contract, stock_player


class ModLocations(unittest.TestCase):
    inspect = fixtures.PortableRunner.inspect

    def setUp(self):
        fixtures.PortableRunner.setUp(self)
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "Local")}, clear=True))
        self.enterContext(patch.object(mod_target, "HOME", self.root / "Local/VehicleForge"))
        self.enterContext(patch.object(player, "MOD_PIN", "0" * 64))
        self.mods = self.path.parent / "mods"

    def test_nested_fork_preserves_unrelated_plugins_and_detects_conflicts(self):
        self.path.write_bytes(fixtures.image(fixtures.signals() + (b"FUTURE_HOMEOLDER_FUTURE_HOME",)))
        target, _ = self.inspect()
        self.assertEqual(runner_adapters.release(target)["source"], runner_adapters.UNVERIFIED)
        self.assertTrue(mod_target.loader_supported(self.path, target))
        extra = self.root / "Additional plugins"
        os.environ["FUTURE_MODS_DIR"] = str(extra)
        other = (extra, self.path.parent.parent / "mods", self.root / "Local/FUTURE/mods",
                 self.root / "Local/OLDERFUTURE/mods")
        self.assertEqual(mod_target.locations(self.path, target), (self.mods, *other))
        for location in other:
            location.mkdir(parents=True)
            (location / "unrelated.asi").write_bytes(b"untouched")
        pair = mod_target.pairing(self.path, target)
        self.assertEqual(pair["mods"], str(self.mods))
        self.assertFalse(mod_target.approved(pair))
        for folder in other:
            with self.subTest(path=folder):
                conflict = folder / "ViSe_Core.DLL"
                conflict.write_bytes(b"existing")
                with self.assertRaisesRegex(ValueError, "Another Vehicle Forge"):
                    mod_target.pairing(self.path, target)
                self.assertEqual(conflict.read_bytes(), b"existing")
                self.assertEqual((folder / "unrelated.asi").read_bytes(), b"untouched")
                conflict.unlink()
        self.assertFalse(self.mods.exists())

    def test_override_precedence_aliases_and_duplicate_destination(self):
        self.path.write_bytes(fixtures.image(fixtures.signals(b"SUSPECT") + (b"SUSPECT_HOMEVICTORY_SUSPECT_HOME",)))
        target, _ = self.inspect()
        current, previous = self.root / "Current", self.root / "Legacy"
        os.environ.update(SUSPECT_MODS_DIR=str(self.mods), VICTORY_SUSPECT_HOME=str(previous),
                          LARP_MODS_DIR="irrelevant")
        base = (self.mods, self.path.parent.parent / "mods")
        self.assertEqual(mod_target.locations(self.path, target), (*base, previous / "mods"))
        os.environ["SUSPECT_HOME"] = str(current)
        self.assertEqual(mod_target.locations(self.path, target), (*base, current / "mods"))
        self.assertEqual(mod_target.resolve(self.path, target), self.mods)
        self.assertFalse(current.exists() or previous.exists() or self.mods.exists())

    def test_shader_only_and_uncertain_mod_paths_stay_managed(self):
        markers = fixtures.signals()[:-1] + (b"FUTURE_SHADER_REPLACE", b"OTHER_FUTURE_MODS_DIR")
        self.path.write_bytes(fixtures.image(markers, attached=b"FUTURE_MODS_DIR"))
        target, _ = self.inspect()
        self.assertEqual(runner_contract.contract(self.path), ("portable", "FUTURE"))
        self.assertFalse(mod_target.loader_supported(self.path, target))
        self.assertEqual(mod_target.locations(self.path, target), ())
        with self.assertRaisesRegex(ValueError, "managed"):
            mod_target.resolve(self.path, target)
        self.assertFalse(stock_player.installation_issue(self.path, target))
        for other in ("unknown", "darner-stock-" + "0" * 64):
            self.assertFalse(mod_target.loader_supported(self.path, other))

    def test_packed_options_and_conflicting_provider_in_the_launcher_folder(self):
        self.path.write_bytes(fixtures.image(fixtures.signals()[:-2] + (b"FUTURE_NO_MODSFUTURE_MODS_DIR",)))
        target, _ = self.inspect()
        self.assertTrue(mod_target.loader_supported(self.path, target))
        existing = self.path.parent.parent / "mods" / player.MOD_ENTRY
        existing.parent.mkdir()
        existing.write_bytes(b"foreign")
        with self.assertRaisesRegex(ValueError, "Another Vehicle Forge"):
            mod_target.resolve(self.path, target)
        self.assertEqual(existing.read_bytes(), b"foreign")
        self.assertFalse(self.mods.exists())

    def test_no_remote_or_ambiguous_search_locations(self):
        self.path.write_bytes(fixtures.image(fixtures.signals() + (b"FUTURE_HOME",)))
        target, _ = self.inspect()
        for name in ("FUTURE_MODS_DIR", "FUTURE_HOME", "LOCALAPPDATA"):
            for value in ("relative", "//server/share/remote", str(self.root / ".." / "outside")):
                with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}):
                    with self.assertRaisesRegex(ValueError, name):
                        mod_target.locations(self.path, target)
        self.assertFalse(self.mods.exists())

    def test_preflight_cannot_bypass_runtime_integrity_or_runner_updates(self):
        target, _ = self.inspect()
        self.path = self.path.rename(self.path.with_name("New name.exe"))
        self.assertEqual(mod_target.resolve(self.path, target), self.mods)
        (self.path.parent / "shader-replace/compiled.dxil").write_bytes(b"changed")
        self.assertTrue(mod_target.loader_supported(self.path, target))
        with self.assertRaisesRegex(ValueError, "runtime files changed"):
            mod_target.pairing(self.path, target)
        self.path.write_bytes(fixtures.image(fixtures.signals()[:-1] + (b"FUTURE_SHADER_REPLACE",)))
        self.assertFalse(mod_target.loader_supported(self.path, target))
        self.assertFalse(self.mods.exists())
