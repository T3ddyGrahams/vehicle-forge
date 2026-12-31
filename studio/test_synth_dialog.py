"""Exercise the real dialog and generated-sample interface without opening an audio device."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QBoxLayout, QWidget

from engine_panel import EngineDialog
from engine_sound import design
from engine_sound.levels import PCMFeed
from engine_sound.settings import automatic
from synth_presets import engine_presets


class Presets(unittest.TestCase):
    def test_existing_templates_lend_only_supported_engine_inputs(self):
        presets = list(engine_presets())
        self.assertEqual({key for key, _, _ in presets}, {"flat6", "v8_turbo", "v10"})
        for key, _, values in presets:
            with self.subTest(template=key):
                source = design.read_json(design.TEMPLATES / (key + ".json"))["engine"]
                self.assertEqual({k: values[k] for k in source}, source)
                sound = design.draft("test_engine", values)
                design.check(sound)
                self.assertEqual(sound["engine"]["layout"], values["layout"])
                self.assertEqual(sound["engine"]["aspiration"], values["aspiration"])
                self.assertIn("torque_nm", sound["estimated"])
                self.assertEqual("boost_bar" in sound["estimated"], key == "v8_turbo")

    def test_missing_incomplete_and_conflicting_templates_are_skipped(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(design, "TEMPLATES", Path(temp)):
            (Path(temp)/"v8_turbo.json").write_text('{"engine":{"cylinders":8}}', encoding="utf-8")
            (Path(temp)/"flat6.json").write_text('{"engine":{"cylinders":6,"layout":"inline",'
                                                 '"displacement_l":2,"redline_rpm":6000}}', encoding="utf-8")
            self.assertEqual(list(engine_presets()), [])


class EngineDraft(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.parent = QWidget()
        self.parent.prefs = QSettings(str(Path(folder.name)/"test.ini"), QSettings.IniFormat)
        self.addCleanup(self.parent.deleteLater)

    def dialog(self, source, data=None, issue=""):
        with patch("engine_panel.preview_issue", return_value=issue):
            dlg = EngineDialog(self.parent, "test_engine", automatic(source) if data is None else data, source)
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.show()
        self.addCleanup(dlg.reject)
        self.app.processEvents()
        return dlg

    def choose(self, dlg, key):
        index = dlg.presets.findData(key)
        self.assertGreaterEqual(index, 0)
        dlg.presets.setCurrentIndex(index)
        dlg.presets.activated.emit(index)

    def test_preset_manual_edits_and_origin_resets_remain_draft_only(self):
        source = {"cylinders": 6, "redline_rpm": 7460}
        data = dict(automatic(source), exhaust="sport")
        saved = deepcopy(data)
        dlg = self.dialog(source, data)
        self.assertEqual(dlg.evidence["layout"].text(), "Mixed")
        self.assertEqual(dlg.evidence["redline_rpm"].text(), "Source")
        self.assertEqual(dlg.evidence["exhaust"].text(), "Project")
        self.choose(dlg, "v8_turbo")
        self.assertTrue(dlg.fields["boost_bar"].isVisible())
        self.assertEqual(dlg.evidence["aspiration"].text(), "Preset")
        self.assertEqual(dlg.evidence["torque_nm"].text(), "Estimate")
        dlg.fields["torque_nm"].setValue(650)
        self.assertEqual(dlg.evidence["torque_nm"].text(), "Edit")
        self.assertEqual(dlg.presets.currentText(), "Custom settings")
        dlg.editors["torque_nm"].reset.click()
        self.assertNotIn("torque_nm", dlg.raw)
        dlg.editors["redline_rpm"].reset.click()
        self.assertEqual(dlg.raw["redline_rpm"], 7460)
        dlg.fields["boost_bar"].setValue(1.6)
        dlg.restore_buttons["aspiration"].click()
        self.assertNotIn("boost_bar", dlg.raw)
        self.assertFalse(dlg.fields["boost_bar"].isVisible())
        dlg.undo.click()
        self.assertEqual(dlg.raw["boost_bar"], 1.6)
        dlg.redo.click()
        self.assertNotIn("boost_bar", dlg.raw)
        dlg.reset_all.click()
        self.assertEqual(dlg.raw, automatic(source))
        self.choose(dlg, "current")
        self.assertEqual(dlg.raw, saved)
        self.assertEqual(saved, data)

    def test_one_drag_is_one_edit_and_preserves_implicit_estimates(self):
        dlg = self.dialog({})
        editor = dlg.editors["idle_rpm"]
        self.assertFalse(editor.reset.isEnabled())
        editor.slider.setSliderDown(True)
        for pos in (111, 226, 318):
            editor.slider.setValue(pos)
        self.assertNotIn("idle_rpm", dlg.raw)
        self.assertEqual(dlg.history.count(), 0)
        editor.slider.setSliderDown(False)
        self.assertEqual(dlg.history.count(), 1)
        self.assertEqual(dlg.raw["idle_rpm"], editor.field.value())
        self.assertEqual(dlg.rpm.minimum(), editor.field.value())
        self.assertTrue(editor.reset.isEnabled())
        dlg.undo.click()
        self.assertNotIn("idle_rpm", dlg.raw)
        self.assertFalse(editor.reset.isEnabled())
        dlg.redo.click()
        self.assertIn("idle_rpm", dlg.raw)
        dlg.live[dlg.volume].slider.setValue(17)
        self.assertEqual(dlg.controls().gain, .17)
        self.assertEqual(dlg.history.count(), 1)

    def test_signal_scope_and_session_lifetime_are_connected(self):
        dlg = self.dialog({})
        with patch("engine_panel.Audition") as worker:
            feed = worker.return_value.levels = PCMFeed(48000)
            worker.return_value.start.side_effect = lambda: self.assertIs(dlg.scope._feed, feed)
            dlg.play.click()
            self.assertIsNone(dlg.scope.frame)
            feed.push(np.array([[.25, .75], [-.5, .25]], dtype=np.float32), rpm=2480)
            dlg.scope.refresh()
            self.assertEqual((dlg.scope.frame.peak, dlg.scope.frame.rpm), (.75, 2480))
            dlg.live[dlg.load].slider.setValue(60)
            self.assertEqual(worker.return_value.controls.throttle, .6)
            dlg.halt.click()
            worker.return_value.close.assert_called_once()
            self.assertIsNotNone(dlg.scope.frame)
            self.assertFalse(dlg.scope.timer.isActive())
            dlg.play.click()
            self.choose(dlg, "flat6")
            self.assertEqual(worker.return_value.close.call_count, 2)
            self.assertIsNone(dlg.scope.frame)
            self.assertFalse(dlg.timer.isActive())
            self.assertFalse(dlg.scope.timer.isActive())

    def test_damaged_draft_does_not_replace_project_or_suggest_preview_availability(self):
        data = {"cylinders": 6, "redline_rpm": -1}
        dlg = self.dialog({}, data, issue="Preview unavailable")
        self.assertFalse(dlg.confirm.isEnabled())
        self.assertFalse(dlg.scope.isVisible())
        dlg.reset_all.click()
        self.assertTrue(dlg.confirm.isEnabled())
        self.assertFalse(dlg.play.isEnabled())
        self.assertFalse(dlg.scope.isVisible())
        self.assertIn("Preview unavailable", dlg.status.text())
        dlg.undo.click()
        self.assertFalse(dlg.confirm.isEnabled())
        self.assertEqual(dlg.raw, data)

    def test_startup_error_is_visible_and_worker_is_released(self):
        dlg = self.dialog({})
        with patch("engine_panel.Audition") as worker:
            worker.return_value.start.side_effect = RuntimeError("Unavailable device")
            dlg.play.click()
            self.assertIn("Unavailable device", dlg.status.text())
            self.assertTrue(dlg.status.isVisible())
            self.assertIsNone(dlg.worker)
            worker.return_value.close.assert_called_once()
            self.assertFalse(dlg.timer.isActive())
            self.assertTrue(dlg.play.isEnabled())

    def test_narrow_dialog_stacks_without_horizontal_scroll(self):
        dlg = self.dialog({"cylinders": 8, "aspiration": "turbocharged"})
        for width, direction in ((460, QBoxLayout.TopToBottom), (960, QBoxLayout.LeftToRight)):
            dlg.resize(width, 440)
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(dlg.columns.direction(), direction)
            self.assertEqual(dlg.scroll.horizontalScrollBar().maximum(), 0)
            self.assertTrue(dlg.scope.isVisible())
            self.assertGreater(dlg.live[dlg.rpm].slider.width(), 40)
