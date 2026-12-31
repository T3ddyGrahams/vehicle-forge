"""Viewport preferences must never be written into a vehicle project."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import main


class SelectionStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for override in (
            patch("main._verify_offline", True),
            patch("workspace.HOME", Path(temp.name)),
            patch("studio_library.HOME", Path(temp.name)),
            patch("activity.read_task", lambda parent, title, read: read()),
        ):
            override.start()
            self.addCleanup(override.stop)

    def studio(self):
        ui = main.Studio()
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(ui.deleteLater)
        return ui

    def test_styles_redraw_without_changing_the_project_or_selection(self):
        ui = self.studio()
        combo = ui.selection_style
        self.assertEqual(combo.accessibleName(), "Selection Style")
        self.assertEqual([combo.itemText(i) for i in range(combo.count())],
                         ["Wireframe Overlay (Default)", "Outline Only", "Solid Highlight"])
        self.assertEqual(ui.view.selection_style, "wireframe")
        self.assertFalse(ui.prefs.contains("selectionStyle"))
        self.assertTrue(ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle"))
        ui.view.focus = ("mesh", 0)
        parts = ui.view.parts
        saved = ui.saved
        for index, key in ((1, "outline"), (2, "solid"), (0, "wireframe")):
            with patch.object(ui.view, "update") as redraw:
                combo.setCurrentIndex(index)
                redraw.assert_called_once_with()
            self.assertTrue(combo.toolTip())
            self.assertEqual(combo.toolTip(), combo.itemData(index, Qt.ToolTipRole))
            self.assertEqual(ui.view.selection_style, key)
            self.assertEqual(ui.prefs.value("selectionStyle"), key)
            self.assertEqual(ui.view.focus, ("mesh", 0))
            self.assertIs(ui.view.parts, parts)
            ui.update_status()
            self.assertEqual(saved, ui.saved)
            self.assertIn("Saved", ui.status.text())

    def test_global_preference_survives_reload_and_invalid_value_defaults(self):
        ui = self.studio()
        ui.selection_style.setCurrentIndex(1)
        for name in ("kiri86", "kestrel"):
            self.assertTrue(ui.open(main.ROOT / "examples" / name / (name + ".vehicle"), confirmed=True))
            self.assertEqual(ui.view.selection_style, "outline")
        ui.prefs.sync()
        reopened = self.studio()
        self.assertEqual(reopened.selection_style.currentData(), "outline")
        self.assertEqual(reopened.view.selection_style, "outline")
        reopened.prefs.setValue("selectionStyle", "unknown")
        reopened.prefs.sync()
        self.assertEqual(self.studio().view.selection_style, "wireframe")

    def test_hierarchy_control_selection_isolation_and_material_combo(self):
        ui = self.studio()
        self.assertTrue(ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle"))
        self.assertFalse(ui.view.selection)
        ui.tree.setCurrentItem(ui.mesh_items[0])
        ui.mesh_items[1].setSelected(True)
        both = {("mesh", 0), ("mesh", 1)}
        self.assertEqual(ui.view.selection, both)
        ui.selection_style.setCurrentIndex(1)
        self.assertEqual(ui.view.selection, both)
        ui.isolate()
        self.assertEqual(ui.view.hidden, set(range(2, len(ui.mesh_items))))
        ui.show_all()
        self.assertFalse(ui.view.hidden)
        ui.mesh_items[0].setCheckState(0,Qt.Unchecked)
        ui.isolate()
        self.assertIn(0,ui.view.hidden)
        ui.show_all()
        ui.mesh_items[0].setSelected(False)
        self.assertEqual(ui.view.focus, ("mesh", 1))
        ui.tree.clearSelection()
        self.assertFalse(ui.view.selection)
        ui.search.setText("unrelated search")
        ui.material.activated.emit(0)
        self.assertEqual(ui.view.focus, ("material", 0))
        owners = [p[0] for i,p in enumerate(ui.view.parts) if ui.view.part_selected(i)]
        self.assertGreater(len(owners), 1)
        self.assertEqual(owners, [p[0] for p in ui.view.parts if p[1] == 0])
        ui.reset()
        self.assertFalse(ui.view.selection)
        self.assertFalse(ui.tree.selectedItems())

    def test_viewport_click_and_drag_preserve_editing_context(self):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QMatrix4x4
        from unittest.mock import Mock
        ui = self.studio()
        ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle")
        v = ui.view
        v.matrix = QMatrix4x4()
        page = ui.nav.currentRow()
        event = Mock()
        event.button.return_value = event.buttons.return_value = Qt.LeftButton
        event.modifiers.return_value = Qt.NoModifier
        event.position.return_value = QPointF(24,30)
        mesh = v.parts[1][0]
        ui.search.setText("unrelated search")
        with patch.object(v, "hit_surface", return_value=(1, 0)) as hit:
            v.mousePressEvent(event)
            v.mouseReleaseEvent(event)
            self.assertEqual(v.focus, ("mesh", mesh))
            self.assertTrue(ui.mesh_items[mesh].isSelected())
            event.modifiers.return_value = Qt.ControlModifier
            v.mousePressEvent(event)
            v.mouseReleaseEvent(event)
            self.assertFalse(v.selection)
            yaw = v.yaw
            v.mousePressEvent(event)
            event.position.return_value = QPointF(35,30)
            v.mouseMoveEvent(event)
            v.mouseReleaseEvent(event)
            self.assertNotEqual(v.yaw, yaw)
            self.assertEqual(hit.call_count, 2)
        self.assertEqual(ui.nav.currentRow(), page)

    def test_anchor_tracks_each_instance_including_mirrored_mesh(self):
        from viewport import scene
        ui = self.studio()
        ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle")
        doc = dict(ui.doc, nodes=[dict(name="left", mesh=0),
                                 dict(name="right", mesh=0, scale=[-1,1,1])],
                   scenes=[dict(nodes=[0,1])], scene=0)
        cfg = {"wheels": {"lf": {"node": "left"}, "rf": {"node": "right"}}}
        v = ui.view
        v.parts, _ = scene(doc,ui.data,cfg,0)
        v.pick("rf")
        self.assertTrue(ui.anchor_items["rf"].isSelected())
        self.assertEqual([v.part_selected(i) for i in range(len(v.parts))], [False, True])
        v.parts, _ = scene(ui.doc, ui.data, dict(ui.p["config"], wheel_source="imported"), 0)
        self.assertTrue(any(v.part_selected(i) for i in range(len(v.parts))))
        ui.open(main.ROOT / "examples/kestrel/kestrel.vehicle", confirmed=True)
        self.assertFalse(v.selection)

    def test_entering_lighting_replaces_previous_lod_and_selection(self):
        ui = self.studio()
        ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle")
        ui.tree.setCurrentItem(ui.mesh_items[6])
        ui.mesh_items[19].setSelected(True)
        ui.navigate(5)
        self.assertEqual(ui.view.selection, {("mesh",6),("mesh",19)})
        ui.navigate(8)
        ui.guides.setChecked(False)
        source_size = len(ui.view.parts)
        ui.lod.setCurrentIndex(2)
        ui.view.parts = ui.view.parts[:1]
        ui.view.part_keys = ui.view.part_keys[:1]
        ui.navigate(11)
        self.assertEqual(ui.lod.currentIndex(), 0)
        self.assertEqual(len(ui.view.parts), source_size)
        self.assertEqual(len(ui.view.part_keys), source_size)
        self.assertFalse(ui.view.selection)
        self.assertFalse(ui.lighting.overlay)
