"""Exercise the standalone path audit in the same way as the build script."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class CheckPathsTests(unittest.TestCase):
    def test_standalone_script_and_compressed_local_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            local = root / "private-data"
            def audit():
                return subprocess.run(
                    [sys.executable, "-I", "-B", "tools/check_paths.py", str(root)],
                    cwd=Path(__file__).resolve().parents[1],
                    env=dict(os.environ, LOCALAPPDATA=str(local)), capture_output=True, text=True)

            (root / "clean.bin").write_bytes(b"portable")
            clean = audit()
            self.assertEqual(clean.returncode, 0, clean.stderr)
            for encoding in ("utf-8", "utf-16le"):
                with self.subTest(encoding=encoding):
                    with zipfile.ZipFile(root / "test.zip", "w", zipfile.ZIP_DEFLATED) as package:
                        package.writestr("embedded.bin", local.as_posix().upper().encode(encoding))
                    result = audit()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Local build path in embedded.bin", result.stderr)
