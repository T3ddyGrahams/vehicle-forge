import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vehicle_runtime import darner
from vehicle_runtime.core import digest


class DarnerAdapter(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.stock = self.root / "Altered \u00dc folder" / "darner.exe"
        self.stock.parent.mkdir()
        self.stock.write_bytes(b"fixture, never executed")
        self.local = self.root / "Local"
        self.env = {"LOCALAPPDATA": str(self.local)}
        self.game = self.root / "Private game \u684c" / "game_scarlett_master.exe"
        self.session = self.root / "Private session"
        self.private = dict(self.env, LARP_DATA_DIR=str(self.session / "data"),
                            LARP_CACHE_DIR=str(self.session / "cache"))

    def test_missing_config_and_adjacent_game(self):
        home = self.local / "darner"
        data = home / "data"
        result = darner.paths(self.stock, self.env)
        self.assertEqual(result, dict(game=None, settings=data / "7952987A/settings.ini",
                                      data=data, cache=home / "cache-next",
                                      pipelines=home / "cache-next/pipelines"))
        title = self.stock.with_name(darner.GAME)
        title.touch()
        self.game.parent.mkdir()
        self.game.touch()
        self.env["DARNER_GAME_DIR"] = str(self.game.parent)
        self.assertEqual(darner.paths(self.stock, self.env)["game"], title)
        self.assertFalse(self.local.exists())

    def test_portable_game_and_path_with_spaces(self):
        portable = self.stock.parent / "Game files \u00e4"
        portable.mkdir()
        title = portable / darner.GAME
        title.touch()
        with patch.dict("os.environ", dict(self.env, DARNER_GAME_DIR='"Game files \u00e4"'), clear=True):
            self.assertEqual(darner.paths(self.stock)["game"], title)
        self.assertEqual(darner.arguments(self.game), ["run", str(self.game), "--execute"])
        self.assertFalse(self.game.exists())  # Created only when the shared view opens.
        for invalid in (self.stock, Path(darner.GAME), self.root / ".." / darner.GAME):
            with self.assertRaises(ValueError):
                darner.arguments(invalid)

    def test_f1_overrides_settings_and_environment_precedence(self):
        picks = self.local / "darner/folders.txt"
        picks.parent.mkdir(parents=True)
        home = self.root / "Darn\u00e9r"
        cache = self.root / "Shader cache"
        pipelines = self.stock.parent / "Pipelines \u00e4"
        content = (f"# DARNER_HOME=ignored\nDARNER_HOME=old\n DARNER_HOME = {home}\n"
                   f"DARNER_CACHE_DIR={cache}\nMOVE_HOME_FROM=old\nMOVE_CACHE_FROM=previous\n")
        picks.write_text(content, encoding="utf-8")
        settings = home / "data/7952987A/settings.ini"
        settings.parent.mkdir(parents=True)
        settings.write_text(f'[layer]\npipeline_cache_dir=A\npipeline_cache_dir="{pipelines.name}" ; F1\n',
                            encoding="utf-16")
        chosen = darner.paths(self.stock, dict(self.env, DARNER_HOME="stale", DARNER_HOME_PICKED="1"))
        self.assertEqual(chosen["settings"], settings)
        self.assertEqual(chosen["cache"], cache)
        self.assertEqual(chosen["pipelines"], pipelines)
        env = dict(self.env, DARNER_HOME=str(self.root), DARNER_DATA_DIR=str(self.root / "my data"),
                   DARNER_CACHE_DIR="cache", DARNER_PIPELINE_CACHE_DIR=str(self.root / "explicit"))
        result = darner.paths(self.stock, env)
        self.assertEqual(result["data"], self.root / "my data")
        self.assertEqual(result["cache"], self.stock.parent / "cache")
        self.assertEqual(result["pipelines"], self.root / "explicit")
        self.assertEqual(picks.read_text(encoding="utf-8"), content)
        self.assertFalse(cache.exists())

    def test_invalid_or_default_overrides_do_not_probe_remote_files(self):
        settings = self.local / "darner/data/7952987A/settings.ini"
        settings.parent.mkdir(parents=True)
        for value in (b"default # fallback", b"\\\\server\\share", b"bad\xffvalue"):
            settings.write_bytes(b"[graphics]\npipeline_cache_dir = " + value)
            env = dict(self.env, DARNER_GAME_DIR=r"\\server\share", DARNER_HOME=r"\\?\C:\temp")
            result = darner.paths(self.stock, env)
            self.assertIsNone(result["game"])
            self.assertEqual(result["pipelines"], result["cache"] / "pipelines")
        with self.assertRaisesRegex(ValueError, "local application data"):
            darner.paths(self.stock, dict(LOCALAPPDATA=r"\\server\share"))
        settings.write_bytes(b"x" * (4 * 1024**2 + 1))
        with self.assertRaisesRegex(ValueError, "configuration"):
            darner.paths(self.stock, self.env)

    def test_private_paths_no_moves_or_foreign_programs(self):
        env = dict(self.private, DARNER_ENGINE="classic", DARNER_NO_MODS="0",
                   DARNER_HOME=str(self.stock.parent), DARNER_HOME_PICKED="1",
                   DARNER_CACHE_DIR_PICKED="1", DARNER_DATA_DIR_PICKED="1",
                   DARNER_DATA_DIR=str(self.root / "original"), DARNER_CONSOLE="series-s",
                   DARNER_MODS_DIR="foreign", Darner_Fsr_Path="foreign", DARNER_HOST_NAME="foreign",
                   DARNER_MFG_UNLOCKER_DLL="foreign", DARNER_NATIVE_RAW_BY="foreign",
                   DARNER_LOG_FILE="foreign", DARNER_PIPELINE_CACHE_DIR="foreign", OTHER="unchanged")
        darner.environment(self.stock, self.game, env)
        self.assertEqual(env["DARNER_ENGINE"], "native")
        self.assertEqual(env["DARNER_GAME_DIR"], str(self.game.parent))
        self.assertEqual(env["DARNER_DATA_DIR"], env["LARP_DATA_DIR"])
        self.assertEqual(env["DARNER_CACHE_DIR"], env["LARP_CACHE_DIR"])
        self.assertEqual(Path(env["DARNER_PIPELINE_CACHE_DIR"]), self.session / "cache/pipelines")
        self.assertEqual(Path(env["DARNER_HOME"]), self.session / "darner")
        self.assertEqual(env["DARNER_NO_MODS"], "1")
        self.assertEqual(env["DARNER_UPDATE_CHECK"], "0")
        self.assertEqual(env["DARNER_CONSOLE"], "series-s")
        self.assertEqual(env["LOCALAPPDATA"], str(self.local))
        self.assertEqual(env["OTHER"], "unchanged")
        self.assertFalse(any(k.endswith("_PICKED") for k in env))
        self.assertNotIn("foreign", env.values())
        self.assertFalse(self.session.exists())
        self.assertEqual(self.stock.read_bytes(), b"fixture, never executed")

    def test_reject_unsafe_session_before_environment_changes(self):
        for unsafe in (self.stock.parent, self.game.parent / "data", self.session / "cache", Path("relative")):
            env = dict(self.private, LARP_DATA_DIR=str(unsafe))
            before = env.copy()
            with self.assertRaises(ValueError):
                darner.environment(self.stock, self.game, env)
            self.assertEqual(env, before)
        alien = self.session / "darner/amd-fidelityfx/unknown.DLL"
        alien.parent.mkdir(parents=True)
        alien.touch()
        with self.assertRaisesRegex(ValueError, "Unexpected program"):
            darner.environment(self.stock, self.game, self.private)
        self.assertTrue(alien.exists())


    def profile(self):
        source = self.local / "darner/data/7952987A"
        target = self.session / "data/7952987A"
        for root in (source, target):
            (root / "storage/settings/vise_addons").mkdir(parents=True)
            (root / "storage/settings/vise_addons/index.json").write_bytes(
                b"foreign provider" if root == source else b"Forge provider")
        (source / "storage/cloudpers").mkdir()
        (source / "storage/settings/settings.xml").write_bytes(b"<game/>")
        (source / "saves/player/v35").mkdir(parents=True)
        (source / "saves/player/v35/0").write_bytes(b"slot bytes")
        (source / "saves/player/v35/manifest").write_bytes(b"manifest")
        darner.environment(self.stock, self.game, self.private)
        user_env = patch.dict("os.environ", self.env, clear=True)
        user_env.start()
        self.addCleanup(user_env.stop)
        return source, target

    def test_seed_pair_preserves_provider_filters_code_and_respects_private_edits(self):
        source, target = self.profile()
        (source / "storage/stray.DLL").write_bytes(b"untrusted")
        (source / "saves/player/code").write_bytes(b"MZ\x90\0")
        (source / "saves/player/other.asi").write_bytes(b"untrusted")
        (source / "profiles.txt").write_text("other player")
        (source / "menu_style.ini").write_text("DARNER_MODS_DIR = malicious")
        (source / "settings.ini").write_text(
            "[picture]\nresolution=1920x1080\npipeline_cache_dir=elsewhere\n"
            "aspect_ratio=21:9\nscaling_mode=1/2\nframe_warp_reach=1.5\u00b0\n"
            "DARNER_HOME=malicious\nDARNER_HOST_NAME=evil.exe\nmovie=../unsafe\n", encoding="utf-8")
        self.assertTrue(darner.seed_profile(self.stock, self.private))
        for rel in ("saves/player/v35/0", "saves/player/v35/manifest", "storage/settings/settings.xml"):
            self.assertEqual(digest(source / rel), digest(target / rel))
            self.assertFalse((source / rel).samefile(target / rel))
        self.assertTrue((target / "storage/cloudpers").is_dir())
        for rel in ("storage/stray.DLL", "saves/player/code", "saves/player/other.asi",
                    "profiles.txt", "menu_style.ini"):
            self.assertFalse((target / rel).exists())
        self.assertEqual((target / "storage/settings/vise_addons/index.json").read_bytes(), b"Forge provider")
        self.assertEqual((target / "settings.ini").read_text(encoding="utf-8"),
                         "resolution = 1920x1080\naspect_ratio = 21:9\nscaling_mode = 1/2\nframe_warp_reach = 1.5\u00b0\n")
        (target / "saves/player/v35/0").write_bytes(b"private progress")
        (target / "settings.ini").write_text("resolution = default\n")
        self.assertFalse(darner.seed_profile(self.stock, self.private))
        self.assertEqual((target / "settings.ini").read_text(), "resolution = default\n")
        self.assertEqual((target / "saves/player/v35/0").read_bytes(), b"private progress")
        self.assertEqual((source / "saves/player/v35/0").read_bytes(), b"slot bytes")
        self.assertFalse((self.session / "cache").exists())

    def test_incomplete_or_conflicting_pair_is_never_merged(self):
        source, target = self.profile()
        src = source / "storage/settings/settings.xml"
        dst = target / "storage/settings/settings.xml"
        src.unlink()
        self.assertFalse(darner.seed_profile(self.stock, self.private))
        self.assertFalse((target / "saves").exists())
        src.write_bytes(b"source")
        dst.write_bytes(b"conflict")
        self.assertFalse(darner.seed_profile(self.stock, self.private))
        self.assertFalse((target / "saves").exists())
        self.assertEqual(dst.read_bytes(), b"conflict")
        dst.write_bytes(b"source")  # An interrupted storage prefix can resume safely.
        self.assertTrue(darner.seed_profile(self.stock, self.private))
        self.assertEqual((target / "saves/player/v35/0").read_bytes(), b"slot bytes")

    def test_reject_linked_saves_and_cache_overlap(self):
        source, target = self.profile()
        with self.assertRaisesRegex(ValueError, "original data"):
            darner.seed_profile(self.stock, dict(self.private, LARP_CACHE_DIR=str(source)))
        try:
            (source / "saves/second").hardlink_to(source / "saves/player/v35/0")
        except OSError:
            self.skipTest("Test volume does not support hard links")
        with self.assertRaisesRegex(ValueError, "links"):
            darner.seed_profile(self.stock, self.private)
        self.assertFalse((target / "saves").exists())

    def test_pair_publish_rolls_back_without_removing_provider(self):
        source, target = self.profile()
        rename = Path.rename

        def fail_final(path, dest):
            if dest == target / "saves":
                raise OSError("interrupted publication")
            return rename(path, dest)

        with patch.object(Path, "rename", fail_final), self.assertRaisesRegex(OSError, "interrupted"):
            darner.seed_profile(self.stock, self.private)
        self.assertFalse((target / "saves").exists())
        self.assertFalse((target / "storage/settings/settings.xml").exists())
        self.assertFalse((target / "storage/cloudpers").exists())
        self.assertEqual((target / "storage/settings/vise_addons/index.json").read_bytes(), b"Forge provider")
        self.assertTrue((source / "storage/settings/settings.xml").exists())
        self.assertTrue(darner.seed_profile(self.stock, self.private))

    def test_source_changes_during_copy_and_overlapping_paths_are_rejected(self):
        source, target = self.profile()
        copy_file = darner.copy_verified

        def changed(before, after):
            copy_file(before, after)
            if before.name == "manifest":
                before.write_bytes(b"updated")

        with patch.object(darner, "copy_verified", changed), self.assertRaisesRegex(ValueError, "changed"):
            darner.seed_profile(self.stock, self.private)
        self.assertFalse((target / "saves").exists())
        self.assertFalse((target / "storage/settings/settings.xml").exists())
        unsafe = dict(self.private, LARP_DATA_DIR=str(source.parent))
        with self.assertRaisesRegex(ValueError, "original data"):
            darner.seed_profile(self.stock, unsafe)
        with self.assertRaisesRegex(ValueError, "private game"):
            darner.environment(self.stock, self.stock.with_name(darner.GAME), self.private)


if __name__ == "__main__":
    unittest.main()
