import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project import save
from vehicle_runtime import runner_storage as storage


class RunnerStorage(unittest.TestCase):
    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_matching_launcher_uses_one_save_and_cache_directory(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            launcher = root/"stock.exe"
            runner = root/"prepared.exe"
            launcher.touch()
            game = root/"game"
            cache, data = root/"cache", root/"data"
            private = root/"private"
            saves = data/"7952987A/saves/profile"
            saves.mkdir(parents=True)
            (saves/"slot").write_bytes(b"original save")
            (cache/"shaders").mkdir(parents=True)
            game.mkdir()
            (private/"7952987A/saves/empty-profile").mkdir(parents=True)
            provider = private/"provider"
            provider.mkdir()
            (provider/"index.json").write_bytes(b"startup snapshot")
            config = root/"app.skuza.vodka"
            config.mkdir()
            save(config/"launcher-config.json", {"paths": dict(larpExe=str(launcher), gameDir=str(game),
                                                                cacheDir=str(cache), dataDir=str(data)),
                                                  "launch":{"resolution":"1920x1080","vsync":True}})
            def launch():
                env = dict(LARP_DATA_DIR=str(private), LARP_CACHE_DIR=str(root/"session-cache"))
                shared = storage.reuse(runner, game, env, lambda _: None, provider)
                self.assertEqual(env["LARP_CACHE_DIR"],str(cache))
                self.assertEqual(env["LARP_DATA_DIR"],str(data))
                self.assertEqual(env["LARP_RESOLUTION"],"1920x1080")
                self.assertEqual(env["LARP_VSYNC"],"1")
                self.assertEqual((shared/"index.json").read_bytes(),(provider/"index.json").read_bytes())
                return shared
            with patch.dict("os.environ", {"APPDATA":str(root)}), patch.object(storage,"identity",return_value="vodka-test"):
                shared = launch()
                first = (shared/"index.json").stat().st_mtime_ns
                self.assertFalse(any(p.is_file() for p in (private/"7952987A/saves").rglob("*")))
                (saves/"slot").write_bytes(b"new save")
                launch()
                self.assertEqual((shared/"index.json").stat().st_mtime_ns,first)
                self.assertEqual((saves/"slot").read_bytes(),b"new save")
                (provider/"index.json").write_bytes(b"updated startup snapshot")
                launch()
                (shared/"index.json").write_bytes(b"unrecognized modification")
                with self.assertRaisesRegex(ValueError,"provider has changed"):
                    launch()
                with patch.object(storage,"identity",side_effect=["vodka-test","pascal-test"]):
                    self.assertIsNone(storage.launcher_storage(runner,game))
                self.assertIsNone(storage.launcher_storage(runner,private))
                with patch.object(storage,"launcher_storage",return_value=None):
                    with self.assertRaisesRegex(ValueError,"launcher data is unavailable"):
                        launch()

    def test_preserve_old_private_save_and_reject_divergence(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            private,data=root/"private",root/"data"
            for path in (private,data):
                (path/"7952987A/saves").mkdir(parents=True)
                (path/"7952987A/saves/slot").write_bytes(b"same save")
            marker=root/"marker.json"
            local=storage.check_previous_saves(private,data,marker)
            save(marker,{"data":str(data),"privateSaves":local})
            (data/"7952987A/saves/slot").write_bytes(b"newer canonical save")
            self.assertEqual(storage.check_previous_saves(private,data,marker),local)
            (private/"7952987A/saves/slot").write_bytes(b"different private save")
            with self.assertRaisesRegex(ValueError,"different savegames"):
                storage.check_previous_saves(private,data,marker)
            self.assertEqual((data/"7952987A/saves/slot").read_bytes(),b"newer canonical save")

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_unmanaged_provider_and_interrupted_swap_preserved(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            source,destination=root/"source",root/"destination"
            source.mkdir()
            destination.mkdir()
            (source/"data").write_bytes(b"new startup")
            (destination/"unrelated").write_bytes(b"user file")
            with self.assertRaisesRegex(ValueError,"belongs to another installation"):
                storage.publish_provider(source,destination)
            self.assertEqual((destination/"unrelated").read_bytes(),b"user file")
            destination = root/"managed"
            storage.publish_provider(source,destination)
            (source/"data").write_bytes(b"updated startup")
            original = Path.rename
            def interrupted(path,target):
                result = original(path,target)
                if path.name=="incoming":
                    raise KeyboardInterrupt()
                return result
            with patch.object(Path,"rename",interrupted):
                with self.assertRaises(KeyboardInterrupt):
                    storage.publish_provider(source,destination)
            self.assertEqual((destination/"data").read_bytes(),b"new startup")
            storage.publish_provider(source,destination)
            self.assertEqual((destination/"data").read_bytes(),b"updated startup")

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_running_launcher_prevents_reuse(self):
        with patch.object(storage,"launcher_storage",return_value=(Path("stock.exe"),Path("cache"),Path("data"),{})):
            def busy(_):
                raise ValueError("Close the test host first")
            with self.assertRaisesRegex(ValueError,"Close the test host"):
                storage.reuse(Path("prepared.exe"),Path("game"),{"LARP_DATA_DIR":str(Path.cwd()/"data")},busy,Path("provider"))
