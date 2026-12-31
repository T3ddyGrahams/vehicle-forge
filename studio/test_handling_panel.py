"""Edits go through the ordinary profile and undo paths. No runner or game required."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from drive_profiles import Profile
from handling_panel import snapshot
import main
from project_sections import Page


class HandlingEditorTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        with patch("main._verify_offline",True):
            self.ui=ui=main.Studio()
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        ui.backup.stop()
        self.addCleanup(ui.deleteLater)
        self.addCleanup(ui.hide)
        ui.open(main.ROOT/"examples/kiri86/kiri86.vehicle")
        ui.navigate(Page.HANDLING)
        self.panel=ui.handling_panel

    def test_exact_unedited_overrides_survive_and_each_gesture_is_one_edit(self):
        ui,panel=self.ui,self.panel
        original={"fMass":1660,"fSteeringLock":.513222229458,"fSuspensionRaise":.00052489}
        ui.p["fit"].update(private_handling_info=True,handling_overrides=deepcopy(original))
        panel.reload()
        ui.sync()
        self.assertEqual(original,ui.p["fit"]["handling_overrides"])
        ui.p["fit"]["native_audio"]="unchanged"
        ctl=panel.edits["fSuspensionRaise"][1]
        old=deepcopy(ui.p["fit"])
        ctl.slider.setSliderDown(True)
        for t in (298,300,370):
            ctl.slider.setValue(t)
            ui.sync()
            self.assertEqual(old,ui.p["fit"])
        ctl.slider.setSliderDown(False)
        self.assertEqual(len(ui.edits),1)
        self.assertAlmostEqual(ui.p["fit"]["handling_overrides"]["fSuspensionRaise"],.0185)
        ui.view.history(False)
        ui.sync()
        self.assertEqual(ui.p["fit"],old)
        ui.view.history(True)
        ctl.reset.click()
        self.assertNotIn("fSuspensionRaise",ui.p["fit"]["handling_overrides"])
        self.assertEqual(ui.p["fit"]["handling_overrides"]["fSteeringLock"],original["fSteeringLock"])
        ui.p["fit"]["native_audio"]="kept"
        ui.view.history(False)
        self.assertEqual(ui.p["fit"]["native_audio"],"kept")

    def test_independent_profile_preserves_values_outside_the_edit_range(self):
        ui,panel=self.ui,self.panel
        state=dict(private_handling_info=True,handling_profile="new_profile",handling_overrides={"fMass":1972.12345678})
        panel.apply(state)
        profile=Profile("new_profile",2,2135,.71,.45,.4,.14,9,(),None)
        with patch("drive_profiles.require",return_value=profile) as read:
            panel.inspect()
            read.assert_called_once_with("new_profile")
        self.assertTrue(panel.edits["fSuspensionRaise"][1].isHidden())
        self.assertTrue(panel.edits["fEngineInertia"][1].isHidden())
        self.assertFalse(panel.edits["fMass"][1].isHidden())
        ui.sync()
        self.assertEqual(snapshot(ui.p["fit"]),state)
        field=panel.edits["fMass"][1]
        field.reset.click()
        self.assertTrue(field.isHidden())
        self.assertNotIn("handling_overrides",ui.p["fit"])
        ui.view.history(False)
        self.assertEqual(snapshot(ui.p["fit"]),state)
        self.assertFalse(field.isHidden())

    def test_empty_status_rows_and_internal_fields_stay_out_of_initial_view(self):
        ui=self.ui
        ui.navigate(Page.OVERVIEW)
        ui.show()
        self.app.processEvents()
        self.assertFalse(ui.fields["model"].isVisible())
        self.assertTrue(ui.fields["name"].isVisible())
        self.assertFalse(ui.import_health.isVisible())
        ui.navigate(Page.IMPORT)
        self.assertFalse(ui.resource_path.isVisible())
        self.assertIn("kiri86.glb",ui.resource_path.text())
        ui.navigate(Page.BUILD)
        self.assertFalse(ui.requirements.isVisible())
        ui.requirements.setText("Check the selected folder.")
        self.assertTrue(ui.requirements.isVisible())
        self.assertNotIn(" · ",ui.runner_target.text())
        self.assertNotIn(" · ",ui.status.text())
        self.assertNotIn(" · ",ui.stats.text())
