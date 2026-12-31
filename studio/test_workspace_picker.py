"""Exercise Settings controls with a disposable user profile."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMessageBox, QPushButton
from main import Studio
import workspace_paths
from vehicle_runtime import library


class WorkspacePicker(unittest.TestCase):
    def test_confirm_create_copy_cancel_and_reopen(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch("main.runners.detect"):
            home = Path(tmp).resolve()/"VehicleForge"
            for name in ("Projects","Builds","Installed"):
                (home/name).mkdir(parents=True)
            (home/"Projects/demo.txt").write_text("keep")
            host = Studio()
            dest = home.parent/"Ä 車"/"nested"
            moved = home.parent/"moved"

            execute = QDialog.exec
            def visit(path, label):
                def select(dialog):
                    if dialog.windowTitle() == "Workspace storage":
                        return execute(dialog)  # Run the real background task event loop.
                    folder = dialog.findChild(QComboBox,"workspaceLocation")
                    if folder:
                        folder.setEditText(str(path))
                        return QDialog.Accepted
                    if isinstance(dialog,QMessageBox):
                        return QDialog.Rejected  # Keep the original workspace data.
                    self.assertEqual(dialog.objectName(),"workspaceConfirmation")
                    controls = {b.text():b for b in dialog.findChildren(QPushButton)}
                    self.assertIn("Cancel",controls)
                    for name in ("Copy and keep originals", "Use an empty workspace", "Move existing workspace…"):
                        self.assertEqual(name in controls, label!="Open existing workspace")
                    controls[label].click()
                    return dialog.result()
                previous = workspace_paths.location(home)
                with patch.object(QDialog,"exec",select):
                    host.settings_dialog()
                self.assertEqual(workspace_paths.root(home),previous if label=="Cancel" else path)

            with patch("workspace.HOME",home), patch.object(library,"HOME",home), \
                    patch("workspace_storage.cleanup_idle"), \
                    patch.object(QMessageBox,"warning",side_effect=AssertionError):
                visit(dest,"Cancel")
                self.assertFalse(dest.exists())
                visit(dest,"Copy and keep originals")
                self.assertEqual((dest/"Projects/demo.txt").read_text(),"keep")
                dest.rename(moved)
                visit(moved,"Open existing workspace")
                visit(home,"Open existing workspace")
                visit(dest,"Use an empty workspace")
                self.assertFalse((dest/"Projects/demo.txt").exists())
                visit(moved,"Open existing workspace")
                self.assertEqual((moved/"Projects/demo.txt").read_text(),"keep")
            host.deleteLater()
            app.processEvents()
