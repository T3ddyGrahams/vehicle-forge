"""Estimates are keyed to the selected transport. They never prepare a volume."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import main  # bootstrap Studio module paths
import runner_space as space


class SpaceDisplay(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_mod_has_no_archive_and_reports_the_compiler_reserve_separately(self):
        row = dict(native_offer={"mods": str(self.home/"mods")}, prepare_original=True)
        with patch.object(space.player, "MOD_FOOTPRINT", 19*1024**2), \
                patch.object(space.game_environment, "destination_for", side_effect=AssertionError):
            self.assertEqual(space.method(row), "Mods folder")
            msg = space.mod_space(row, details=True)
            self.assertIn("19.0 MiB", msg)
            self.assertIn(space.size(38*1024**2), msg)
            self.assertIn("No copy of packs.rpf", msg)
            self.assertIn("Available", msg)
            self.assertIn("reused", space.mod_space(dict(row, native_mod=True)))
        self.assertFalse((self.home/"mods").exists())

    def test_fallback_uses_measured_archive_and_resume_state(self):
        root = self.home/"game"
        root.mkdir()
        (root/"packs.rpf").write_bytes(b"x"*8192)
        dest = self.home/"other"
        row = dict(prepare_original=True)
        def msg():
            return space.managed_space(self.home,"test",str(root),row)
        self.assertEqual(space.method(row),"Separate player")
        with patch.object(space.game_environment, "destination_for",return_value=dest):
            self.assertIn(space.size(8192),msg())
            with patch.object(space.archive_stage,"remaining",return_value=4096):
                self.assertIn(space.size(4096),msg())
                self.assertIn("Remaining",msg())
            with patch.object(space.archive_stage,"remaining",return_value=0):
                self.assertIn("reuse",msg())
            self.assertFalse(dest.exists())
            dest.mkdir()
            (dest/"packs.rpf").write_bytes(b"separate")
            self.assertIn("reuse",msg())
            self.assertEqual((dest/"packs.rpf").read_bytes(),b"separate")
            self.assertIn("reused",space.managed_space(self.home,"test",str(root),row,bound=True))
        self.assertIn("Resume",space.archive_prompt(root/"game.exe",dest,4096,9000,row))
        self.assertIn("reuse",space.archive_prompt(root/"game.exe",dest,0,9000,row))

    def test_installed_profile_and_bundled_runtime_do_not_advertise_downloads(self):
        with patch.object(space.player,"LAYERED_URL",""):
            self.assertIn("bundled",space.runtime_source(True)[1])
            self.assertNotIn("download",space.runtime_source(True)[1])
        self.assertEqual(space.method({"original_vfs":True}),"Separate player")
        self.assertTrue(space.is_mod({"native_bound":True,"native_repair":True}))
        self.assertFalse(space.is_mod({"native_unavailable":"No loader."}))
