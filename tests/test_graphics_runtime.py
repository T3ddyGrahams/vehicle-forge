# SPDX-License-Identifier: GPL-3.0-only
"""End-user Agility preparation. Synthetic data only, no execution or network."""
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from vehicle_runtime import graphics_runtime as dx, player, source_player
from vehicle_runtime.runtime_capability import sdk_exports, imported_libraries


def pe(version=620, path=b".\\D3D12\\", *, core=False, imports=()):
    """PE32+ data exports at non-identity RVAs, including an image-relative pointer."""
    image = bytearray(2560)
    image[:2] = b"MZ"

    def put(offset, fmt, *values):
        struct.pack_into("<"+fmt, image, offset, *values)

    put(60, "I", 128)
    put(128, "4sHH", b"PE\0\0", 0x8664, 1)
    put(148, "H", 240)
    h = 152
    put(h, "H", 0x20b)
    put(h+24, "Q", 0x140000000)
    put(h+108, "III", 16, 0x1000, 0x100)
    put(h+240+12, "III", 0x1000, 2048, 512)
    count = 1 if core else 2
    put(512+20, "5I", count, count, 0x1040, 0x1050, 0x1060)
    put(576, "II", 0x1100, 0x1110)
    put(592, "II", 0x1080, 0x10a0)
    put(608, "HH", 0, 1)
    put(640, "24s", b"D3D12SDKVersion")
    put(672, "24s", b"D3D12SDKPath")
    put(768, "I", version)
    put(784, "Q", 0x140001140)
    put(832, "280s", path)
    if imports:
        put(h+120, "II", 0x1300, (len(imports)+1)*20)
        for i, name in enumerate(imports):
            put(1280+i*20+12, "I", 0x1400+i*64)
            put(1536+i*64, "64s", name.encode("ascii"))
    return bytes(image)


def digest(value):
    return hashlib.sha256(value).hexdigest()


