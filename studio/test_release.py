import json
import tempfile
from pathlib import Path
import unittest
from support_report import summarize
from tools.check_bundle import verify


class ReleaseChecks(unittest.TestCase):
    def test_support_report_excludes_free_text(self):
        token = "private-user-secret"
        text = summarize(dict(name=token, version=token, error=token, abi=token),
                         ["Error " + token, token], [dict(severity=token)])
        self.assertNotIn(token, text)
        self.assertEqual(json.loads(text)["recentEvents"], ["error"])

    def test_export_rejects_encoded_parent_even_if_it_returns_inside(self):
        import project
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root/"same").mkdir()
            (root/"texture.png").touch()
            doc = {"images": [{"uri": "same/%2e%2e/texture.png"}]}
            with patch.object(project, "read_geometry_source", return_value=(doc, b"")):
                with self.assertRaises(ValueError):
                    list(project.assets(root/"test.glb"))

    def test_bundle_rejects_ambient_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            work = root / "build/VehicleForge"
            work.mkdir(parents=True)
            out = root / "dist/VehicleForge/_internal"
            out.mkdir(parents=True)
            dll = root / "outside.dll"
            dll.write_bytes(b"fixture")
            (out / dll.name).write_bytes(dll.read_bytes())
            (work / "COLLECT-00.toc").write_text(repr(([(dll.name, str(dll), "BINARY")],)))
            with self.assertRaisesRegex(ValueError, "origin"):
                verify(root, [work])
            with self.assertRaisesRegex(ValueError, "runner-revisions.json"):
                verify(root, [root])
            (root / "vehicle_runtime").mkdir()
            (out / "vehicle_runtime").mkdir()
            for name in ("runner-revisions.json", "runner-dependencies.json"):
                (root / "vehicle_runtime" / name).write_bytes(b"{}")
                (out / "vehicle_runtime" / name).write_bytes(b"{}")
            verify(root, [root])
            (out / "vehicle_runtime/runner-dependencies.json").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "runner-dependencies.json"):
                verify(root, [root])
            (out / "extra.dll").touch()
            with self.assertRaisesRegex(ValueError, "Untracked"):
                verify(root, [root])
