import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import build_runner
from tools.runner_dependencies import stage_runtime
from vehicle_runtime.runner_dependencies import MANIFEST, runtime_errors, recovery_message


class RunnerDependencies(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("vehicle_runtime.platform_support.IS_WINDOWS", True))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source"
        self.exe = self.root / "target/release/vodka.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"fixture")
        self.destination = self.root / "evaluation-pair"
        self.destination.mkdir()
        self.revision = "fixture"
        self.shaders = {
            "test.compute.dxil": b"DXBC synthetic",
            "test.compute.views": b"binding metadata",
            "nvidia-od/test.compute.dxil": b"DXBC alternate",
        }
        self.agility = {"D3D12Core.dll": b"fixture runtime", "LICENSE.txt": b"fixture license"}
        self.spec = {
            "shaderFiles": list(self.shaders),
            "agilityFiles": {name: hashlib.sha256(data).hexdigest()
                             for name, data in self.agility.items()},
            "agilityPackage": "fixture",
        }
        for name, data in self.shaders.items():
            path = self.source / "target/shader-replace" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if not name.endswith(".dxil"):
                path = self.source / "shaders/replace" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        self.runtime_source = self.root / "publisher"
        for name, data in self.agility.items():
            path = self.runtime_source / "D3D12" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def stage(self, **kwargs):
        with patch("tools.runner_dependencies.selected_spec", return_value=self.spec):
            stage_runtime(self.destination, self.source, self.exe, "vodka-072",
                          self.revision, **kwargs)

    def test_missing_and_successful_repeated_staging(self):
        errors = runtime_errors(self.destination, self.spec, self.revision)
        self.assertEqual(len(errors), 5)
        self.assertIn("--repair-runtime", recovery_message(errors, self.spec))
        marker = self.destination / "save.dat"
        marker.write_bytes(b"preserve")
        with patch("tools.runner_dependencies.subprocess.run") as download:
            self.stage(runtime_source=self.runtime_source)
            download.assert_not_called()
            self.assertFalse(runtime_errors(self.destination, self.spec, self.revision))
            shader = self.destination / "shader-replace/test.compute.dxil"
            mtime = shader.stat().st_mtime_ns
            (self.destination / "shader-replace/test.compute.views").unlink()
            self.assertIn("shader-replace/test.compute.views",
                          runtime_errors(self.destination, self.spec, self.revision))
            self.stage(runtime_source=self.runtime_source)
            download.assert_not_called()
            self.assertEqual(shader.stat().st_mtime_ns, mtime)
            self.assertEqual(marker.read_bytes(), b"preserve")
            self.assertFalse(runtime_errors(self.destination, self.spec, self.revision))
        manifest = self.destination / MANIFEST
        original_manifest = manifest.read_bytes()
        manifest.write_text('{}', encoding="utf-8")
        self.assertIn(MANIFEST, runtime_errors(self.destination, self.spec, self.revision))
        manifest.write_bytes(original_manifest)
        shader.write_bytes(b"DXBC modified")
        self.assertIn("shader-replace/test.compute.dxil (hash mismatch)",
                      runtime_errors(self.destination, self.spec, self.revision))
        with self.assertRaisesRegex(ValueError, "Conflicting runner dependency"):
            self.stage(runtime_source=self.runtime_source)
        self.assertEqual(shader.read_bytes(), b"DXBC modified")

    def test_missing_build_shader_fails_before_download_or_publication(self):
        (self.source / "target/shader-replace/test.compute.views").unlink()
        with patch("tools.runner_dependencies.subprocess.run") as download:
            with self.assertRaisesRegex(ValueError, "Cargo shader-replace"):
                self.stage(runtime_source=self.runtime_source)
            download.assert_not_called()
        self.assertFalse(list(self.destination.iterdir()))

    def test_downloader_uses_selected_upstream_component(self):
        def download(cmd, **kwargs):
            self.assertEqual(cmd[-2:], ["-Components", "D3D12"])
            self.assertEqual(Path(cmd[cmd.index("-File")+1]),
                             self.source / "scripts/get-runtimes.ps1")
            dest = Path(cmd[cmd.index("-Destination")+1])
            for name, data in self.agility.items():
                (dest / "D3D12" / name).write_bytes(data)
        with patch("tools.runner_dependencies.subprocess.run", side_effect=download) as call:
            self.stage()
            self.assertEqual(call.call_count, 1)
            self.assertFalse(runtime_errors(self.destination, self.spec, self.revision))
            self.assertTrue((self.destination / MANIFEST).is_file())
            self.stage()
            self.assertEqual(call.call_count, 1)

    def test_both_pair_destinations_include_runtime_outputs(self):
        self.destination.rmdir()
        components = self.root / "components"
        components.mkdir()
        (components / "core.dll").write_bytes(b"fixture component")
        host = hashlib.sha256(self.exe.read_bytes()).hexdigest()
        expected = {"core.dll": hashlib.sha256(b"fixture component").hexdigest()}
        policy = self.root / "approval.json"
        with (
            patch("tools.runner_dependencies.selected_spec", return_value=self.spec),
            patch.object(build_runner, "RUNNER_PROFILES",
                         {"vodka-072": (self.revision, "vodka", "fixture")}),
            patch.object(build_runner, "VODKA_NATIVE_PAIR", expected),
            patch.object(build_runner, "approval_path", return_value=policy),
        ):
            with patch.object(build_runner, "VODKA_NATIVE_HOST", host):
                build_runner.pairing(self.root, self.exe, components, "vodka-072",
                                     self.revision, runtime_source=self.runtime_source)
            with (
                patch.object(build_runner, "VODKA_NATIVE_HOST", "different"),
                patch("sys.stdin.isatty", return_value=False),
                patch("builtins.input", return_value="declined"),
            ):
                with self.assertRaisesRegex(ValueError,"interactive terminal"):
                    build_runner.pairing(self.root,self.exe,components,"vodka-072",self.revision,evaluate=True,
                                         runtime_source=self.runtime_source)
                with self.assertRaisesRegex(ValueError,"was not approved"):
                    build_runner.pairing(self.root,self.exe,components,"vodka-072",self.revision,evaluate=True,
                                         runtime_source=self.runtime_source,approval_stdin=True)
                self.assertFalse((self.root/"evaluation-pair").exists())
            with (
                patch.object(build_runner, "VODKA_NATIVE_HOST", "different"),
                patch("sys.stdin.isatty", return_value=False),
                patch("builtins.input", return_value=host),
            ):
                build_runner.pairing(self.root, self.exe, components, "vodka-072",
                                     self.revision, evaluate=True,
                                     runtime_source=self.runtime_source,approval_stdin=True)
        for folder in ("verified-pair", "evaluation-pair"):
            pair = self.root / folder
            self.assertEqual((pair / self.exe.name).read_bytes(), self.exe.read_bytes())
            self.assertFalse(runtime_errors(pair, self.spec, self.revision))
        self.assertTrue(policy.is_file())

    def test_bad_publisher_hash_is_not_staged(self):
        def download(cmd, **kwargs):
            dest = Path(cmd[cmd.index("-Destination")+1])
            for name in self.agility:
                (dest / "D3D12" / name).write_bytes(b"wrong")
        with patch("tools.runner_dependencies.subprocess.run", side_effect=download):
            with self.assertRaisesRegex(ValueError, "Unverified Agility SDK"):
                self.stage()
        self.assertFalse(list(self.destination.iterdir()))
