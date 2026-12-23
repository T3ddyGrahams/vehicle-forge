import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton
from main import Studio
from vehicle_runtime import runners


@patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
class RunnerPicker(unittest.TestCase):
    def test_browse_conflict_and_accept_without_recursion(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch("main.runners.detect"), \
                patch("workspace.HOME",Path(tmp).resolve()), patch.object(runners,"HOME",Path(tmp).resolve()):
            exe=Path(tmp)/"vodka.exe"
            exe.write_bytes(b"fixture")
            host=Studio()
            inspect=runners.inspect
            def detected(key, **kwargs):
                row=inspect(key, **kwargs)
                return dict(row,profile_id="pascalvodka-0.9.10",version="0.9.10",
                            name="PascalVODKA",recognized=True)
            def choose(dialog):
                version=dialog.findChild(QComboBox,"runnerVersion")
                profiles=dialog.findChild(QComboBox,"runnerProfile")
                buttons={b.text():b for b in dialog.findChildren(QPushButton)}
                changes=[]
                version.currentIndexChanged.connect(changes.append)
                version.setCurrentIndex(version.findData("vodka-0.7.7"))
                buttons["Add executable…"].click()
                self.assertEqual(version.currentData(),"vodka-0.7.7")
                self.assertFalse(buttons["Use detected version"].isHidden())
                self.assertFalse(buttons["Finish"].isEnabled())
                self.assertTrue(dialog.active.isEnabled())
                self.assertTrue(dialog.next.isEnabled())
                self.assertIn("prepare your selected build target",dialog.warning.text())
                key=profiles.currentData()
                version.setCurrentIndex(version.findData("pascalvodka-0.9.10"))
                self.assertTrue(buttons["Use detected version"].isHidden())
                version.setCurrentIndex(version.findData("vodka-0.8.1"))
                buttons["Use detected version"].click()
                self.assertEqual(version.currentData(),"pascalvodka-0.9.10")
                self.assertEqual(profiles.currentData(),key)
                self.assertEqual(len(changes),3)
                return 1
            with patch.object(runners,"inspect",side_effect=detected),patch.object(QDialog,"exec",choose), \
                    patch("workspace.QFileDialog.getOpenFileName",return_value=(str(exe),"")):
                host.runner_dialog()
            self.assertIsNone(runners.saved_target(host.runner_key))
            self.assertEqual(runners.inspect(host.runner_key)["abi"],0)
            host.deleteLater()
            app.processEvents()

    def test_target_is_separate_from_saved_profile(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch("main.runners.detect"), \
                patch("workspace.HOME", Path(tmp).resolve()), patch.object(runners, "HOME", Path(tmp).resolve()):
            exe = Path(tmp)/"vodka.exe"
            exe.write_bytes(b"not authorized")
            key = runners.add(exe)
            host = Studio()
            def choose(dialog):
                version = dialog.findChild(QComboBox, "runnerVersion")
                profiles = dialog.findChild(QComboBox, "runnerProfile")
                active = next(b for b in dialog.findChildren(QPushButton) if b.text()=="Set active runner")
                self.assertEqual(version.currentData(), "vodka-0.9.0")
                version.setCurrentIndex(version.findData("pascalvodka-0.9.10"))
                self.assertIsNone(profiles.currentData())
                self.assertFalse(active.isEnabled())
                profiles.setCurrentIndex(profiles.findData(key))
                self.assertTrue(active.isEnabled())
                self.assertEqual(active.text(),"Save for setup only")
                self.assertIn("No verified runner identity",dialog.warning.text())
                self.assertEqual(version.currentData(), "pascalvodka-0.9.10")
                version.setCurrentIndex(version.findData("vodka-0.9.0"))
                self.assertEqual(profiles.currentData(),key)
                version.setCurrentIndex(version.findData("pascalvodka-0.9.10"))
                return 1
            with patch.object(QDialog, "exec", choose):
                host.runner_dialog()
            self.assertEqual(host.runner_key, key)
            reopened = Studio()
            self.assertEqual(reopened.runner_key, key)
            self.assertEqual(runners.saved_target(key),"pascalvodka-0.9.10")
            self.assertTrue(runners.target_conflict(key,runners.inspect(key)))
            self.assertEqual(runners.inspect(key)["abi"], 0)
            for window in (host, reopened):
                window.deleteLater()
            app.processEvents()
