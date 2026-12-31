"""Synthetic stock, player, VISE and portable storage fixtures. No runner is executed."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from project import load, save
from vehicle_runtime import (launcher_link, library, managed_player as managed, player, player_component,
                             runner_dependencies, runner_selection, runner_storage, runners, source_player)


def pe(suffix):
    header = bytearray(80)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    header[64:70] = b"PE\0\0d\x86"
    return bytes(header) + suffix.encode()


def snapshot(folder):
    return {p.relative_to(folder): (player.digest(p), p.stat().st_mtime_ns)
            for p in folder.rglob("*") if p.is_file()}


class ManagedPlayer(unittest.TestCase):
    def setUp(self):
        # Exercise the synthetic Windows contract on either CI host. The platform
        # rejection path has independent tests in test_runner_platform/build_preflight.
        self.enterContext(patch("vehicle_runtime.platform_support.IS_WINDOWS", True))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = self.root / "Local/VehicleForge"
        home.mkdir(parents=True)
        self.offline = self.root / "Offline"
        self.offline.mkdir()
        bundle = self.offline / player.ASSET
        payload = {name: pe(name) for name in (*player.UPSTREAM_097, *player.NOTICES)}
        with zipfile.ZipFile(bundle, "x") as z:
            for name, data in payload.items():
                z.writestr(player.ASSET[:-4] + "/" + name, data)
        pair = {name: sha256(payload[name]).hexdigest() for name in player.UPSTREAM_097}
        spec = dict(shaderFiles=[], agilityFiles={}, agilityPackage="fixture")
        for p in (patch.dict(os.environ, LOCALAPPDATA=str(home.parent), APPDATA=str(self.root)),
                  patch.object(runners, "HOME", home), patch.object(library, "HOME", home),
                  patch.object(player, "OFFLINE", self.offline),
                  patch.object(player, "PIN", player.digest(bundle)),
                  patch.object(player, "SIZE", bundle.stat().st_size),
                  patch.dict(player.UPSTREAM_097, pair),
                  patch.dict(player.HOSTS, {}, clear=True), patch.dict(managed.HOSTS, {}),
                  patch.dict(managed.INVENTORIES, {}),
                  patch.object(managed, "requirements", return_value=spec),
                  patch.object(source_player, "requirements", return_value=spec),
                  patch.object(player, "requirements", return_value=spec),
                  patch.object(runner_dependencies, "requirements", return_value=spec),
                  patch("vehicle_runtime.reference_host.idle"),
                  patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network"))):
            p.start()
            self.addCleanup(p.stop)

    def inputs(self, target="vodka-0.9.0"):
        lmb = target.startswith("lmb-")
        root = self.root / target
        folder = root / "bin" if lmb else root
        folder.mkdir(parents=True)
        revision, binary, _ = managed.RUNNER_PROFILES[target]
        stock = folder / (binary + ".exe")
        stock.write_bytes(pe(target))
        kind = ("LARP More Better stock" if lmb else "Vodka 0.9.0 stock", 0)
        managed.HOSTS[player.digest(stock)] = kind
        if lmb:
            alt = folder / "larp-znver5.exe"
            alt.write_bytes(pe("Zen"))
            managed.HOSTS[player.digest(alt)] = kind
        else:
            (folder / ".vodka-install.lock").touch()
        (folder / "plugins").mkdir()
        (folder / "plugins/own.asi").write_bytes(b"keep")
        host = pe("private " + target)
        player.HOSTS[sha256(host).hexdigest()] = target
        manifest = json.dumps(dict(schema=1, revision=revision, agilityPackage="fixture",
                                   shaderSha256={})).encode()
        managed.INVENTORIES[target] = sha256(manifest).hexdigest()
        with zipfile.ZipFile(managed.archive(target), "x") as z:
            z.writestr(stock.name, host)
            z.writestr(managed.MANIFEST, manifest)
        self.key = runners.add(stock)
        self.stock = stock
        self.sha = player.digest(stock)
        self.base = runners.directory(self.key)
        return root

    def prepare(self, **kw):
        options = dict(consent=True, progress=lambda _: None, cancelled=lambda: False)
        managed.prepare(self.key, self.stock, self.sha, **(options | kw))
        return runners.executable(self.key)

    def test_original_player_respects_clean_launch_and_isolates_provider_paths(self):
        from vehicle_runtime.stock_player import launch_environment
        for key in ("VISE_DISABLE_BOOTSTRAP", "VISE_XINPUT_NO_BOOTSTRAP", "LARP_NO_MODS"):
            with self.assertRaisesRegex(ValueError, "Clean Launch"):
                launch_environment({key: "1"})
        inherited = dict(VISE_NOTIFY_ONLY="1", VISE_STARTUP_RESOURCES="stale",
                         VISE_FORGE_SESSION_RESOURCES="foreign", VISE_FORGE_TRACE_METADATA="1",
                         VEHICLE_FORGE_STARTUP_ARCHIVE="wrong", LARP_MODS_DIR="foreign",
                         LARP_PIPELINE_CACHE_DIR="stale", LARP_HDR_AUTO="1", LARP_UNFOCUSED_FPS="30")
        self.assertEqual(launch_environment(inherited), {"LARP_HDR_AUTO": "1", "LARP_UNFOCUSED_FPS": "30"})

    def original_candidate(self):
        from vehicle_runtime import stock_player
        source = self.inputs()
        folder = source / "shader-replace"
        folder.mkdir()
        (folder / "test.dxil").write_bytes(b"sample")
        target = "vodka-0.9.0"
        inputs = stock_player._runtime(self.stock, target)
        spec = dict(shaderFiles=[], agilityFiles={}, agilityPackage="fixture")
        for p in (patch.dict(stock_player.PINS, {target: (self.sha, stock_player._fingerprint(inputs))}),
                  patch.object(stock_player, "requirements", return_value=spec)):
            p.start()
            self.addCleanup(p.stop)
        return source

    def test_source_preflight_can_hash_runtime_without_studio_or_site_packages(self):
        import subprocess
        import sys
        self.original_candidate()
        code = ("import sys, pathlib; sys.path.insert(0,sys.argv[1]); "
                "from tools.check_runner_readiness import stock_player; "
                "files=stock_player._runtime(pathlib.Path(sys.argv[2]), 'vodka-0.9.0'); "
                "print(stock_player._fingerprint(files))")
        from vehicle_runtime import stock_player
        actual = subprocess.check_output([sys.executable, "-B", "-I", "-S", "-c", code,
                                          str(Path(__file__).resolve().parents[1]), str(self.stock)], text=True)
        self.assertEqual(actual.strip(), stock_player.PINS["vodka-0.9.0"][1])

    def test_preflight_separates_original_vfs_from_abi_and_runtime_changes(self):
        from tools.check_runner_readiness import check_executable
        source = self.original_candidate()
        status = check_executable(self.stock, "vodka-0.9.0")
        self.assertEqual(status["startupAbi"], 0)
        self.assertIn("startup-v1", status["missing"])
        self.assertTrue(status["originalVfs"] and status["requiresGameHardlinks"])
        self.assertEqual(status["preparation"], "original-vfs")
        self.assertFalse(status["needsPrivateHost"])
        (source / "shader-replace/test.dxil").write_bytes(b"changed")
        self.assertFalse(check_executable(self.stock, "vodka-0.9.0")["originalVfs"])

    def test_original_vfs_separate_consent_and_no_abi_or_source_build(self):
        from vehicle_runtime import stock_player
        source = self.original_candidate()
        before = snapshot(source)
        row = runners.inspect(self.key, display=True)
        self.assertTrue(row["prepare_original"])
        self.assertFalse(runners.supports_startup(row))
        with self.assertRaises(PermissionError):
            self.prepare(original_vfs=True, consent=False)
        with patch.object(managed, "unpack", side_effect=AssertionError("unexpected player package")):
            host = self.prepare(original_vfs=True)
        self.assertNotEqual(self.stock, host)
        self.assertEqual(self.stock.read_bytes(), host.read_bytes())
        self.assertEqual(before, snapshot(source))
        self.assertFalse((host.parent / "plugins/own.asi").exists())
        self.assertIsNone(player.approval(host, self.sha))
        self.assertTrue(stock_player.approved(host, "vodka-0.9.0"))
        self.assertFalse(stock_player.approved(self.stock, "vodka-0.9.0"))
        self.assertEqual(runners.add(self.stock), self.key)
        row = runners.inspect(self.key, display=True)
        self.assertEqual((row["abi"], row["pairing_status"]), (0, "verified"))
        self.assertTrue(runners.supports_startup(row))
        self.assertFalse(row["startup_archive_overlay"])
        with self.assertRaisesRegex(ValueError, "No modded game environment"):
            runners.require(self.key)
        (host.parent / "plugins/unexpected.asi").write_bytes(pe("extra"))
        with self.assertRaisesRegex(ValueError, "exact official"):
            runners.inspect(self.key)

    def test_changed_original_files_reject_new_pair(self):
        self.original_candidate()
        (self.stock.parent / "shader-replace/test.dxil").write_bytes(b"different")
        self.assertFalse(runners.inspect(self.key, display=True)["prepare_original"])
        with self.assertRaisesRegex(ValueError, "runtime files changed"):
            self.prepare(original_vfs=True)
        self.assertEqual(runners.executable(self.key), self.stock)

    def test_original_vfs_rejects_different_scope_and_local_runtime_change(self):
        from vehicle_runtime import stock_player
        self.original_candidate()
        host = self.prepare(original_vfs=True)
        approval = stock_player.approval_path(host)
        record = load(approval)
        save(approval, dict(record, startupAbi=1))
        with self.assertRaisesRegex(ValueError, "pairing"):
            runners.inspect(self.key)
        save(approval, record)
        (host.parent / "shader-replace/test.dxil").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "runtime files changed"):
            runners.inspect(self.key)

    def test_existing_stock_profiles_become_private_and_reselect_without_duplicates(self):
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            with self.subTest(target=target):
                source = self.inputs(target)
                before = snapshot(source)
                self.assertEqual(runner_selection.folder_candidates(source)[0], [self.stock])
                row = runners.inspect(self.key, display=True)
                self.assertEqual((row["abi"], row["stock_target"]), (0, target))
                host = self.prepare()
                self.assertEqual(host.parent, self.base / "Player")
                self.assertEqual(launcher_link.stock_path(host), self.stock)
                self.assertEqual(runners.add(source), self.key)
                self.assertEqual(runners.add(self.stock.parent), self.key)
                self.assertFalse((host.parent / "plugins/own.asi").exists())
                self.assertIsNone(player.approval(self.stock, self.sha))
                info = runners.inspect(self.key, display=True)
                self.assertTrue(info["private_player"] and info["startup_archive_overlay"])
                self.assertEqual((info["abi"], info["pairing_status"], info["dependency_status"]),
                                 (1, "verified", "available"))
                self.assertEqual(len(player.approval(host, player.digest(host))["componentSha256"]), 6)
                self.assertEqual(snapshot(source), before)
                self.assertIsNone(managed.identify(self.stock, "0" * 64))
        self.assertEqual(len(runners.profiles()), 3)  # two profiles and the reference

    def test_no_consent_or_interruption_leaves_stock_binding(self):
        self.inputs()
        with self.assertRaises(PermissionError):
            self.prepare(consent=False)
        with self.assertRaises(InterruptedError):
            self.prepare(cancelled=lambda: True)
        self.assertEqual(runners.executable(self.key), self.stock)
        self.assertFalse((self.base / "Player").exists())
        with patch.object(player, "activate", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.prepare()
        self.assertEqual(runners.executable(self.key), self.stock)
        self.assertTrue((self.base / "Player").is_dir())
        self.assertNotEqual(self.prepare(), self.stock)

    def test_missing_extra_or_corrupt_pack_never_activates(self):
        self.inputs()
        pack = managed.archive("vodka-0.9.0")
        original = pack.read_bytes()
        pack.rename(pack.with_suffix(".missing"))
        with self.assertRaisesRegex(ValueError, "lacks local support"):
            self.prepare()
        pack.write_bytes(original)
        with zipfile.ZipFile(pack, "a") as z:
            z.writestr("../foreign.asi", b"plugin")
        with self.assertRaisesRegex(ValueError, "Unexpected or missing"):
            self.prepare()
        for bad in (self.stock.name, managed.MANIFEST):
            with zipfile.ZipFile(pack.with_suffix(".missing")) as src, zipfile.ZipFile(pack, "w") as dst:
                for name in src.namelist():
                    dst.writestr(name, b"wrong" if name == bad else src.read(name))
            with self.assertRaises(ValueError):
                self.prepare()
        self.assertEqual(runners.executable(self.key), self.stock)
        self.assertFalse((self.base / "Player").exists())

    def test_changed_original_or_private_files_fail_closed(self):
        self.inputs()
        host = self.prepare()
        stock_bytes = self.stock.read_bytes()
        self.stock.write_bytes(pe("unknown update"))
        with self.assertRaisesRegex(ValueError, "original runner changed"):
            runners.inspect(self.key)
        self.stock.write_bytes(stock_bytes)
        host.write_bytes(pe("unknown private"))
        with self.assertRaisesRegex(ValueError, "private player changed"):
            runners.inspect(self.key)

    def test_private_launch_reads_current_settings_without_changing_originals(self):
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            with self.subTest(target=target):
                source = self.inputs(target)
                game = self.root / ("game-" + target)
                game.mkdir()
                cache = source / "cache"
                cache.mkdir()
                slot = Path("7952987A/saves/profile/slot")
                saved = source / "data" / slot
                saved.parent.mkdir(parents=True)
                saved.write_bytes(b"old")
                if target.startswith("lmb"):
                    (source / "lmb.toml").write_text(
                        "[meta]\ngame_dir = '" + str(game) + "'\ncache_dir = '" + str(cache) + "'\n",
                        encoding="utf-8")
                else:
                    config = source / "launcher-config.json"
                    save(config, dict(paths=dict(larpExe=str(self.stock), gameDir=str(game),
                                                 dataDir=str(source / "data"), cacheDir=str(cache)),
                                      launch=dict(lazyPipelines=True)))
                before = snapshot(source)
                host = self.prepare()
                save(self.base / "multi-host.json", dict(archiveOverlay="startup-v1", sharedGameSource=str(game)))
                self.assertIsNone(launcher_link.candidate(self.key))
                session = self.base.parent / "session"
                provider = session / runners.PROVIDER
                provider.mkdir(parents=True)
                (session / "cache").mkdir()
                env = dict(LARP_DATA_DIR=str(session / "data"), LARP_CACHE_DIR=str(session / "cache"))
                def launch():
                    launch_env = dict(env)
                    self.assertEqual(runner_storage.reuse(host, game, launch_env, lambda _: None, provider), provider)
                    for key in env:
                        self.assertEqual(launch_env[key], env[key])
                    return launch_env
                current = launch()
                local_slot = session / "data" / slot
                self.assertEqual(local_slot.read_bytes(), b"old")
                local_slot.write_bytes(b"new")
                launch()
                self.assertEqual(local_slot.read_bytes(), b"new")
                self.assertEqual(snapshot(source), before)
                if target.startswith("vodka"):
                    self.assertEqual(current["LARP_SHADER_REPLACE"], str(host.parent / "shader-replace"))
                    self.assertEqual(current["LARP_LAZY_PIPELINES"], "1")
                    save(config, dict(load(config), launch={"lazyPipelines": False}))
                    self.assertEqual(launch()["LARP_LAZY_PIPELINES"], "0")
                else:
                    settings = Path(current["LARP_CONFIG"])
                    self.assertEqual(settings, session / "lmb.toml")
                    self.assertEqual(settings.read_bytes(), (source / "lmb.toml").read_bytes())

    def test_partial_lmb_settings_reuse_verified_title_after_update_restart_and_move(self):
        source = self.inputs("lmb-0.8.1")
        game = self.root / "GameData on other volume"
        game.mkdir()
        host = self.prepare()
        cfg = source / "lmb.toml"
        settings = "[meta]\nconsole = 'series-s'\n"
        for name, body in (("initial", None), ("initial", settings), ("initial", settings),
                           ("moved", settings + "game_dir = '  '\n"), ("moved", "[graphics]\n"),
                           ("moved", settings + f"game_dir = '{game}'\n")):
            with self.subTest(name=name, body=body):
                if body is not None:
                    cfg.write_text(body, encoding="utf-8-sig")
                session = self.root / name / "Player/session"
                provider = session / runners.PROVIDER
                provider.mkdir(parents=True, exist_ok=True)
                (session / "cache").mkdir(exist_ok=True)
                before = snapshot(source)
                env = dict(LARP_DATA_DIR=str(session / "data"), LARP_CACHE_DIR=str(session / "cache"))
                options = []
                self.assertEqual(runner_storage.reuse(host, game, env, lambda _: None, provider,
                                                       play_options=options), provider)
                if body is None:
                    self.assertNotIn("LARP_CONFIG", env)
                else:
                    self.assertEqual(Path(env["LARP_CONFIG"]), session / "lmb.toml")
                    self.assertEqual(Path(env["LARP_CONFIG"]).read_bytes(), cfg.read_bytes())
                    if "series-s" in body:
                        self.assertIn("series-s", options)
                self.assertEqual(snapshot(source), before)
                self.assertEqual(env["LARP_DATA_DIR"], str(session / "data"))

    def test_unset_portable_game_is_not_permission_to_write_shared_launcher(self):
        source = self.inputs()
        host = self.prepare()
        game = self.root / "Original"
        game.mkdir()
        for folder in ("cache", "data"):
            (source / folder).mkdir()
        paths = dict(larpExe=str(self.stock), dataDir=str(source / "data"), cacheDir=str(source / "cache"))
        cfg = source / "launcher-config.json"
        save(cfg, dict(paths=paths))
        self.assertIsNone(runner_storage.launcher_storage(host, game))
        self.assertEqual(runner_storage.launcher_storage(host, game, fresh=True)[0], self.stock)
        save(cfg, dict(paths=dict(paths, gameDir=str(self.root))))
        self.assertIsNone(runner_storage.launcher_storage(host, game, fresh=True))
        from vehicle_runtime.stock_player import launch_environment
        self.assertNotIn("LARP_GAME_DIR", launch_environment({"LARP_GAME_DIR": "unrelated"}))

    def component_fixture(self, target="lmb-0.8.1", remote=False):
        root = self.inputs(target)
        path = self.offline / player_component.filename(target)
        managed.archive(target).rename(self.root / (target + ".held"))
        host = pe("reviewed " + target) + b" ".join(source_player.MARKERS)
        revision, binary, _ = managed.RUNNER_PROFILES[target]
        manifest = json.dumps(dict(schema=1, revision=revision, agilityPackage="fixture",
                                   shaderSha256={})).encode()
        with zipfile.ZipFile(path, "x") as z:
            z.writestr(binary + ".exe", host)
            z.writestr(managed.MANIFEST, manifest)
            if remote:
                for name in player_component.NOTICES:
                    z.writestr(name, "fixture")
        pin = player_component.Pin(source_player.recipe(target), sha256(host).hexdigest(),
                                   sha256(manifest).hexdigest(), player.digest(path), path.stat().st_size,
                                   notices=remote, url="https://example.invalid/player" if remote else "",
                                   corresponding_source="https://example.invalid/src" if remote else "")
        active = patch.dict(player_component.CATALOG, {target: pin})
        active.start()
        self.addCleanup(active.stop)
        return root, path, pin

    def test_precompiled_choice_never_builds_or_mutates_either_original(self):
        for target in ("lmb-0.8.1", "vodka-0.9.0"):
            root, path, pin = self.component_fixture(target)
            before = snapshot(root)
            with (patch.object(source_player, "_environment", side_effect=AssertionError),
                  patch.object(source_player, "stage_sources", side_effect=AssertionError),
                  patch.object(player, "_windows_download", side_effect=AssertionError)):
                info = runners.inspect(self.key, display=True)
                self.assertEqual(info["runner_component"], pin.archive)
                self.assertFalse(info["source_build"])
                with self.assertRaises(PermissionError):
                    self.prepare(component=pin.archive, consent=False)
                with self.assertRaises(ValueError):
                    self.prepare(component="0" * 64)
                self.assertFalse(source_player.pointer(target).exists())
                exe = self.prepare(component=pin.archive)
                path.rename(self.root / path.name)
                self.assertEqual(source_player.cached(target)["host"], pin.host)
                self.assertEqual(snapshot(root), before)
                self.assertEqual(player.approval(exe, pin.host)["componentSha256"], player.UPSTREAM_097)
                self.assertEqual(runners.inspect(self.key, display=True)["abi"], 1)
                self.assertFalse(source_player.inputs().exists())
                with patch.dict(player_component.CATALOG, {}, clear=True):
                    self.assertIsNone(player.approval(exe, pin.host))
                    with self.assertRaisesRegex(ValueError, "out of date"):
                        source_player.cached(target)

    def test_remote_requires_corresponding_source_and_reuses_cache(self):
        from dataclasses import replace
        target = "vodka-0.9.0"
        root, path, pin = self.component_fixture(target, remote=True)
        data = path.read_bytes()
        path.rename(self.root / path.name)
        for invalid in (replace(pin, notices=False), replace(pin, corresponding_source=""),
                        replace(pin, url="http://example.invalid/"), replace(pin, recipe="old")):
            with patch.dict(player_component.CATALOG, {target: invalid}):
                self.assertIsNone(player_component.available(target))
        def download(dest, stop, *, url, limit):
            self.assertEqual((url, limit), (pin.url, len(data)))
            dest.write_bytes(data)
        with (patch.object(player, "_windows_download", side_effect=download) as fetch,
              patch.object(source_player, "_compile", side_effect=AssertionError)):
            for _ in range(2):
                result = player_component.prepare(self.stock, self.sha, pin.archive, consent=True,
                                                  progress=lambda _: None, cancelled=lambda: False)
                self.assertEqual(result["host"], pin.host)
                self.assertEqual(runners.executable(self.key), self.stock)
            fetch.assert_called_once()

    def test_component_damage_or_interrupted_publication_never_activates(self):
        from dataclasses import replace
        target = "lmb-0.8.1"
        root, path, pin = self.component_fixture(target)
        before = snapshot(root)
        receipt = source_player.pointer(target)
        with self.assertRaises(InterruptedError):
            self.prepare(component=pin.archive, cancelled=receipt.exists)
        self.assertFalse(receipt.exists())
        self.assertFalse(source_player._cache(target).exists())
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("plugins/extra.asi", pe("hidden"))
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.prepare(component=pin.archive)
        bad = replace(pin, archive=player.digest(path), size=path.stat().st_size)
        with patch.dict(player_component.CATALOG, {target: bad}):
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                self.prepare(component=bad.archive)
        self.assertFalse(receipt.exists())
        self.assertEqual(snapshot(root), before)
        self.assertEqual(runners.executable(self.key), self.stock)

    def test_source_compilation_and_approval_are_independent(self):
        target = "lmb-0.8.1"
        source = self.inputs(target)
        before = snapshot(source)
        managed.archive(target).rename(self.root / "held")
        row = runners.inspect(self.key, display=True)
        self.assertFalse(row["source_build"])
        with patch.dict(os.environ, VEHICLE_FORGE_DEVELOPER_BUILD="1"):
            row = runners.inspect(self.key, display=True)
        self.assertTrue(row["source_build"])
        self.assertFalse(row["source_cached"])
        self.assertEqual(row["abi"], 0)
        options = dict(install=False, progress=lambda m: None, cancelled=lambda: False)
        with self.assertRaises(PermissionError):
            source_player.prepare(self.stock, self.sha, consent=False, **options)
        with self.assertRaises(InterruptedError):
            source_player.prepare(self.stock, self.sha, consent=True, **(options | {"cancelled": lambda: True}))

        def compile_fixture(root, binary, env, progress, stop):
            exe = root / "output" / source_player.TRIPLE / "release" / (binary + ".exe")
            exe.parent.mkdir(parents=True)
            exe.write_bytes(pe("local") + b" ".join(source_player.MARKERS))

        with (patch.object(source_player, "stage_sources"), patch.object(source_player, "_environment"),
              patch.object(source_player, "_compile", side_effect=compile_fixture) as build,
              patch.object(player, "fetch", side_effect=AssertionError("premature VISE download"))):
            result = source_player.prepare(self.stock, self.sha, consent=True, **options)
            self.assertEqual(result, source_player.prepare(self.stock, self.sha, consent=True, **options))
            build.assert_called_once()
            self.assertFalse(player.approval_path(self.stock).exists())
            self.assertFalse(managed.folder_for(self.key).exists())
            self.assertTrue(runners.inspect(self.key, display=True)["source_cached"])
            self.assertNotIn(result["host"], player.HOSTS)
            with self.assertRaises(ValueError):
                self.prepare(source_build="a"*64)
            with self.assertRaises(PermissionError):
                self.prepare(source_build=result["host"], consent=False)
        host = self.prepare(source_build=result["host"])
        info = runners.inspect(self.key, display=True)
        self.assertEqual((info["abi"], info["pairing_status"], info["dependency_status"]), (1, "verified", "available"))
        self.assertEqual(info["provider"], "Original VISE 0.9.7")
        self.assertEqual(player.approval(host, result["host"])["componentSha256"], player.UPSTREAM_097)
        self.assertEqual(snapshot(source), before)
        self.assertEqual(runners.add(source), self.key)
        with self.assertRaises(ValueError):
            player.inspect_host(host, result["host"])
        (host.parent / managed.MANIFEST).write_text("{}")
        self.assertIsNone(player.approval(host, result["host"]))
        with self.assertRaises(ValueError):
            runners.inspect(self.key)
        (source_player._cache(target) / host.name).write_bytes(pe("swapped"))
        with self.assertRaises(ValueError):
            source_player.cached(target)

    def test_source_build_checks_workspace_before_caching_or_installing(self):
        original = self.inputs("lmb-0.8.1")
        with (patch("workspace_paths.root", return_value=original / "downloads"),
              patch.object(source_player, "stage_sources") as stage,
              self.assertRaisesRegex(ValueError, "workspace outside")):
            source_player.prepare(self.stock, self.sha, consent=True, install=True,
                                  progress=lambda _: None, cancelled=lambda: False)
        stage.assert_not_called()
        self.assertFalse(source_player.inputs().exists())

    def test_source_rejects_modified_and_unsafe_input_before_tools(self):
        self.inputs("lmb-0.8.1")
        name = source_player.source_name("lmb-0.8.1")
        options = dict(consent=True, install=True, progress=lambda m: None, cancelled=lambda: False)
        for member in ("profile/../../evil", "profile/Cargo.toml", "profile/NUL"):
            with self.subTest(member=member):
                with zipfile.ZipFile(self.offline / name, "w") as archive:
                    archive.writestr(member, "[package]")
                with patch.object(source_player, "_environment") as env, self.assertRaises(ValueError):
                    source_player.prepare(self.stock, self.sha, **options)
                env.assert_not_called()
                self.assertFalse(source_player.pointer("lmb-0.8.1").exists())
                self.assertEqual(runners.executable(self.key), self.stock)
                self.assertFalse((source_player.home() / "evil").exists())

    def test_unavailable_source_cannot_install_tools_or_approve_stock(self):
        self.inputs()
        managed.archive("vodka-0.9.0").rename(self.root / "held")
        self.assertFalse(runners.inspect(self.key, display=True)["source_build"])
        with patch.object(source_player, "_environment") as env, self.assertRaisesRegex(ValueError, "unavailable"):
            source_player.prepare(self.stock, self.sha, consent=True, install=True,
                                  progress=lambda m: None, cancelled=lambda: False)
        env.assert_not_called()
        self.assertFalse(player.approval_path(self.stock).exists())

    def test_evidence_requires_actual_archive_selection_and_matching_owner(self):
        from vehicle_runtime.package_status import startup_evidence
        log = self.root / "session.log"
        active = b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 active\n"
        selected = b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 selected\n"
        ready = b"VISE_BRIDGE owner=42\n" + selected + b"VISE_STATE 2 2 -1\nVISE_COORDINATOR caller=1\n"
        notified = b"VISE_BRIDGE thread=42 state=2 status=4\n"
        proof = active + ready + notified
        for data in (b"", active, proof.replace(selected, b""), ready + active + selected + notified,
                     proof.replace(b"thread=42", b"thread=43"), proof.replace(b"status=4", b"status=3"),
                     proof + notified, selected + active + ready + notified):
            log.write_bytes(data)
            self.assertNotEqual(startup_evidence(log), "observed")
        log.write_bytes(proof.replace(b"\n", b"\r\n"))
        self.assertEqual(startup_evidence(log), "observed")

    def test_bridge_status_does_not_prove_native_registration(self):
        from vehicle_runtime.package_status import startup_evidence
        log = self.root / "session.log"
        session = {"models": ["coupe"], "handling": ["coupe"]}
        before = (b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 active\nVISE_BRIDGE owner=42\n"
                  b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 selected\n"
                  b"VISE_STATE 2 2 -1\nVISE_COORDINATOR caller=2\n")
        resources = [b"VISE_FRAGMENT common:/sdk_addons/coupe" + ext + b" assigned=23 local=7 lookup=23\n"
                     for ext in (b".zft", b"_hi.zft", b"_mid.zft", b"_vehicleinfostr.zmt", b"_handlinginfo.zmt")]
        end = b"VISE_BRIDGE thread=42 state=2 status=4\n"
        proof = (before + b"".join(resources) + b"VISE_EARLY_FRAGMENTS complete=1\n"
                 b"VISE_NATIVE_MOUNT thread=42 published=1\n" + end)
        log.write_bytes(proof)
        self.assertEqual(startup_evidence(log, session), "observed")
        for a,b in [(b"complete=1", b"complete=0"), (b"published=1", b"published=0"),
                    (b"MOUNT thread=42", b"MOUNT thread=43"), (b"lookup=23", b"lookup=15"),
                    (b"STATE 2 2 -1", b"STATE 1 1 -1"), (resources[0], resources[0]*2),
                    *((part, b"") for part in resources)]:
            log.write_bytes(proof.replace(a,b))
            self.assertNotEqual(startup_evidence(log, session), "observed")
        log.write_bytes(before + end)
        self.assertNotEqual(startup_evidence(log, session), "observed")
        self.assertEqual(startup_evidence(log, {"models": []}), "observed")
        self.assertNotEqual(startup_evidence(log, {"models": 1}), "observed")
        log.write_bytes(before + b"VISE_FRAGMENT common:/sdk_addons/part")
        self.assertEqual(startup_evidence(log, session), "pending")

    def test_interactive_microsoft_setup_uses_compatible_flags(self):
        from tools import setup_sources
        installer = self.root / "vs_BuildTools.exe"
        with (patch.dict(os.environ, SystemRoot=str(self.root)),
              patch.object(setup_sources, "installer", return_value=installer),
              patch.object(setup_sources, "run") as run):
            setup_sources.setup_msvc({"SystemRoot": str(self.root)}, lambda _: None)
        code = run.call_args.args[0][-1]
        flags = code.split("$argsList=@", 1)[1].split("$result=", 1)[0]
        self.assertNotIn("--norestart", flags)
        self.assertNotIn("--quiet", flags)
        self.assertNotIn("--passive", flags)
        self.assertIn("Get-AuthenticodeSignature", code)
        self.assertIn("Windows11SDK", flags)

    def test_public_stock_never_installs_without_source_consent(self):
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            with self.subTest(target=target):
                source = self.inputs(target)
                managed.archive(target).rename(self.root / (target + ".held"))
                before = snapshot(source)
                row = runners.inspect(self.key, display=True)
                self.assertFalse(row["support_available"])
                self.assertEqual(row["abi"], 0)
                with patch.object(player, "fetch") as download, self.assertRaisesRegex(ValueError, "lacks local support"):
                    self.prepare()
                download.assert_not_called()
                self.assertFalse(player.approval_path(self.stock).exists())
                self.assertEqual(snapshot(source), before)
                self.assertFalse(managed.folder_for(self.key).exists())

    def test_verified_six_from_original_no_plugins_no_download(self):
        source = self.inputs()
        for name in player.UPSTREAM_097:
            path = source / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(pe(name))
        before = snapshot(source)
        with patch.object(player, "fetch", side_effect=AssertionError("unnecessary download")):
            host = self.prepare()
        self.assertEqual(snapshot(source), before)
        self.assertFalse((host.parent / "plugins/own.asi").exists())
        self.assertEqual(len(player.approval(host, player.digest(host))["componentSha256"]), 6)
        self.assertTrue(all(player.exact(host.parent / k, v) for k,v in player.UPSTREAM_097.items()))

    def test_player_moves_without_authorization_or_stale_session(self):
        import workspace_storage
        from tools import setup_sources
        source = self.inputs()
        old = self.prepare()
        session = old.parents[2] / "session"
        (session / "data/7952987A/saves").mkdir(parents=True)
        (session / "data/7952987A/saves/save").write_bytes(b"keep")
        save(self.base / "multi-host.json", dict(process=old.name))
        destination = self.root / "Spielgeräte und Räder"
        workspace_storage.activate(runners.HOME, destination, action="move")
        new = managed.folder_for(self.key) / old.name
        self.assertEqual(player.digest(old), player.digest(new))
        self.assertTrue(new.is_relative_to(destination))
        self.assertTrue(player.cache_base().is_relative_to(destination))
        self.assertTrue(setup_sources.cache().is_relative_to(destination))
        self.assertEqual((new.parents[2] / "session/data/7952987A/saves/save").read_bytes(), b"keep")
        self.assertFalse(player.approval_path(new).exists())
        self.assertEqual(runners.executable(self.key), self.stock)
        with self.assertRaises(PermissionError):
            self.prepare(consent=False)
        self.assertTrue((self.base / "multi-host.json").exists())
        with patch.object(player, "fetch", side_effect=AssertionError("unnecessary download")):
            self.assertEqual(self.prepare(), new)
        self.assertFalse((self.base / "multi-host.json").exists())
        self.assertEqual(managed.original_for(new), self.stock)
        self.assertTrue(player.approval_path(old).is_file())
        destination.rename(self.root / "disconnected")
        for probe in (setup_sources.cache, player.cache_base, lambda: runners.executable(self.key)):
            with self.assertRaisesRegex(ValueError, "Reconnect"):
                probe()
        self.assertFalse(destination.exists())

    def test_auto_resolution_is_bound_to_desktop_and_current_settings(self):
        from vehicle_runtime import launch_preferences as prefs
        self.assertEqual(prefs.automatic_resolution("series-x", (2560,1440)), "2560x1440")
        self.assertEqual(prefs.automatic_resolution("series-s", (3840,2160)), "2560x1440")
        self.assertEqual(prefs.automatic_resolution("series-x", (3440,1440)), "3440x1440")
        launch = dict(resolution="default", console="series-x", cardBudget=100,
                      streamBudget=50, skipIntro=False, dsTriggers=False, asyncCompute=False)
        env = dict(LARP_RESOLUTION="3840x2160", CUSTOM="preserve")
        with patch.object(prefs, "display_pixels", return_value=(1920,1080)):
            prefs.apply_vodka(launch, env)
        self.assertEqual(env["LARP_RESOLUTION"], "1920x1080")
        self.assertEqual(env["LARP_DS_TRIGGERS"], "0")
        self.assertEqual(prefs.options(dict(launch=launch)),
                         ("--console", "series-x", "--stream-budget", "50", "--card-budget", "100", "--"))
        prefs.apply_vodka(dict(launch, ultrawide=True, asyncCompute=True), env)
        self.assertNotIn("LARP_RESOLUTION", env)
        self.assertNotIn("LARP_ASYNC_COMPUTE", env)
        self.assertEqual(env["CUSTOM"], "preserve")
        with self.assertRaises(ValueError):
            prefs.options(dict(launch=dict(launch, streamBudget=-1)))
        with self.assertRaises(ValueError):
            prefs.options(dict(launch=dict(launch, console="other")))

    def test_private_settings_refresh_only_after_launcher_change(self):
        from vehicle_runtime.launch_preferences import sync_settings
        original = self.root / "settings.ini"
        isolated = self.root / "session/data/title/settings.ini"
        original.write_bytes(b"fullscreen")
        sync_settings(original, isolated)
        self.assertEqual(isolated.read_bytes(), original.read_bytes())
        isolated.write_bytes(b"local graphics")
        sync_settings(original, isolated)
        self.assertEqual(isolated.read_bytes(), b"local graphics")
        original.write_bytes(b"windowed")
        sync_settings(original, isolated)
        self.assertEqual(isolated.read_bytes(), b"windowed")
        self.assertEqual(next(isolated.parent.glob("*.previous")).read_bytes(), b"local graphics")
        self.assertEqual(original.read_bytes(), b"windowed")

    def test_interrupted_player_can_be_restored_without_touching_user_files(self):
        source = self.inputs()
        before = snapshot(source)
        host = self.prepare()
        host.unlink()
        (host.parent / "unrelated.ini").write_bytes(b"keep")
        self.assertEqual(runners.executable(self.key), self.stock)
        self.assertEqual(self.prepare(), host)
        backup = next(host.parent.parent.glob("Player.incomplete-*/unrelated.ini"))
        self.assertEqual(backup.read_bytes(), b"keep")
        self.assertFalse((host.parent / "unrelated.ini").exists())
        self.assertEqual(snapshot(source), before)

    def test_public_preflight_ignores_the_local_archive_and_authorizations(self):
        from tools.check_runner_readiness import check_executable
        from vehicle_runtime.compatibility import Manifest
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            self.inputs(target)
            self.prepare()
            result = check_executable(self.stock, target)
            self.assertEqual(result["missing"], ["startup-v1", "archive-overlay-v1"])
            self.assertTrue(result["needsPrivateHost"])
        self.assertNotIn("archive-overlay-v1", Manifest("example", 1, "").capabilities)
        with self.assertRaises(ValueError):
            Manifest("example", 0, "", archive_overlay=True).validate(0)
        self.stock.write_bytes(pe("unknown revision"))
        with self.assertRaises(ValueError):
            check_executable(self.stock, target)
