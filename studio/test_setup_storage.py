"""Exercise the actual Studio controls without interacting with the user's desktop."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

import main
import game_resources
import runner_setup
import storage_review
import workspace
import workspace_storage
from vehicle_runtime import runners, library


class SetupAndStorage(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root/"VehicleForge"
        self.home.mkdir()
        self.window = QWidget()
        self.window.runner_key = runners.REFERENCE
        self.addCleanup(self.window.deleteLater)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(runners, "HOME", self.home))
        self.enterContext(patch.object(library, "HOME", self.home))
        self.enterContext(patch.object(game_resources, "home", return_value=self.home))
        self.enterContext(patch("vehicle_runtime.platform_support.IS_WINDOWS", True))
        self.enterContext(patch.object(runner_setup, "resources", return_value=("", "")))

    def test_pascal_picker_update_and_diagnostics(self):
        folder = self.root/"Install"/"Nested"
        (folder/"shader-replace").mkdir(parents=True)
        (folder/"README.md").write_text("# PascalVODKA")
        exe = folder/"vodka.exe"
        dlg = runner_setup.RunnerSetup(self.window, self.home, automatic=True)
        self.addCleanup(dlg.deleteLater)
        with patch.object(dlg, "prepare_player") as prepare, patch.object(dlg,"prepare_source") as build:
            for version in ("0.9.14", "1.1.1"):
                exe.write_bytes(b"MZ"+bytes(58)+struct.pack("<I4sH",64,b"PE\0\0",0x8664)+version.encode())
                (folder/"CHANGELOG.md").write_text("## "+version)
                if version == "0.9.14":
                    dlg.scan_folder(str(folder.parent))
                    self.assertTrue(dlg.worker.wait(15000))
                    self.app.processEvents()
                else:
                    dlg.rescan()
                self.assertIsNone(dlg.worker)
                self.assertIn("PascalVODKA "+version, dlg.warning.text())
                self.assertIn("Experimental", dlg.warning.text())
                self.assertIn("SHA-256", dlg.details.text())
                self.assertEqual(dlg.next.text(), "Choose another folder")
                self.assertFalse(dlg.finish.isEnabled())
            empty = self.root/"empty"
            empty.mkdir()
            dlg.scan_folder(str(empty))
            self.assertTrue(dlg.worker.wait(15000))
            self.app.processEvents()
            self.assertIn("No runner executable", dlg.warning.text())
            self.assertIsNone(dlg.key)
            self.assertFalse(dlg.finish.isEnabled())
            self.assertEqual(len(runners.profiles()), 2)
            prepare.assert_not_called()
            build.assert_not_called()

    def test_legacy_repair_requires_confirmation(self):
        folder = self.home/"Compiler"/"old"
        folder.mkdir(parents=True)
        archive = folder/"dependency.zip"
        archive.write_bytes(b"fixture")
        target = self.root/"Custom"
        workspace_storage.activate(self.home, target, action="copy")
        seen = []
        def answer(box):
            seen.append(box.text())
            if len(seen) == 1:
                self.assertEqual(box.defaultButton().text(), "Keep originals")
            if len(seen) == 2:
                next(b for b in box.buttons() if b.text()=="Remove verified copies").click()
        with patch.object(workspace_storage, "cleanup_idle"), patch.object(QMessageBox, "exec", answer):
            storage_review.review_previous(self.window, self.home, self.home, target)
            self.assertTrue(archive.exists())
            storage_review.review_previous(self.window, self.home, self.home, target)
        self.assertIn("Removed 1 files and 2 empty folders", seen[-1])
        self.assertTrue((target/"Compiler/old/dependency.zip").is_file())
        self.assertFalse((self.home/"Compiler").exists())

    def test_move_copy_open_and_empty_are_separate(self):
        for mode in ("move", "copy", "open", "create"):
            def choose():
                dialog = self.app.activeModalWidget()
                button = dialog.findChild(QPushButton, "workspace_"+mode)
                if button:
                    button.click()
                else:
                    dialog.reject()
            QTimer.singleShot(0, choose)
            self.assertEqual(workspace.workspace_choice(self.window,self.root/"Other",mode=="open"),mode)
