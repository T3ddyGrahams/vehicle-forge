import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from main import Studio


class EmitterTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        settings = patch("reference_data.settings")
        self.addCleanup(settings.stop)
        self.settings = settings.start()
        self.settings.return_value.is_file.return_value = False
        with patch("main.runners.detect"):
            self.host = h = Studio()
        h.setAttribute(Qt.WA_DontShowOnScreen)
        h.open(Path(__file__).resolve().parents[1]/"examples/kiri86/kiri86.vehicle")
        h.navigate(11)
        self.v = h.view
        self.e = h.lighting.emitters
        h.lighting.mode.setCurrentIndex(1)

    def tearDown(self):
        self.host.hide()
        self.host.deleteLater()
        self.app.processEvents()

    def test_move_mirror_history_and_seat_restore(self):
        e,v = self.e,self.v
        left,right = v.selected,e.peer()
        before = v.targets[left].copy()
        other = v.targets[right].copy()
        e.fields[0].setValue(e.read()[0]+.02)
        self.assertFalse(np.allclose(v.targets[left],before))
        np.testing.assert_allclose(v.targets[right],other)
        np.testing.assert_allclose(v.lines[-1][1],v.targets[left])
        e.mirror.setChecked(True)
        e.fields[3].setValue(12)
        e.fields[4].setValue(-7)
        state = json.loads(json.dumps(e.snapshot()))
        self.assertEqual(state["headlamp_aim"],{left:[12,-7],right:[-12,-7]})
        e.reset_selected()
        np.testing.assert_allclose(v.targets[left],before)
        e.history(False)
        self.assertEqual(state,e.snapshot())
        e.history(True)
        self.assertEqual(e.snapshot(),{"light_positions":{},"headlamp_aim":{}})
        self.host.navigate(4)
        self.assertFalse(v.emitter_edit)
        self.assertEqual(v.selected,"left")
        self.assertFalse(v.allow_pitch)

    def test_emitter_uses_selected_donor_reference(self):
        import emitter_panel
        self.host.p["config"]["donor"] = "deviant"
        with patch("reference_data.settings") as settings, patch(
                "reference_data.reference",side_effect=ValueError("missing donor")) as ref:
            settings.return_value.is_file.return_value = True
            with self.assertRaisesRegex(ValueError,"missing donor"):
                emitter_panel.anchors(self.host)
            ref.assert_called_once_with("deviant.zft")

    @unittest.skipUnless(os.getenv("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
    def test_verified_optional_contacts_are_dormant_until_edited(self):
        from emitter_layout import JOINTS
        from reference_data import extract

        def reference(name):
            path = Path(os.environ["FORGE_TEST_PHOENIX_DIR"]) / name
            return path, extract(path)

        self.settings.return_value.is_file.return_value = True
        self.host.p["config"]["donor"] = "phoenix"
        with patch("reference_data.reference", side_effect=reference):
            self.e.start()
            self.assertTrue(self.e.records, self.e.note.text())
            optional = {"interiorlight", "platelight", "indicator_lm", "indicator_rm"}
            self.assertEqual({row[0] for row in self.e.records.values()}, set(JOINTS) | optional)
            for name in optional:
                record = self.e.records["joint:" + name]
                self.assertEqual(record[3], "Optional donor joint")
            self.e.pick("joint:indicator_lm")
            self.assertEqual(self.e.peer(), "joint:indicator_rm")
            self.assertFalse(self.e.fields[3].isEnabled())
            self.assertNotIn("Offline estimate", self.e.note.text())

    def test_all_markers_and_suspend_single_override(self):
        e,v = self.e,self.v
        from emitter_layout import JOINTS
        self.assertEqual({row[0] for row in e.records.values()},set(JOINTS))
        self.assertIn("Offline estimate",e.note.text())
        for key in e.records:
            e.pick(key)
            self.assertEqual(v.selected,key)
            self.assertTrue(e.fields[0].isEnabled())
            self.assertEqual(e.fields[3].isEnabled(),e.records[key][0].startswith("headlight_"))
        old = e.read()[0]
        e.fields[0].setValue(old+.02)
        e.active.setChecked(False)
        self.assertFalse(e.fields[0].isEnabled())
        self.assertAlmostEqual(e.read()[0],old)
        e.history()
        self.assertAlmostEqual(e.read()[0],old+.02,places=5)
        e.history(True)
        e.active.setChecked(True)
        self.assertAlmostEqual(e.read()[0],old+.02,places=5)

    def test_pick_drag_and_cancel(self):
        v,e = self.v,self.e
        other = e.peer()
        coords = {k:np.array([100.+200*i,150.]) for i,k in enumerate(v.targets)}
        v.project = lambda point:next(coords[k] for k,p in v.targets.items() if p is point)
        def event(kind,x,y):
            pos = QPointF(x,y)
            return QMouseEvent(kind,pos,pos,Qt.LeftButton,Qt.LeftButton,Qt.NoModifier)
        c = coords[other]
        v.mousePressEvent(event(QEvent.MouseButtonPress,*c))
        v.mouseReleaseEvent(event(QEvent.MouseButtonRelease,*c))
        self.assertEqual(v.selected,other)
        v.axes=[(0,c,np.array([72.,0.]),np.array([200.,0.]))]
        v.mousePressEvent(event(QEvent.MouseButtonPress,*(c+[25,0])))
        v.mouseMoveEvent(event(QEvent.MouseMove,*(c+[35,0])))
        self.assertEqual(e.fields[0].value(),round(e.records[other][1][0]+.05,e.fields[0].decimals()))
        np.testing.assert_allclose(v.lines[-1][1],v.targets[other])
        v.finish(True)
        self.assertFalse(e.snapshot()["light_positions"])
        for i,radius in enumerate((49,63),3):
            v.mousePressEvent(event(QEvent.MouseButtonPress,*(c+[0,radius])))
            v.mouseMoveEvent(event(QEvent.MouseMove,*(c+[10,radius])))
            v.finish()
            self.assertLess(e.fields[i].value(),0)
        self.assertEqual(len(e.undo),2)
        v.pick(next(k for k,r in e.records.items() if r[0].startswith("taillight")))
        self.assertFalse(e.fields[4].isEnabled())
        self.assertFalse(v.lines)
