import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project import load, save
from vehicle_runtime import launcher_link as link, runner_storage, runners, reference_host


class LauncherLink(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        for context in (patch("vehicle_runtime.platform_support.IS_WINDOWS", True),
                        patch.object(runners, "HOME", self.root / "Forge"),
                        patch.dict(os.environ, {"APPDATA": str(self.root)}),
                        patch.object(runner_storage, "identity", return_value="vodka-test")):
            context.start()
            self.addCleanup(context.stop)
        self.stock = self.root / "stock.exe"
        self.host = self.root / "prepared.exe"
        self.stock.touch()
        self.host.touch()
        self.key = runners.add(self.host)
        self.base = runners.directory(self.key)
        self.game = self.root / "game"
        self.game.mkdir()
        self.title = self.game / "title.exe"
        self.title.touch()
        save(self.base / "multi-host.json", dict(arguments=["run",str(self.title)],
             sharedGameSource=str(self.game), archiveOverlay="startup-v1"))
        link.remember_installation(self.key, self.stock)
        self.path = self.root / "launcher-config.json"
        for folder in ("cache", "data", "shader-replace"):
            (self.root / folder).mkdir()
        save(self.path, {"paths": dict(larpExe=str(self.stock),gameDir=str(self.game),
              dataDir=str(self.root/"data"),cacheDir=str(self.root/"cache")), "custom": True})

    def managed(self, target):
        from vehicle_runtime.stock_player import PINS, SCOPE
        info = dict(original_vfs=True, abi=0, sha256=PINS[target][0], error="", profile_id=target,
                    path=str(self.host), original_path=str(self.stock))
        save(self.base/"multi-host.json", dict(transport=SCOPE, root=str(self.base),
             sharedGameSource=str(self.game), privateArchive=str(self.base/"packs.rpf")))
        self.enterContext(patch.object(runners, "inspect", return_value=info))
        self.enterContext(patch.object(runners, "target_conflict", return_value=None))
        return info

    def test_forge_shortcut_binds_the_runtime_and_rejects_stale_links(self):
        from vehicle_runtime.stock_player import LAYERED_SCOPE, LEGACY_LAYERED_SCOPE
        info = self.managed("vodka-0.9.0")
        _, classic = link.managed_binding(self.key)
        info["layered_vfs"] = True
        cfg = self.base / "multi-host.json"
        save(cfg, dict(load(cfg), transport=LAYERED_SCOPE))
        _, current = link.managed_binding(self.key)
        self.assertNotEqual(classic, current)
        with patch.object(reference_host, "launch_prepared") as launch:
            with self.assertRaisesRegex(ValueError, "different installation"):
                link.managed_play(self.key, classic)
            launch.assert_not_called()
            link.managed_play(self.key, current)
            launch.assert_called_once_with(self.key, wait=True)
        save(cfg, dict(load(cfg), transport=LEGACY_LAYERED_SCOPE))
        with self.assertRaises(ValueError):
            link.managed_binding(self.key)

    def test_shortcut_rechecks_profile_and_reloads_live_settings(self):
        info = self.managed("vodka-0.9.0")
        _, binding = link.managed_binding(self.key)
        original = self.path.read_bytes()
        with patch.object(reference_host, "launch_prepared", return_value=0) as launch:
            self.assertEqual(link.managed_play(self.key, binding), 0)
            launch.assert_called_once_with(self.key, wait=True)
            info["original_path"] += ".moved"
            with self.assertRaisesRegex(ValueError, "different installation"):
                link.managed_play(self.key, binding)
            info.update(abi=1)
            with self.assertRaisesRegex(ValueError, "original runner"):
                link.managed_play(self.key, binding)
            launch.assert_called_once()
        self.assertEqual(self.path.read_bytes(), original)

    @unittest.skipUnless(os.name == "nt", "Windows shell integration")
    def test_managed_shortcuts_verified_by_windows_without_reconfiguring_play(self):
        original = self.path.read_bytes()
        dest = self.root/"München (Test) & Files"
        dest.mkdir()
        original_host = self.root/"unmodified"/"vodka.exe"
        original_host.parent.mkdir()
        original_host.touch()
        player = self.root/"private"/"Player"/"vodka.exe"
        with patch.object(link,"stock_path",return_value=original_host), \
                patch.object(runners,"executable",return_value=player), \
                patch.object(link, "build_entry", side_effect=AssertionError("compiler called")):
            for target in ("vodka-0.9.0", "lmb-0.8.1"):
                self.managed(target)
                with self.assertRaisesRegex(ValueError,"outside"):
                    link.save_play_shortcut(self.key, self.game)
                file = link.save_play_shortcut(self.key, dest)
                self.assertEqual(file.suffix, ".lnk")
                self.assertGreater(file.stat().st_size, 0)
                data = file.read_bytes()
                with self.assertRaisesRegex(ValueError, "already exists"):
                    link.save_play_shortcut(self.key, dest)
                self.assertEqual(file.read_bytes(), data)
        self.assertEqual(len(list(dest.iterdir())), 2)
        self.assertEqual(self.path.read_bytes(), original)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_lmb_background_probes_return_without_dialog(self):
        import subprocess
        exe = self.root / "larp.exe"
        link.build_entry(self.key, exe)
        for args in (["nv-profile"], ["nv-profile", "--help"], ["nv-profile", "--exe", "larp.exe"],
                     ["cpu-variant"], ["nvprofile"], ["--version"]):
            self.assertEqual(subprocess.run([str(exe), *args], timeout=4).returncode, 1)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_real_helper_passes_live_environment_and_arguments(self):
        import subprocess
        import shutil
        studio = self.root / "studio"
        studio.mkdir()
        (studio / "project.py").touch()
        for name in ("launcher_play.py","launch_site.py"):
            shutil.copyfile(link.ROOT/"studio"/name, studio/name)
        # This fixture has no real user profile or installed player.
        (studio / "runtime_terms.py").write_text(
            "import os\ndef require_accepted():\n"
            "    os.environ['FIXTURE_CHECKED'] = 'yes'\n")
        runtime = studio / "vehicle_runtime"
        runtime.mkdir()
        (runtime / "__init__.py").touch()
        (runtime / "launcher_link.py").write_text(
            "import json, os\ndef play(*args):\n"
            "    assert os.environ.get('FIXTURE_CHECKED') == 'yes'\n"
            "    with open('seen.json', 'w') as f: json.dump([*args, os.environ['LARP_VSYNC']], f)\n"
            "    return 0\n")
        exe = self.root / "helper.exe"
        with patch.object(link, "ROOT", self.root):
            link.build_entry(self.key, exe)
        for value in ("0", "1"):
            args = ["--config", str(self.root / "driver settings" / "lmb.toml"), "--"]
            if value == "1":
                args.append("-skipToIIS")
            subprocess.run([str(exe), "run", str(self.title), "--execute", *args],
                           env=dict(os.environ, LARP_VSYNC=value), timeout=8, check=True)
            self.assertEqual(load(self.root / "seen.json"), [self.key, str(self.title), *args, value])

    def test_live_launcher_arguments_are_profile_bound(self):
        cfg = self.root / "lmb.toml"
        cfg.touch()
        (self.root / "logs").mkdir()
        args = ("--config", str(cfg), "--progress-file", str(self.root / "logs/prewarm-progress.json"),
                "--card-budget", "2048", "--", "-skipToIIS")
        self.assertEqual(link.checked_options(args, self.root), args)
        for invalid in [args, ("--console", "bad"), ("--config", str(self.stock)),
                        ("--", "--execute"), ("--stream-budget", "-1")]:
            with self.assertRaises(ValueError):
                link.checked_options(invalid)
        with self.assertRaises(ValueError):
            link.checked_options(("--progress-file", str(cfg)), self.root)

    def test_upgrade_existing_lmb_pair_once(self):
        with patch.object(runners, "require"), patch.object(link, "build_entry",
                side_effect=lambda key, path: path.write_bytes(b"old")):
            target = link.standalone(self.key)
        record = target.with_suffix(".json")
        data = load(record)
        del data["version"]
        save(record, data)
        linked = target.parent / "LMB/bin/larp.exe"
        linked.parent.mkdir(parents=True)
        linked.write_bytes(b"unknown")
        with patch.object(runners, "require"), patch.object(link, "build_entry",
                side_effect=lambda key, path: path.write_bytes(b"new")) as build:
            with self.assertRaises(ValueError):
                link.standalone(self.key)
            self.assertEqual(linked.read_bytes(), b"unknown")
            linked.write_bytes(b"old")
            link.standalone(self.key)
            link.standalone(self.key)
            build.assert_called_once()
            self.assertEqual(linked.read_bytes(), b"new")
            self.assertEqual(link.original(target), self.stock)

    def test_persistent_play_revalidates_current_profile_and_title(self):
        old = self.path.read_bytes()
        reviewed = link.candidate(self.key)
        self.assertTrue(reviewed)
        with patch.object(runners,"require",return_value=self.base), patch.object(reference_host,"idle"), \
                patch.object(link,"build_entry",side_effect=lambda key,path:path.write_bytes(b"play")), \
                patch.object(runners,"inspect",return_value={}), patch.object(runners,"target_conflict",return_value=""), \
                patch.object(reference_host,"launch_prepared",return_value=0) as start:
            link.connect(self.key, reviewed)
            target = link.entry(self.key)
            self.assertEqual((target.parent/("launcher-"+reviewed+".json")).read_bytes(), old)
            self.assertTrue(load(self.path)["custom"])
            self.assertEqual(Path(load(self.path)["paths"]["shaderReplace"]), self.root/"shader-replace")
            self.assertEqual(link.original(target), self.stock)
            self.assertIsNone(link.candidate(self.key))
            self.assertEqual(link.play(self.key, self.title), 0)
            start.assert_called_once_with(self.key, wait=True, options=())
            for console in ("series-s", "series-x"):
                args = ("--console", console, "--stream-budget", "512", "--")
                link.play(self.key, self.title, *args)
                start.assert_called_with(self.key, wait=True, options=args)
            with self.assertRaises(ValueError):
                link.play(self.key, self.host)
            target.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                link.play(self.key, self.title)
            self.assertEqual(start.call_count, 3)

    def test_changed_launcher_settings_cancel_link(self):
        approved = link.candidate(self.key)
        self.path.write_bytes(self.path.read_bytes()+b" ")
        with patch.object(runners,"require"), patch.object(reference_host,"idle"), self.assertRaises(ValueError):
            link.connect(self.key, approved)
        self.assertEqual(load(self.path)["paths"]["larpExe"],str(self.stock))

    def test_lmb_protects_native_lock_and_preserves_other_runners(self):
        env = {"LARP_TUPDATE_JOB_TRACE":"1","LARP_RECOMP_SYNC":"1"}
        previous = env.copy()
        runner_storage.startup_options("vodka-0.9.0", env)
        runner_storage.startup_options("pascalvodka-0.9.10", env)
        self.assertEqual(env, previous)
        runner_storage.startup_options("lmb-0.8.1", env)
        self.assertEqual(env, {"LARP_TTAS_SPINFIX":"0", "LARP_RECOMP_SYNC":"0"})

    def test_portable_lmb_input_is_verified_without_settings(self):
        from unittest.mock import patch
        stock = self.root/"larp.exe"
        stock.with_name("SDL3.dll").write_bytes(b"unknown")
        env = {}
        runner_storage.lmb_input_library(stock, env)
        self.assertEqual(env, {})
        with patch.object(runner_storage, "digest", return_value="66844f10251cc1c10619ed5d8e4e3224f564900ee6d69ba87d63de782addae40"):
            runner_storage.lmb_input_library(stock, env)
            self.assertEqual(env, {"LARP_SDL_PATH":str(self.root)})

    def test_lmb_profile_keeps_its_own_storage(self):
        stock = self.root/"bin/larp.exe"
        stock.parent.mkdir()
        stock.touch()
        cfg = self.root/"lmb.toml"
        cfg.write_text("[meta]\ngame_dir = '"+str(self.game)+"'\ncache_dir = '"+str(self.root/"cache")+"'\n")
        _, cache, data, settings = runner_storage.lmb_storage(stock,self.game)
        self.assertEqual((cache,data),(self.root/"cache",self.root/"data"))
        self.assertEqual(settings["lmbConfig"],str(cfg))
        with self.assertRaises(ValueError):
            runner_storage.lmb_storage(stock,self.root)

    def test_legacy_lmb_game_hint_is_a_cross_check_not_a_launch_target(self):
        stock = self.root/"bin/larp.exe"
        stock.parent.mkdir()
        stock.touch()
        settings = self.root/"lmb.toml"
        cache = f"cache_dir = '{self.root / 'cache'}'\n"
        settings.write_text("[meta]\n" + cache)
        read = runner_storage.lmb_storage
        self.assertIsNone(read(stock, self.game))
        with self.assertRaisesRegex(ValueError, "Runner setup"):
            read(stock, None, private=True)
        hint = self.root/"game-dir.txt"
        hint.write_text(str(self.title) + "\n", encoding="utf-8-sig")
        self.assertEqual(read(stock, self.game)[0], stock)
        hint.write_text(str(self.root))
        with self.assertRaisesRegex(ValueError, "same original game"):
            read(stock, self.game, private=True)
        settings.write_text(f"[meta]\ngame_dir = '{self.title}'\n" + cache)
        self.assertEqual(read(stock, self.game, private=True)[0], stock)
        for text in ("[meta]\ngame_dir = 'relative'", "[meta]\ngame_dir = 3",
                     "meta = 42", "overrides = []", "[broken", f"[meta]\ngame_dir = '{self.root}'"):
            with self.subTest(text=text):
                settings.write_text(text)
                with self.assertRaisesRegex(ValueError, "Runner setup|launcher settings"):
                    read(stock, self.game, private=True)

    def test_lmb_profile_is_separate_pinned_and_repeatable(self):
        stock = self.root / "bin/larp.exe"
        stock.parent.mkdir()
        stock.write_bytes(b"stock")
        pins = {}
        for name in link.LMB_FILES:
            path = self.root / name
            path.write_bytes(name.encode())
            pins[name] = link.digest(path)
        with patch.object(runner_storage, "identity", return_value="lmb-0.8.1"), \
                patch.object(link, "LMB_FILES", pins), patch.object(link, "lmb_graphics"), \
                patch.object(runners, "require", return_value=self.base), \
                patch.object(link, "build_entry", side_effect=lambda key,p:p.write_bytes(b"play")):
            link.remember_installation(self.key, stock)
            launcher = link.lmb_launcher(self.key, create=True)
            self.assertEqual(launcher.read_bytes(), b"larp-launcher.exe")
            self.assertEqual(stock.read_bytes(), b"stock")
            self.assertEqual(launcher, link.lmb_launcher(self.key, create=True))
            self.assertEqual((launcher.parent/"game-dir.txt").read_text(), str(self.title))
            (launcher.parent/"bin/larp.exe").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                link.lmb_launcher(self.key, create=True)
            self.assertEqual((launcher.parent/"bin/larp.exe").read_bytes(), b"changed")
            (launcher.parent/"larp-launcher.exe").write_bytes(b"unverified")
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                link.verify_lmb_files(launcher.parent)
            (self.root/"launcher-manifest.json").touch()
            with self.assertRaisesRegex(ValueError, "signed"):
                link.lmb_launcher(self.key)
    def test_lmb_idle_excludes_only_checked_play_parent(self):
        token = reference_host.play_helper.set(123)
        try:
            with patch.object(reference_host.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                    patch.object(reference_host.subprocess, "check_output", return_value=b'"larp.exe","456"') as tasks:
                parent = b'"larp.exe","123","Console","1","12,300 K"\r\n'
                tasks.return_value = parent
                reference_host.idle({"process":"larp.exe"})
                other = b'"LARP.EXE","1234","Console","1","200 K"\r\n'
                with patch("time.sleep"):
                    tasks.side_effect = [parent + other, parent]
                    reference_host.idle({"process":"larp.exe"})
                    tasks.side_effect = None
                    tasks.return_value = parent + other
                    with self.assertRaisesRegex(ValueError, "Close"):
                        reference_host.idle({"process":"larp.exe"})
                tasks.return_value = b'"vodka.exe","123"'
                with self.assertRaises(ValueError):
                    reference_host.idle({"process":"vodka.exe"})
        finally:
            reference_host.play_helper.reset(token)

    def test_upstream_requires_complete_reviewed_bundle(self):
        from vehicle_runtime.local_pairing import UPSTREAM_097, reviewed_profiles
        from vehicle_runtime.compatibility import COMPONENTS
        pair = dict(COMPONENTS, **UPSTREAM_097)
        self.assertTrue(reviewed_profiles(pair))
        self.assertFalse(reviewed_profiles(dict(COMPONENTS, **{"vise_core.dll": pair["vise_core.dll"]})))
        self.assertFalse(reviewed_profiles(UPSTREAM_097))
        for name in UPSTREAM_097:
            self.assertFalse(reviewed_profiles(dict(pair, **{name: COMPONENTS[name]})))

    def test_stale_identity_rejected_before_publication(self):
        from vehicle_runtime import library
        from identity_text import labels
        item = dict(modelId="sample", labelVersion=1,
                    identity=dict(name="First", manufacturer="", modelName="First"))
        item["localization"] = {f"{k:08x}": v for k,v in labels("sample",item["identity"]).items()}
        library.verified_labels(item)
        item["identity"].update(name="Updated", modelName="Updated")
        with self.assertRaisesRegex(ValueError, "Recompile"):
            library.verified_labels(item)
