"""Exercise the same wheel anchor paths from buttons, tree, guides and history."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import main
from project_sections import Page


class WheelControls(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        with patch("main._verify_offline",True):
            self.ui=u=main.Studio()
        u.setAttribute(Qt.WA_DontShowOnScreen)
        u.backup.stop()
        self.addCleanup(u.deleteLater)
        self.addCleanup(u.hide)
        u.open(main.ROOT/"examples/kiri86/kiri86.vehicle")
        self.before=deepcopy(u.p["config"]["wheels"])
        u.navigate(Page.WHEELS)
        u.guides.setChecked(True)
        self.panel=u.wheel_panel

    def test_guide_reuse_is_limited_to_the_active_unchanged_source(self):
        import anchor_editor as editor
        u=self.ui
        cfg=u.p["config"]
        with patch.object(editor,"inspect_scene",wraps=editor.inspect_scene) as measure:
            u.navigate(Page.INTERIOR)
            u.navigate(Page.WHEELS)
            measure.assert_not_called()
            cfg["wheels"]["rf"]["point"][1]+=.02
            editor._source_report(u,cfg)
            cfg["orientation"]=[0.,1.,0.,0.]
            editor._source_report(u,cfg)
            self.assertEqual(measure.call_count,2)
            u.open(main.ROOT/"examples/kiri86/kiri86.vehicle",confirmed=True)
            u.navigate(Page.WHEELS)
            self.assertGreater(measure.call_count,2)

    def test_inline_feedback_does_not_show_a_window_while_being_created(self):
        from editor_widgets import TaskHint, InfoRows
        hint=TaskHint("Check wheels")
        facts=InfoRows()
        facts.set_rows([("Size","4 m")])
        self.assertFalse(hint.isVisible())
        self.assertFalse(facts.isVisible())
        for widget in (hint,facts):
            self.addCleanup(widget.deleteLater)
            widget.setParent(self.ui)
        hint.clear()
        hint.setText("Ready")
        self.assertFalse(hint.isHidden())

    def test_roundtrip_preserves_every_local_coordinate_and_does_not_reload_mesh(self):
        u,p=self.ui,self.panel
        view=u.view
        scene=view.parts
        self.assertEqual(set(p.buttons), set(view._active_targets()))
        for key,b in p.buttons.items():
            b.click()
            self.assertEqual(key,view.selected)
            old=view.read_value().copy()
            field=p.fields[1]
            field.slider.setSliderDown(True)
            for x in (100,360,600):
                field.slider.setValue(x)
            field.slider.setSliderDown(False)
            self.assertEqual(len(u.edits),1)
            u.sync()
            self.assertAlmostEqual(field.field.value(),20.)
            np.testing.assert_allclose(view.read_value()-old,[0,20*p.units[1],0],atol=1.e-9)
            self.assertIs(scene,view.parts)
            u.edit_history(False)
            u.sync()
            self.assertEqual(self.before,u.p["config"]["wheels"])
            u.edit_history(True)
            field.reset.click()
            np.testing.assert_allclose(view.read_value(),old,atol=1.e-9)
            u.edit_history(False)
            u.edit_history(False)

    def test_visible_controls_track_tree_and_conversion_without_implicit_edits(self):
        u,p=self.ui,self.panel
        u.tree.clearSelection()
        u.anchor_items["rr"].setSelected(True)
        self.assertTrue(p.buttons["rr"].isChecked())
        p.side.click()
        self.assertEqual(u.camera_picker.currentText(),"Right")
        self.assertEqual(self.before,u.p["config"]["wheels"])
        with patch.object(u.prefs,"value",return_value="imperial"):
            p.draw(*p.frame)
        self.assertEqual(p.fields[0].field.suffix()," in")
        start=u.view.read_value().copy()
        p.fields[0].field.setValue(.5)
        self.assertAlmostEqual(u.view.read_value()[0]-start[0],.0127*u.view.seat_units[0])
        u.navigate(Page.OVERVIEW)
        u.edit_history(False)
        u.sync()
        self.assertEqual(self.before,u.p["config"]["wheels"])

    def test_identical_autofit_does_not_interrupt_and_replacement_can_be_declined(self):
        p=self.panel
        with patch("wheel_panel.QMessageBox") as ask:
            self.assertTrue(p.confirm_fit(self.before,False,"details"))
            ask.assert_not_called()
            self.assertFalse(p.confirm_fit(self.before,True,"details"))
            changed=deepcopy(self.before)
            changed["rf"]["point"][1]+=.25
            self.assertFalse(p.confirm_fit(changed,False,"details"))
            self.assertEqual(ask.return_value.exec.call_count,2)
            self.assertEqual(self.before,self.ui.p["config"]["wheels"])
