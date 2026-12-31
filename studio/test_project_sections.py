"""Private, headless Studio routes. No runner, network, game installation or desktop input."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QScrollArea

import main
from automotive import plan
from engine_sound.settings import SYNTH, gameplay_note
from material_edits import PAINT_FINISHES, apply
from project_sections import GROUPS, Page, ROW, SECTIONS
from selection_menu import populate, targets


class ProjectSections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for setting in (patch("main._verify_offline", True), patch("workspace.HOME", home),
                        patch("studio_library.HOME", home),
                        patch("activity.read_task", lambda owner, title, action: action())):
            setting.start()
            self.addCleanup(setting.stop)
        self.ui = ui = main.Studio()
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        ui.backup.stop()
        self.addCleanup(ui.deleteLater)
        self.addCleanup(ui.hide)
        self.assertTrue(ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle"))

    def test_read_only_navigation_keeps_legacy_seats_and_no_spurious_save_prompt(self):
        ui=self.ui
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"seats.vehicle"
            vehicle=deepcopy(ui.p)
            cfg=vehicle["config"]
            cfg.pop("apply_seat_anchors",None)
            cfg["seat_preview"]={"left":dict(position=[-.27,.4,0.],yaw=0.,confidence="Source seat joint")}
            path.write_text(json.dumps(vehicle),encoding="utf-8")
            self.assertTrue(ui.open(path,confirmed=True))
            self.assertTrue(ui.apply_seats.isChecked())
            ui.navigate(Page.INTERIOR)
            ui.navigate(Page.OVERVIEW)
            ui.update_status()
            self.assertEqual(ui.p,vehicle)
            with patch("main.QMessageBox.question",side_effect=AssertionError("unexpected save prompt")):
                self.assertTrue(ui.confirm_leave())
            ui.apply_seats.setChecked(False)
            ui.sync()
            self.assertIs(ui.p["config"]["apply_seat_anchors"],False)
            ui.apply_seats.setChecked(True)
            ui.sync()
            self.assertEqual(ui.p["config"]["seat_preview"]["left"]["confidence"],"Automatic source joint")
            ui.seat_fields["left"].setText("-0.32, 0.4, 0.0, 0.0")
            ui.sync()
            self.assertEqual(ui.p["config"]["seat_preview"]["left"]["confidence"],"Manual")

    def test_context_help_tracks_current_page_and_searches_all_explanations(self):
        from editor_help import EditorHelp, TERMS, TOPICS
        ui = self.ui
        self.assertEqual(set(TOPICS), {s.page for s in SECTIONS})
        help_window = ui.term_help = EditorHelp(ui)
        help_window.setAttribute(Qt.WA_DontShowOnScreen)
        with patch.object(help_window, "raise_"), patch.object(help_window, "activateWindow"):
            ui.help_button.click()
            self.assertTrue(help_window.isVisible())
            ui.navigate(Page.WHEELS)
            self.assertEqual(help_window.title.text(), ui.heading.text())
            self.assertIs(help_window.list.itemAt(0).widget(), help_window.entries["Wheel anchor"])
            self.assertIn(TERMS["Wheel anchor"], ui.help_button.toolTip())
            help_window.search.setText("specular")
            self.assertFalse(help_window.entries["Specular map"].isHidden())
            self.assertTrue(help_window.entries["Wheel anchor"].isHidden())
            self.assertEqual(help_window.list.count(), len(TERMS)+1)
            help_window.search.setText("nothinghere")
            self.assertFalse(help_window.empty.isHidden())
        help_window.close()

    def test_status_uses_current_mesh_and_never_promises_a_gameplay_result(self):
        ui = self.ui
        ui.update_status()
        count = sum(len(part[-1]) for part in ui.view.parts)//3
        self.assertIn(f"{count:,} triangles", ui.stats.text())
        self.assertEqual(ui.stats.toolTip(), ui.lod_info.text())
        self.assertEqual(ui.lod_label.toolTip(), ui.lod.toolTip())
        ui.import_health.setText("Review this issue")
        ui.import_health.setProperty("diagnosticState", "blocked")
        ui.update_status()
        self.assertIn("Review this issue", ui.status.text())
        self.assertEqual(ui._status_key, "error-warning")
        ui.import_snapshot="different"
        ui.update_status()
        self.assertNotIn("Review this issue", ui.status.text())
        self.assertIn("Saved", ui.status.text())
        self.assertNotIn("Gameplay", ui.status.text())

    def test_grouped_and_compact_navigation_preserve_legacy_diagnostic_routes(self):
        ui = self.ui
        self.assertEqual([name for name, _ in GROUPS], ["Project", "Appearance", "Vehicle", "Output"])
        self.assertEqual([section.label for section in SECTIONS], [
            "Overview", "Import & Geometry", "Materials", "Lighting", "Wheels & Suspension",
            "Interior & Seats", "Doors & Panels", "Windows & Glass", "Damage & Collision",
            "Physics & Handling", "Engine Sound", "Donor Vehicle", "Build & Install"])
        self.assertEqual(ui.nav.count(), len(SECTIONS))
        self.assertEqual(ui.section_picker.count(), len(SECTIONS) + 1)
        for i, section in enumerate(SECTIONS):
            with self.subTest(section=section.label):
                ui.nav.setCurrentRow(i)
                self.assertEqual(ui.active_section, section.page)
                self.assertEqual(ui.heading.text(), section.label)
                self.assertEqual(ui.section_picker.currentData(), section.page)
                self.assertIs(ui.tabs.currentWidget(), ui.page_widgets[section.panel])
                self.assertFalse(ui.nav.item(i).icon().isNull())
                self.assertTrue(ui.nav.item(i).toolTip())
        for legacy, parent in ((8, Page.IMPORT), (10, Page.BUILD)):
            ui.navigate(legacy)
            self.assertTrue(ui.deep_links[legacy].isChecked())
            self.assertEqual(ui.nav.currentRow(), ROW[parent])
        self.assertTrue(ui.page_widgets["Materials"].isAncestorOf(ui.paint_choice))
        self.assertTrue(ui.page_widgets["Materials"].isAncestorOf(ui.livery_choice))
        self.assertTrue(ui.page_widgets["Engine Sound"].isAncestorOf(ui.engine_panel.mode))
        self.assertFalse(ui.page_widgets["Handling"].isAncestorOf(ui.audio_summary))

    def test_compact_rail_shares_destinations_including_scene_and_focus_mode(self):
        ui = self.ui
        ui.resize(852,480)
        ui.show()
        for _ in range(3):
            self.app.processEvents()
        rail=ui.quick_rail
        self.assertIs(rail.model(),ui.section_picker.model())
        self.assertTrue(rail.isVisible())
        self.assertEqual(rail.verticalScrollBar().maximum(),0)
        self.assertEqual(rail.horizontalScrollBar().maximum(),0)
        for page in [Page.ENGINE,Page.OVERVIEW]:
            rail.clicked.emit(rail.model().index(ROW[page],0))
            self.assertEqual(ui.active_section,page)
            self.assertEqual(rail.currentIndex().row(),ui.nav.currentRow())
        rail.select(len(SECTIONS))
        self.app.sendEvent(rail,QKeyEvent(QEvent.KeyPress,Qt.Key_Return,Qt.NoModifier))
        self.assertTrue(ui.left.isVisible())
        rail.clicked.emit(rail.model().index(ROW[Page.BUILD],0))
        self.assertTrue(ui.inspector.isVisible())
        ui.full_view()
        self.assertFalse(rail.isVisible())
        ui.full_view()
        self.assertTrue(rail.isVisible())
        ui.resize(1280,720)
        self.app.processEvents()
        self.assertFalse(rail.isVisible())
        self.assertTrue(ui.nav.isVisible())

    def test_short_inspector_keeps_one_set_of_light_actions_visible(self):
        ui=self.ui
        ui.resize(852,480)
        ui.show()
        ui.navigate(Page.LIGHTING)
        for _ in range(3):self.app.processEvents()
        sim=ui.lighting.simulator
        if not sim.available:
            from main import ROOT
            ui.open(ROOT/"examples/kiri86/kiri86.vehicle",confirmed=True)
            ui.navigate(Page.LIGHTING)
            self.app.processEvents()
        actions=sim.actions_bar
        self.assertTrue(sim.pinned)
        self.assertTrue(actions.isVisible())
        self.assertTrue(ui.inspector.isAncestorOf(actions))
        self.assertFalse(ui.tabs.isAncestorOf(actions))
        sim.all_button.click()
        self.assertTrue(sim.states)
        sim.off_button.click()
        self.assertFalse(sim.states)
        sim.reset_button.click()
        ui.navigate(Page.MATERIALS)
        self.assertTrue(sim.isAncestorOf(actions))
        self.assertFalse(actions.isVisible())
        ui.resize(1440,940)
        ui.navigate(Page.LIGHTING)
        self.app.processEvents()
        self.assertFalse(sim.pinned)
        self.assertIs(sim.actions_bar,actions)
        self.assertTrue(actions.isVisible())

    def test_keyboard_cycles_visible_sections_not_the_internal_shared_pages(self):
        ui = self.ui
        for key, modifiers, target in ((Qt.Key_Tab, Qt.ControlModifier, Page.IMPORT),
                                       (Qt.Key_Backtab, Qt.ControlModifier | Qt.ShiftModifier, Page.OVERVIEW),
                                       (Qt.Key_Tab, Qt.ControlModifier | Qt.ShiftModifier, Page.BUILD)):
            self.app.sendEvent(ui.tabs, QKeyEvent(QEvent.KeyPress, key, modifiers))
            self.assertEqual(ui.active_section, target)
            section = SECTIONS[ROW[target]]
            self.assertEqual(ui.heading.text(), section.label)
            self.assertEqual(ui.nav.currentRow(), ROW[target])
            self.assertIs(ui.tabs.currentWidget(), ui.page_widgets[section.panel])
        ui.navigate(Page.ANIMATIONS)
        self.app.sendEvent(ui.tabs, QKeyEvent(QEvent.KeyPress, Qt.Key_Backtab, Qt.ControlModifier))
        self.assertEqual(ui.active_section, Page.INTERIOR)
        self.assertTrue(ui.panel_preview.check.parent().isHidden())
        self.assertFalse(ui.show_occupants.parent().isHidden())

    def test_navigation_keeps_output_above_the_hierarchy_on_a_scaled_desktop(self):
        ui = self.ui
        ui.resize(1280, 720)
        ui.show()
        for _ in range(5):
            self.app.processEvents()
        self.assertTrue(ui.nav.isVisible())
        self.assertTrue(ui.tree.isVisible())
        self.assertEqual(ui.nav.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(ui.nav.visualItemRect(ui.nav.item(ROW[Page.BUILD])).bottom(),
                             ui.nav.viewport().rect().bottom())

    def test_small_view_reuses_all_viewport_controls_and_keeps_inspector_reachable(self):
        ui = self.ui
        ui.resize(760, 410)
        ui.show()
        self.app.processEvents()
        outer = ui.centralWidget().findChildren(QScrollArea, options=Qt.FindDirectChildrenOnly)[0]
        self.assertEqual(outer.horizontalScrollBar().maximum(), 0)
        self.assertEqual(outer.verticalScrollBar().maximum(), 0)
        self.assertTrue(ui.view_options.isVisible())
        self.assertTrue(ui.view_controls.isWindow())
        self.assertTrue(ui.view_controls.isAncestorOf(ui.selection_style))
        self.assertTrue(ui.view_controls.isAncestorOf(ui.environment_panel.preset))
        self.assertTrue(ui.section_picker.isVisible())
        ui.section_picker.activated.emit(ROW[Page.ENGINE])
        self.assertEqual(ui.active_section, Page.ENGINE)
        self.assertTrue(ui.engine_panel.tabs.isVisible())
        self.assertIs(ui.engine_panel.tabs.selector, ui.engine_panel.mode)
        self.assertTrue(all(b.isVisible() for b in ui.engine_panel.tabs.buttons))
        self.assertTrue(ui.engine_panel.library.isVisible())
        ui.resize(1600, 900)
        self.app.processEvents()
        self.assertFalse(ui.view_controls.isWindow())
        self.assertTrue(ui.selection_style.isVisible())
        self.assertTrue(ui.environment_panel.preset.isVisible())
        self.assertTrue(ui.nav.isVisible())

    def test_overlay_request_stays_with_the_selected_donor_and_leaves_the_project_alone(self):
        from donor_controls import select

        ui = self.ui
        ui.sync()
        before = deepcopy(ui.p)
        requested = []

        class Review(QDialog):
            def __init__(self, parent, comparison, *, focus):
                super().__init__(parent)
                self.setAttribute(Qt.WA_DontShowOnScreen)
                self.key = focus
                self.route = None
                self.geometry = Mock()
                self.geometry.load.isEnabled.return_value = True

            def exec(self):
                QApplication.processEvents()
                return QDialog.Rejected

            def warning(self, layer, owner):
                requested.append((self.key, layer, owner))

        with patch("donor_controls.read_task", return_value=object()), patch("donor_dialog.ComparisonDialog", Review):
            self.assertFalse(select(ui, layer="glass"))
        self.assertEqual(requested, [(before["template"], "glass", None)])
        self.assertEqual(ui.p, before)

    def test_selection_menu_uses_instance_ownership_and_preserves_multi_selection(self):
        ui = self.ui
        orbit = ui.view.yaw, ui.view.pitch, ui.view.zoom
        menu = ui.edit_selection.menu()
        for mesh, page in [(6, Page.ANIMATIONS), (13, Page.LIGHTING), (26, Page.WHEELS),
                           (7, Page.INTERIOR), (3, Page.GLASS)]:
            ui.select_mesh(mesh, False)
            pages, slots, keys = targets(ui)
            self.assertIn(page, pages)
            self.assertTrue(slots)
            self.assertEqual(ui.active_section, Page.OVERVIEW)
        prim = ui.doc["meshes"][3]["primitives"][0]
        with patch.dict(prim, extras=["custom glTF metadata"]):
            self.assertIn(Page.GLASS, targets(ui)[0])
        with patch.dict(prim, extras={"gta5LightChannel": 3}):
            self.assertNotIn(Page.LIGHTING, targets(ui)[0])
            with patch.dict(ui.doc, asset={"generator":"Vehicle Forge"}, extras={"sourceModel":"fixture"}):
                self.assertIn(Page.LIGHTING, targets(ui)[0])
        ui.select_mesh(13, True)
        ui.select_mesh(26, True)
        selected = ui.view.selection
        self.assertEqual(len(selected), 3)
        pages, slots, keys = targets(ui)
        populate(ui, menu)
        actions = {a.text(): a for a in menu.actions()}
        self.assertTrue({"Lighting", "Glass", "Wheels", "Materials"} <= set(actions))
        self.assertEqual(len(actions["Materials"].menu().actions()), len(slots))
        actions["Glass"].trigger()
        self.assertEqual(ui.active_section, Page.GLASS)
        self.assertEqual(ui.material_editor.row()["role"], "glass")
        self.assertEqual(ui.view.selection, selected)
        actions["Lighting"].trigger()
        self.assertEqual(ui.active_section, Page.LIGHTING)
        self.assertTrue(keys)
        self.assertEqual(set(ui.lighting.keys()), keys)
        self.assertEqual(ui.view.selection, selected)
        self.assertEqual((ui.view.yaw, ui.view.pitch, ui.view.zoom), orbit)
        self.assertEqual(len(ui.tree.selectedItems()), 3)
        actions["Show all geometry"].trigger()

    def test_glass_tint_is_one_reversible_edit_in_both_categories(self):
        ui = self.ui
        editor = ui.material_editor
        control = editor.controls["baseColorFactor"]
        home = control.parentWidget()
        ui.navigate(Page.GLASS)
        self.assertIs(control, ui.glass_panel.tint)
        self.assertIs(control.parentWidget(), ui.glass_panel.mount)
        index = editor.index
        value = [.2, .4, .45, .6]
        editor.change("baseColorFactor", value)
        self.assertEqual(editor.edit()["baseColorFactor"], value)
        self.assertEqual(ui.glass_panel.surface.currentData(), index)
        ui.view.history(False)
        self.assertNotIn("baseColorFactor", editor.edit())
        ui.view.history(True)
        self.assertEqual(editor.edit()["baseColorFactor"], value)
        editor.set_source_preview(True)
        self.assertFalse(control.isEnabled())
        ui.navigate(Page.MATERIALS)
        self.assertIs(control.parentWidget(), home)
        editor.set_source_preview(False)
        self.assertTrue(control.isEnabled())
        self.assertEqual(editor.edit()["baseColorFactor"], value)

    def test_global_preview_draft_is_cancel_safe_and_never_part_of_a_vehicle(self):
        ui = self.ui
        settings = deepcopy(ui.p)
        env = ui.environment_panel
        quality = env.level.currentIndex()
        selection = ui.selection_style.currentIndex()
        trials = iter((QDialog.Rejected, QDialog.Accepted))

        def choose(dialog):
            choices = {widget.accessibleName(): widget for widget in dialog.findChildren(QComboBox)}
            choices["Selection style"].setCurrentIndex((selection + 1) % 3)
            choices["Preview quality"].setCurrentIndex((quality + 1) % 3)
            return next(trials)

        with patch.object(QDialog, "exec", choose), patch.object(ui.landing, "reload"):
            ui.settings_dialog()
            self.assertEqual(env.level.currentIndex(), quality)
            self.assertEqual(ui.selection_style.currentIndex(), selection)
            ui.settings_dialog()
        self.assertEqual(env.world.quality, (quality + 1) % 3)
        self.assertEqual(env.level.currentIndex(), env.world.quality)
        self.assertEqual(ui.selection_style.currentIndex(), (selection + 1) % 3)
        self.assertEqual(ui.p, settings)

    def test_native_fallback_and_experimental_engine_controls_have_one_owner(self):
        ui = self.ui
        ui.navigate(Page.ENGINE)
        audio = ui.engine_panel
        handling = deepcopy(ui.p["fit"])
        self.assertTrue(audio.edit.isHidden())
        self.assertFalse(audio.library.isHidden())
        with patch.object(ui, "choose_drive") as choose:
            audio.library.click()
            choose.assert_called_once_with(sound=True)
        audio.mode.activated.emit(audio.mode.findData(SYNTH))
        self.assertFalse(audio.edit.isHidden())
        self.assertFalse(audio.library.isHidden())
        self.assertEqual(audio.info.toolTip(), gameplay_note())
        self.assertIn("Experimental", audio.info.text())
        self.assertEqual(ui.p["fit"], handling)
        audio.apply(audio.snapshot()[0], "test_native_profile")
        recipe = deepcopy(ui.p["config"]["engine"])
        audio.reset.click()
        self.assertEqual(ui.p["fit"], handling)
        self.assertEqual(ui.p["config"]["engine"], recipe)
        ui.view.history(False)
        self.assertEqual(ui.p["fit"]["native_audio"], "test_native_profile")
        ui.view.history(True)
        self.assertEqual(ui.p["fit"], handling)

    def test_paint_finish_is_conditional_and_gloss_has_no_independent_saved_value(self):
        ui = self.ui
        e = ui.material_editor
        doc = deepcopy(e.original)
        doc["materials"][0] = dict(name="Body paint", pbrMetallicRoughness=dict(
            baseColorFactor=[.05, .15, .25, 1.], roughnessFactor=.2))
        ui.doc = ui.view.doc = e.open(doc, ui.p, ui.p["source"], ui.data)
        ui.view.rows = plan(ui.doc)
        ui.show_material(e.default_material())
        ui.navigate(Page.MATERIALS)
        e.set_category("surface")
        finish = e.controls["paintFinish"].combo
        self.assertEqual([finish.itemData(i) for i in range(finish.count())], list(PAINT_FINISHES))
        self.assertEqual(finish.currentData(), "auto")
        self.assertTrue(e.row()["paintFinish"]["mapped"])
        self.assertFalse(e.controls["reflectionFactor"].isHidden())
        self.assertFalse(e.controls["fresnelFactor"].isHidden())
        rough = e.controls["roughnessFactor"]
        changed = len(ui.edits)
        rough.flip.click()
        self.assertAlmostEqual(rough.field.value(), .8)
        self.assertEqual(len(ui.edits), changed)
        rough.field.setValue(.65)
        self.assertAlmostEqual(e.edit()["roughnessFactor"], .35)
        self.assertNotIn("glossiness", e.edit())
        rough.flip.click()
        self.assertAlmostEqual(rough.field.value(), .35)
        finish.setCurrentIndex(finish.findData("satin"))
        finish.activated.emit(finish.currentIndex())
        self.assertEqual(e.edit()["paintFinish"], "satin")
        self.assertAlmostEqual(e.row()["roughness"], .35)
        for key in ("reflectionFactor", "fresnelFactor", "clearcoatFactor", "clearcoatRoughnessFactor"):
            control = e.controls[key]
            self.assertIn("native finish", control.title.toolTip())
            control.field.setValue(.3821)
            self.assertEqual(e.edit()[key], .3821)
        cfg = json.loads(json.dumps(ui.p["config"]))
        resolved = plan(apply(doc, cfg), cfg.get("material_overrides"))[0]
        self.assertEqual(resolved["paintFinish"], e.row()["paintFinish"])
        finish.setCurrentIndex(finish.findData("source"))
        finish.activated.emit(finish.currentIndex())
        self.assertTrue(e.controls["reflectionFactor"].isHidden())
        ui.view.history(False)
        self.assertEqual(finish.currentData(), "satin")
        ui.view.history(True)
        self.assertEqual(finish.currentData(), "source")
        e.controls["paintFinish"].reset.click()
        self.assertNotIn("paintFinish", e.edit())
        self.assertEqual(e.edit()["reflectionFactor"], .3821)
        ui.show_material(2)
        self.assertTrue(e.controls["paintFinish"].isHidden())
        self.assertTrue(e.controls["fresnelFactor"].isHidden())
