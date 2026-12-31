"""Source-only controls must round-trip without changing unrelated options."""
import unittest
from copy import deepcopy
from PySide6.QtWidgets import QApplication
import motion_panel as panel

DOC = dict(scenes=[dict(nodes=[0, 3])], nodes=[
    dict(name="body", children=[1, 2, 4]), dict(name="Door A"), dict(name="Guide"),
    dict(name="Glass"), dict(name="Cabin"), dict(name="Detached")])


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, cfg=None):
        d = panel.MotionDialog(None, cfg or {"orientation":[0,0,0,1]}, DOC)
        self.addCleanup(d.deleteLater)
        return d

    def test_nodes(self):
        names = panel.source_nodes(DOC)
        self.assertIn("Door A", names)
        self.assertNotIn("Detached", names)
        doc = deepcopy(DOC)
        doc["nodes"][2]["name"] = "Door A"
        self.assertNotIn("Door A", panel.source_nodes(doc))
        doc["nodes"][2]["children"] = [0]
        self.assertRaises(ValueError, panel.source_nodes, doc)

    def test_unedited(self):
        for config in ({"wheel_source":"native"},
            {"retain_donor_windows": True, "articulation":{"mode":"legacy"}},
            {"articulation":{"parts":{"door_left":""}, "pivots":{"hood":[0.,1.,.3]}}}):
            d = self.dialog(deepcopy(config))
            for i in range(d.part.count()):
                d.part.setCurrentIndex(i)
            self.assertEqual(config, d.candidate())

    def test_apply_and_reset(self):
        d = self.dialog()
        d.source.setCurrentIndex(d.source.findData("Door A"))
        d.guide.setCurrentIndex(d.guide.findData("Guide"))
        d.pivot.setText("-0.8, 0.9, 0")
        d.part.setCurrentIndex(d.part.findData("window_lf"))
        d.source.setEditText("Glass")
        d.part.setCurrentIndex(d.part.findData("rear_left"))
        d.pivot.setText("-0.4,-0.6,0.2")
        d.part.setCurrentIndex(0)
        self.assertEqual(d.source.currentText(), "Door A")
        result = d.candidate()
        self.assertEqual(result["articulation"], {"parts":{"door_left":"Door A","window_lf":"Glass"},
              "pivots":{"door_left":[-.8,.9,0]}, "colliders":{"door_left":"Guide"}})
        self.assertEqual(result["cabin"], {"rear_left":[-.4,-.6,.2]})
        d.reset_part()
        self.assertEqual(d.candidate()["articulation"], {"parts":{"window_lf":"Glass"}})
        self.assertNotIn("articulation", d.original)

    def test_failures_preserve_model(self):
        d = self.dialog()
        for bad in ("0,1,1,2", "NaN,0,1", "99,1,0", "1.5", "typo"):
            d.pivot.setText(bad)
            self.assertRaises(ValueError, d.candidate)
        d.pivot.clear()
        d.source.setEditText("Detached")
        self.assertRaisesRegex(ValueError, "unique", d.candidate)
        d.source.setEditText("Guide")
        d.guide.setEditText("Guide")
        self.assertRaisesRegex(ValueError, "already", d.candidate)
        d.source.setCurrentIndex(1)
        self.assertRaisesRegex(ValueError, "Reset", d.candidate)
        self.assertEqual(d.original, {"orientation":[0,0,0,1]})

    def test_context_switch_keeps_guide_warning_with_the_right_part(self):
        d=self.dialog()
        self.assertTrue(d.hint.isHidden())
        d.guide.setCurrentIndex(d.guide.findData("Guide"))
        self.assertIn("hidden in game",d.hint.text())
        d.part.setCurrentIndex(d.part.findData("rear_left"))
        self.assertTrue(d.guide.isHidden())
        self.assertNotIn("hidden in game",d.hint.text())
        d.part.setCurrentIndex(0)
        self.assertFalse(d.guide.isHidden())
        self.assertIn("hidden in game",d.hint.text())
        d.reset_part()
        self.assertTrue(d.hint.isHidden())

    def test_respect_legacy_and_conflicts(self):
        d = self.dialog({"retain_donor_windows":True})
        self.assertFalse(d.mode.isEnabled())
        self.assertEqual(set(panel.CABIN), {d.part.itemData(i) for i in range(d.part.count())})
        d = self.dialog({"panels":{"door_left":[{"node":"Door A"}]}})
        d.source.setEditText("Door A")
        self.assertRaisesRegex(ValueError, "existing", d.candidate)
        d.reset_part()
        d.guide.setEditText("Guide")
        d.collision.setCurrentIndex(1)
        self.assertRaisesRegex(ValueError, "Clear", d.candidate)

    def test_all_roles_reachable(self):
        import articulation as a
        import occupant_rig as o
        self.assertEqual(set(panel.GLASS),set(a.PANES))
        self.assertEqual(set(panel.BODY),set(a.PANELS)|{"chassis"})
        self.assertEqual(set(panel.CABIN),set(o.TARGETS))