class GraphicsRuntime(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.exe = self.home/"unseen-fork.exe"
        self.exe.write_bytes(pe())
        self.folder = self.home/"D3D12"
        self.dll = self.folder/dx.CORE
        self.workspace = self.home/"Workspace"
        self.workspace.mkdir()
        self.cache = self.workspace/"RunnerSources"
        self.cache.mkdir()
        self.package = self.cache/dx.PACKAGE
        contents = {dx.CORE: pe(core=True), "LICENSE.txt": b"license", "LICENSE-CODE.txt": b"code"}
        self.pins = {name: digest(raw) for name, raw in contents.items()}
        with zipfile.ZipFile(self.package, "x") as archive:
            for name, raw in contents.items():
                archive.writestr(("build/native/bin/x64/" if name == dx.CORE else "")+name, raw)
        self.archive = self.package.read_bytes()
        self.enterContext(patch.object(dx, "system_directory", return_value=None))
        self.system = self.enterContext(patch.object(dx, "system_version", return_value=616))
        self.enterContext(patch.object(source_player, "workspace", return_value=self.workspace))
        self.enterContext(patch.object(source_player, "_input_roots", return_value=(self.cache,)))
        self.enterContext(patch.object(source_player, "AGILITY_ID", digest(self.archive)))
        self.enterContext(patch.object(dx, "ARCHIVE_BYTES", len(self.archive)))
        self.enterContext(patch.object(dx, "package_spec", side_effect=lambda n:
                                       {"agilityFiles": self.pins} if n == 620 else None))
        self.download = self.enterContext(patch.object(player, "_windows_download",
                                               side_effect=AssertionError("unexpected network")))
        self.fingerprint = player.digest(self.exe)

    def prepare(self, **kw):
        return dx.prepare(self.exe, self.fingerprint, lambda _: None, lambda: False, **kw)

    def test_detect_nested_path_on_renamed_runner_and_reuse(self):
        self.exe.write_bytes(pe(path=b".\\runtime\\dx12\\"))
        self.fingerprint = player.digest(self.exe)
        folder = self.home/"runtime/dx12"
        self.assertEqual(dx.inspect(self.exe).folder, folder)
        self.assertFalse(folder.exists())
        self.assertTrue(self.prepare(allow_download=False))
        self.assertTrue(all(player.exact(folder/n, pin) for n, pin in self.pins.items()))
        before = (folder/dx.CORE).stat()
        self.package.unlink()
        self.assertFalse(self.prepare(allow_download=False))
        self.assertEqual((folder/dx.CORE).stat().st_mtime_ns, before.st_mtime_ns)
        self.download.assert_not_called()

    def test_microsoft_acquisition_then_offline_repair(self):
        self.package.unlink()
        with self.assertRaisesRegex(ValueError, "Runner setup"):
            self.prepare(allow_download=False)
        self.download.assert_not_called()

        def fetch(dest, stop, *, url, limit):
            self.assertEqual(url, source_player.AGILITY)
            self.assertTrue(url.startswith("https://api.nuget.org/"))
            dest.write_bytes(self.archive)
        self.download.side_effect = fetch
        self.assertTrue(self.prepare())
        self.assertTrue(dx.cache_ready())
        self.dll.write_bytes(b"damaged")
        self.assertTrue(dx.inspect(self.exe).replace)
        self.assertTrue(self.prepare(allow_download=False))
        self.dll.unlink()
        self.assertTrue(self.prepare(allow_download=False))
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(player.digest(self.exe), self.fingerprint)
        self.assertIsNone(dx.inspect(self.exe))

    def test_system_runtime_satisfies_request_without_local_install(self):
        for version in (620, 625):
            self.system.return_value = version
            self.assertFalse(self.prepare())
        self.assertFalse(self.folder.exists())

    def test_foreign_dll_is_preserved_including_wrong_sdk_or_corruption(self):
        self.folder.mkdir()
        for data, why in ((pe(616, core=True), "version mismatch"), (b"bad", "Damaged"),
                          (pe(core=True)+b"extra", "integrity")):
            self.dll.write_bytes(data)
            with self.assertRaisesRegex(ValueError, why):
                self.prepare()
            self.assertEqual(self.dll.read_bytes(), data)

    def test_existing_official_core_without_notices_is_not_overwritten(self):
        self.folder.mkdir()
        self.dll.write_bytes(pe(core=True))
        self.assertFalse(self.prepare())
        self.assertEqual(list(self.folder.iterdir()), [self.dll])

    def test_replaced_foreign_object_not_owned(self):
        self.prepare()
        self.dll.rename(self.home/"old")
        self.dll.write_bytes(b"separate file")
        with self.assertRaisesRegex(ValueError, "Existing files were kept"):
            self.prepare()
        self.assertEqual(self.dll.read_bytes(), b"separate file")

    def test_rollback_of_interrupted_repair(self):
        self.prepare()
        self.dll.write_bytes(b"partial")
        with patch.object(dx, "_commit_no_replace") as mock:
            real = os.replace
            def fail_stage(p, dest):
                if p.name == dx.CORE:
                    raise OSError("interrupted")
                real(p, dest)
            mock.side_effect = fail_stage
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.prepare()
        self.assertEqual(self.dll.read_bytes(), b"partial")
        self.assertFalse(list(self.home.glob(".vf-graphics-*")))

    def test_changed_runner_and_invalid_archive_cannot_install(self):
        self.exe.write_bytes(pe()+b"updated")
        with self.assertRaisesRegex(ValueError, "runner changed"):
            self.prepare()
        self.exe.write_bytes(pe())
        self.package.write_bytes(b"invalid")
        self.assertFalse(dx.cache_ready())
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.prepare()
        self.assertFalse(self.folder.exists())
        self.assertFalse(list(self.home.glob(".vf-graphics-*")))

    def test_cancelled_and_conflicting_notice(self):
        with self.assertRaises(InterruptedError):
            dx.prepare(self.exe, self.fingerprint, print, lambda: True)
        self.folder.mkdir()
        notice = self.folder/"LICENSE.txt"
        notice.write_bytes(b"belongs to user")
        with self.assertRaisesRegex(ValueError, "notices conflict"):
            self.prepare()
        self.assertEqual(notice.read_bytes(), b"belongs to user")
        self.assertFalse(self.dll.exists())

    def test_unknown_generation_is_never_guessed(self):
        self.exe.write_bytes(pe(800))
        with self.assertRaisesRegex(ValueError, "800"):
            dx.inspect(self.exe)
        self.system.return_value = 801
        self.assertIsNone(dx.inspect(self.exe))
        self.download.assert_not_called()

    def test_invalid_export_and_traversal(self):
        self.assertIsNone(sdk_exports(b"unrelated file"))
        self.assertEqual(sdk_exports(pe(core=True), core=True), 620)
        with self.assertRaisesRegex(ValueError, "declaration"):
            sdk_exports(pe(path=b"x"*260))
        for value in (b"..\\x", b".\\..\\x", b"Z:\\foo", b"\\\\server\\share",
                      b"mods", b"folder :stream", b"foo//x", b"dir.\\x", b""):
            self.exe.write_bytes(pe(path=value))
            with self.assertRaisesRegex(ValueError, "Invalid Direct3D"):
                dx.inspect(self.exe)

    def test_hardlinked_core_is_never_repaired(self):
        self.folder.mkdir()
        target = self.home/"mine"
        target.write_bytes(b"mine")
        try:
            os.link(target, self.dll)
        except OSError:
            self.skipTest("volume has no hardlinks")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(target.read_bytes(), b"mine")

    def test_dependency_discovery_uses_actual_import_table(self):
        system = self.home/"OS"
        system.mkdir()
        self.exe.write_bytes(pe(imports=["MSVCP140.dll", "unrelated.dll"]))
        self.assertEqual(imported_libraries(self.exe.read_bytes()), ("msvcp140.dll", "unrelated.dll"))
        with patch.object(dx, "system_directory", return_value=system):
            with self.assertRaisesRegex(ValueError, "Visual C\\+\\+"):
                dx.prerequisites(self.exe)
            (system/"msvcp140.dll").write_bytes(pe(imports=["VCRUNTIME140_1.dll"]))
            with self.assertRaisesRegex(ValueError, "vcruntime140_1"):
                dx.prerequisites(self.exe)
            (self.home/"vcruntime140_1.dll").write_bytes(pe())
            dx.prerequisites(self.exe)
            (self.home/"msvcp140.dll").write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "Damaged"):
                dx.prerequisites(self.exe)
            self.exe.write_bytes(pe(imports=["D3D12.dll"]))
            with self.assertRaisesRegex(ValueError, "Windows"):
                dx.prerequisites(self.exe)

    def test_direct3d_diagnostics_do_not_blame_gpu_without_evidence(self):
        base = b"Could not initialize Direct3D 12 "
        for message, reason in ((b"0x887E0003", "Agility SDK"), (b"D3D12Core.dll missing", "Missing"),
                                (b"feature level too low", "feature level"), (b"driver too old", "driver"),
                                (b"Windows unsupported", "Windows"), (b"MSVCP140.dll not found", "Visual C++"),
                                (b"Agility SDK version mismatch", "Incompatible"), (b"other", "session log")):
            self.assertIn(reason, dx.diagnostic(base+message))
        self.assertNotIn("GPU", dx.diagnostic(base))
        self.assertEqual(dx.diagnostic(b"adapter failure 0x887E0003\ncreated D3D12 device"), "")

    def test_running_host_cancels_before_commit(self):
        calls = []
        def check():
            calls.append(1)
            if len(calls) == 2:
                raise ValueError("running game")
        with self.assertRaisesRegex(ValueError, "running game"):
            self.prepare(check_idle=check)
        self.assertFalse(self.dll.exists())
        self.assertFalse(list(self.home.glob(".vf-graphics-*")))

    def test_managed_inventory_can_require_local_copy_and_repair_notices(self):
        self.system.return_value = 625
        self.assertFalse(self.prepare())
        self.assertTrue(self.prepare(require_local=True, allow_download=False))
        before = self.dll.stat().st_ino
        (self.folder/"LICENSE.txt").unlink()
        self.assertTrue(self.prepare(require_local=True, allow_download=False))
        self.assertEqual(self.dll.stat().st_ino, before)
        self.assertTrue(player.exact(self.folder/"LICENSE.txt", self.pins["LICENSE.txt"]))

    def test_portable_sdl_layout_can_recover_without_a_shader_directory(self):
        from vehicle_runtime.runner_contract import layout_issue
        (self.home/"SDL3.dll").write_bytes(pe())
        self.assertEqual(layout_issue(self.exe, self.fingerprint), "")
        self.assertFalse(self.folder.exists())
        self.exe.write_bytes(pe(800))
        self.assertIn("800", layout_issue(self.exe, player.digest(self.exe)))

    def test_managed_path_follows_export_instead_of_brand(self):
        from vehicle_runtime import stock_player
        self.exe.write_bytes(pe(path=b"render/agility/"))
        with patch.object(stock_player, "_graphics", return_value={"agilityFiles": self.pins}):
            folder, spec = stock_player._managed_graphics(self.exe, "fixture")
            self.assertEqual(folder, Path("render/agility"))
            self.assertEqual(spec["agilityFiles"], self.pins)
            self.exe.write_bytes(pe(1000))
            with self.assertRaisesRegex(ValueError, "1000"):
                stock_player._managed_graphics(self.exe, "fixture")

    def test_foreign_windows_loader_and_stale_system_are_distinct(self):
        self.system.return_value = 0
        with patch.object(dx, "system_directory", return_value=self.home):
            with self.assertRaisesRegex(ValueError, "Update Windows"):
                dx.inspect(self.exe)
        self.download.assert_not_called()
