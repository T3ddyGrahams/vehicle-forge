import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton
import main
import project
import workspace_paths as paths
import workspace_storage as storage
import studio_recovery as recovery
from vehicle_runtime import library, package_storage


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base/"VehicleForge"
        for folder in ("Projects","Builds","Installed"):
            (self.home/folder).mkdir(parents=True)
        self.enterContext(patch.object(library,"HOME",self.home))
        self.prefs = QSettings(str(self.base/"prefs.ini"),QSettings.IniFormat)
        self.prefs.setValue("setupCompleted",True)
        self.prefs.sync()
        self.project = self.home/"Projects/car.vehicle"
        self.model = self.project.with_suffix(".glb")
        self.model.write_bytes(b"keep")
        project.save(self.project,dict(source=str(self.model)))
        self.dest = self.base/"external"

    def dialog(self):
        d = recovery.Recovery(None,self.home,self.prefs)
        self.addCleanup(d.deleteLater)
        return d

    def test_folder_list_is_optional_and_cleanup_stays_visible(self):
        d = self.dialog()
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.show()
        self.assertFalse(d.tree.isVisibleTo(d))
        self.assertFalse(d.clean.isChecked())
        self.assertFalse(d.bindings.isChecked())
        self.assertFalse(d.apply.isDefault())
        d.clean.setChecked(True)
        self.assertTrue(d.review.isVisibleTo(d))
        self.assertIn("No temporary files", d.review.toPlainText())
        d.findChild(QToolButton,"disclosure").click()
        self.assertTrue(d.tree.isVisibleTo(d))
        self.assertTrue(d.review.isVisibleTo(d))
        d.tree.setCurrentItem(d.tree.topLevelItem(0))
        button=next(b for b in d.findChildren(QPushButton) if b.text()=="Open selected folder")
        with patch.object(recovery,"open_path") as reveal:
            button.click()
            reveal.assert_called_once_with(self.home)
        d.reject()
        self.assertTrue(self.prefs.contains("setupCompleted"))

    def test_return_to_appdata_rebases_project_and_keeps_package_store(self):
        storage.activate(self.home,self.dest,action="move")
        key = paths.state(self.home)["active"]
        returned = self.dest/"Builds"/(storage.STORE+key)/"reference"
        (returned/"vehicle").mkdir()
        for folder in self.dest.iterdir():
            original = self.home/folder.name
            if original.exists():
                original.rename(self.base/folder.name)
            folder.rename(original)
        self.assertRaises(ValueError,paths.root,self.home)
        storage.activate(self.home,self.home,action="open")
        self.assertEqual(project.load(self.project)["source"],str(self.model))
        self.assertTrue((package_storage.installed(self.home)/"vehicle").is_dir())
        self.assertEqual(paths.root(self.home),self.home)

    def test_bad_settings_cancel_then_reset(self):
        cfg = self.home/paths.SETTINGS
        cfg.write_bytes(b"{broken")
        d = self.dialog()
        d.reject()
        self.assertEqual(cfg.read_bytes(),b"{broken")
        self.assertTrue(self.prefs.contains("setupCompleted"))
        d = self.dialog()
        d.apply.click()
        self.assertTrue(d.result())
        self.assertFalse(self.prefs.contains("setupCompleted"))
        self.assertEqual(paths.root(self.home),self.home)
        self.assertEqual(next((self.home/"ResetBackups").glob("*/workspace-v1.json")).read_bytes(),b"{broken")
        self.assertEqual(self.model.read_bytes(),b"keep")

    def test_offline_location_and_opt_in_cleanup(self):
        storage.activate(self.home,self.dest,action="move")
        self.dest.rename(self.base/"offline")
        shader = self.home/"cache/qtshadercache-test"/("e"*40)
        shader.parent.mkdir(parents=True)
        shader.write_bytes(b"generated")
        user = shader.with_name("notes.txt")
        user.write_bytes(b"keep")
        job = self.home/"Builds/tmp01234567/job.json"
        job.parent.mkdir()
        project.save(job,{"action":"compile"})
        d = self.dialog()
        self.assertFalse(d.cleanup)
        d.clean.click()
        self.assertIn(str(shader),d.review.toPlainText())
        self.assertIn(str(job),d.review.toPlainText())
        shader.write_bytes(b"changed after confirmation preview")
        _,skipped,_ = recovery.reset(self.home,self.prefs,True,False,d.files,d.cleanup)
        self.assertIn(shader,skipped)
        self.assertFalse(job.exists())
        self.assertEqual(user.read_bytes(),b"keep")
        self.assertTrue((self.base/"offline/Projects/car.vehicle").is_file())
        self.assertEqual(paths.root(self.home),self.home)

    def test_failed_reset_restores_bindings_and_preferences(self):
        binding=self.home/"multi-host.json"
        project.save(binding,dict(process="test.exe"))
        selected=self.home/"active-runner.json"
        project.save(selected,dict(profile="a"*24))
        d=self.dialog()
        self.assertNotIn(binding,d.files)
        d.bindings.click()
        with patch("vehicle_runtime.reference_host.idle"), patch.object(storage,"restore_home",side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                recovery.reset(self.home,self.prefs,True,True,d.files,{})
        self.assertEqual(project.load(selected)["profile"],"a"*24)
        self.assertTrue(binding.exists())
        self.assertTrue(self.prefs.value("setupCompleted",type=bool))
        self.assertTrue(self.model.exists())
