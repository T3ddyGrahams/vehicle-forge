"""Exercise ordinary Studio controls without starting a game or an audio device."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
import main
import project
from engine_panel import EngineDialog
from engine_sound.settings import MODE, SYNTH
from engine_sound.__main__ import project_engine


class EngineUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch("main.runners.detect"):
            self.ui = main.Studio()
        self.addCleanup(self.ui.hide)
        self.ui.confirm_leave = lambda: True
        self.source = project.ROOT / "tests/fixtures/panel_vehicle/panel_vehicle.vehicle"
        self.assertTrue(self.ui.open(self.source))
        self.panel = self.ui.engine_panel

    def choose(self, key):
        combo = self.panel.mode
        combo.setCurrentIndex(combo.findData(key))
        combo.activated.emit(combo.currentIndex())

    def test_select_undo_redo_save_reload_and_restore_profile(self):
        ui = self.ui
        self.assertEqual(self.panel.mode.currentData(), "donor")
        self.panel.apply({}, "motor")
        ui.doc.setdefault("extras", {})["engine"] = {"cylinders": 6, "redline_rpm": 7200}
        self.choose(SYNTH)
        self.assertEqual(ui.p["fit"]["native_audio"], "motor")
        self.assertEqual(ui.p["config"]["engine"]["cylinders"], 6)
        self.assertIn("fallback", ui.audio_summary.text())
        ui.view.history(False)
        self.assertNotIn(MODE, ui.p["config"])
        ui.view.history(True)
        self.assertEqual(self.panel.mode.currentData(), SYNTH)
        settings, profile = self.panel.snapshot()
        settings["engine"]["displacement_l"] = 3.7
        self.panel.apply(settings, profile)
        self.choose("donor")
        self.choose(SYNTH)
        self.assertEqual(self.panel.snapshot(), (settings, profile))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"saved.vehicle"
            ui.sync()
            project.save(path, ui.p)
            self.assertTrue(ui.open(path))
            self.assertEqual(self.panel.snapshot(), (settings, profile))
            self.assertEqual(project_engine(path), (ui.p["model"], settings["engine"]))
            self.assertTrue(ui.open(self.source))
            self.assertEqual(self.panel.mode.currentData(), "donor")
            self.assertIsNone(self.panel.snapshot()[1])

    def test_draft_controls_and_reset_do_not_change_project_until_accepted(self):
        self.choose(SYNTH)
        initial = deepcopy(self.ui.p)
        dlg = EngineDialog(self.ui, self.ui.p["model"], initial["config"]["engine"], {"cylinders": 6})
        self.addCleanup(dlg.close)
        dlg.change("layout", (8, "v"))
        dlg.change("aspiration", "turbocharged")
        dlg.fields["boost_bar"].setValue(1.45)
        self.assertEqual(dlg.raw["boost_bar"], 1.45)
        dlg.change("aspiration", "naturally_aspirated")
        self.assertNotIn("boost_bar", dlg.raw)
        dlg.rev(True)
        self.assertEqual(dlg.controls().throttle, 1)
        self.assertEqual(dlg.controls().rpm, dlg.rpm.maximum())
        dlg.rev(False)
        self.assertEqual(dlg.controls().throttle, 0)
        dlg.volume.setValue(20)
        self.assertEqual(dlg.controls().gain, .2)
        with patch("engine_panel.Audition") as ctor:
            dlg.start()
            dlg.rev(True)
            self.assertEqual(ctor.return_value.controls.throttle, 1)
            dlg.idle()
            self.assertEqual(ctor.return_value.controls.rpm, dlg.rpm.minimum())
            dlg.reset()
            ctor.return_value.close.assert_called_once()
            self.assertFalse(dlg.timer.isActive())
        self.assertEqual(dlg.raw["cylinders"], 6)
        self.assertEqual(initial, self.ui.p)

    def test_missing_optional_module_keeps_settings_editable(self):
        self.choose(SYNTH)
        with patch("engine_panel.preview_issue", return_value="Missing preview module"):
            dlg = EngineDialog(self.ui, "test_model", self.ui.p["config"]["engine"], {})
        self.addCleanup(dlg.close)
        self.assertIn("Missing", dlg.status.text())
        self.assertFalse(dlg.play.isEnabled())
        self.assertFalse(dlg.rpm.isEnabled())
        self.assertTrue(dlg.fields["redline_rpm"].isEnabled())
        self.assertTrue(dlg.confirm.isEnabled())

    def test_preview_cancelled_on_mode_switch_and_project_change(self):
        self.choose(SYNTH)
        for action in (lambda: self.choose("donor"), lambda: self.ui.open(self.source)):
            dlg = EngineDialog(self.ui, "test_model", self.ui.p["config"]["engine"], {})
            self.panel.dialog = dlg
            with patch("engine_panel.Audition") as ctor:
                dlg.start()
                action()
                ctor.return_value.close.assert_called_once()
                self.assertIsNone(dlg.worker)
                self.assertFalse(dlg.timer.isActive())
            self.panel.dialog = None
            self.choose(SYNTH)
