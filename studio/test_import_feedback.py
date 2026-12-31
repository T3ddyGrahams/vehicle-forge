"""Import presentation uses checked snapshots and the real build gate."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from import_dialog import ImportReview
from import_feedback import level, summary


def finding(severity="Warning", part="Texture dictionary", cause="Missing image", **extra):
    return dict(dict(severity=severity, component=part, cause=cause,
                     rule="material.pbr", confidence="High", action="Review in Materials.",
                     target=None, page=2, native="Unverified on this source"), **extra)


class ImportFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        ui=self.ui=QWidget()
        self.addCleanup(ui.deleteLater)
        ui.p=dict(name="Import <source>", template="example", config=dict(
            import_mode="manual", wheel_source="imported"), fit={"keep":True})
        ui.edits=["previous"]
        ui.redos=["redo"]
        ui.import_health=Mock()
        ui.view=SimpleNamespace(focus=None, update=Mock(), rows=[{}], targets={})
        ui.navigate=Mock()
        ui.show_material=Mock()
        ui.material_editor=Mock()
        ui.build=Mock()
        ui.say=Mock()
        ui.sync=Mock()
        ui.data=b""
        ui.doc={}

        def restore(pair):
            ui.p["config"],ui.p["fit"]=deepcopy(pair)
        ui.restore_setup=restore

    def dialog(self,*rows):
        d=ImportReview(self.ui,dict(measurements={},issues=rows))
        d.setAttribute(Qt.WA_DontShowOnScreen)
        return d

    def test_levels_dont_hide_an_unknown_issue_or_a_user_material_name(self):
        self.assertEqual(summary([])[0],"ready")
        self.assertEqual(summary([finding("Info")])[0],"info")
        self.assertEqual(summary([finding(part="Donor",rule="scene.parts")])[0],"optional")
        self.assertEqual(level(finding(part="Donor",target=("material",0))),"warning")
        self.assertEqual(level(finding(part="Number plates",target=("material",1))),"warning")
        self.assertEqual(level(finding(cause="mirror-like finish")),"optional")
        self.assertEqual(level(finding(cause="near-black base factor · mirror-like finish")),"warning")
        self.assertEqual(level(finding("Error",cause="Invalid surface normals")),"warning")
        self.assertEqual(level(finding("Blocking")),"blocked")
        self.assertEqual(level(finding("Other")),"warning")

    def test_filter_and_hide_only_change_the_list(self):
        rows=[finding(),finding("Blocking","Project","Missing name"),finding("Info")]
        original=deepcopy(rows)
        d=self.dialog(*rows)
        self.assertEqual(d.current(),1)
        self.assertEqual(d.tree.topLevelItemCount(),3)
        self.assertFalse(d.compile.isEnabled())
        self.assertFalse(d.install.isEnabled())
        d.search.setText("warning dictionary")
        self.assertEqual(d.current(),0)
        d.ignore.click()
        self.assertIsNone(d.current())
        self.assertTrue(d.reveal.isEnabled())
        d.reveal.trigger()
        self.assertEqual(d.current(),0)
        self.assertFalse(d.compile.isEnabled())
        self.assertFalse(d.install.isEnabled())
        d.build(True)
        self.ui.build.assert_not_called()
        self.assertEqual(d.report["issues"],tuple(original))
        self.assertEqual(d.badge.text(),"Action required (1)")

    def test_repeated_fixes_fold_and_keep_distinct_editor_links(self):
        rows=[finding(part=f"Surface {i}",target=("material",i)) for i in range(5)]
        d=self.dialog(*rows)
        group=d.tree.topLevelItem(0).child(0)
        self.assertIn("Materials (5)",group.text(0))
        self.assertFalse(group.isExpanded())
        self.assertFalse(d.ignore.isEnabled())
        self.assertIn("Affected parts",d.detail.toPlainText())
        d.review.click()
        self.assertTrue(group.isExpanded())
        self.assertEqual(d.current(),0)
        d.search.setText("Surface 3")
        self.assertEqual(d.current(),3)
        self.assertEqual(self.ui.view.focus,("material",3))
        self.assertTrue(d.compile.isEnabled())

    def test_details_toggle_preserves_operating_state_and_original_findings(self):
        rows=[finding("Blocking","Project","Missing name"),finding("Info","Mesh","Source data")]
        original=deepcopy(rows)
        d=self.dialog(*rows)
        self.assertFalse(d.technical.isChecked())
        self.assertFalse(d.tree.topLevelItem(1).isExpanded())
        self.assertNotIn("material.pbr",d.detail.toPlainText())
        d.technical.click()
        self.assertIn("material.pbr",d.detail.toPlainText())
        self.assertIn("Unverified on this source",d.detail.toPlainText())
        d.search.setText("source data")
        self.assertTrue(d.tree.topLevelItem(0).isExpanded())
        self.assertEqual(d.current(),1)
        self.assertFalse(d.install.isEnabled())
        d.technical.click()
        self.assertNotIn("material.pbr",d.detail.toPlainText())
        self.assertEqual(d.report["issues"],tuple(original))

    def test_unassigned_areas_use_verified_surface_names_and_keep_raw_data(self):
        self.ui.doc=dict(nodes=[dict(mesh=0,name="Front <pair>")],
                         meshes=[dict(primitives=[dict(material=4)]*3)])
        rows=[finding(part="Lighting",page=11,target=("material",4),
                      cause=f"0:{i} · 2 unresolved region(s) on lamp",
                      action="Check the position and assign a function in Lighting.") for i in range(3)]
        d=self.dialog(*rows)
        self.assertIn("6 light areas",d.detail.toPlainText())
        self.assertNotIn("0:0",d.detail.toPlainText())
        d.review.click()
        self.assertEqual(d.part.text(),"Front <pair>")
        self.assertEqual(self.ui.view.focus,("material",4))
        d.technical.click()
        self.assertIn(rows[0]["cause"],d.detail.toPlainText())
        d.search.setText("0:2")
        self.assertEqual(d.current(),2)
        d.search.setText("front <pair>")
        self.assertEqual(d.current(),2)
        d.search.setText("Unassigned lights")
        self.assertEqual(d.current(),2)
        # A stale material index must never label a different surface.
        d=self.dialog(dict(rows[0],target=("material",2)))
        self.assertEqual(d.part.text(),"Lighting")

    def test_unrecognized_messages_are_not_rewritten(self):
        row=finding("Warning","Project","Reason · details from source")
        d=self.dialog(row)
        self.assertIn(row["cause"],d.detail.toPlainText())
        self.assertNotIn(" · ",d.badge.text())
        self.assertTrue(d.compile.isEnabled())

    def test_repeated_optional_advice_retains_its_severity(self):
        d=self.dialog(*(finding(part=f"Metal {i}",cause="mirror-like finish") for i in range(5)))
        self.assertEqual(d.kind.text(),"Optional improvement")
        self.assertTrue(d.compile.isEnabled())

    def test_recheck_owns_cancellation_and_locks_edits_until_complete(self):
        d=self.dialog(finding())
        d.show()
        self.app.processEvents()
        observed=[]
        def cancel():
            observed.append((d.reading,d.activity.cancel.isVisible(),d.repair.isEnabled(),
                             d.install.isEnabled(),d.tree.isEnabled()))
            d.reject()
            d.reject()   # second Esc while cancellation is still pending
            observed.append(d.isVisible())
        with patch("import_dialog.analyze",return_value=dict(issues=[],measurements={})):
            QTimer.singleShot(0,cancel)
            d.recheck()
        self.assertEqual(observed,[(True,True,False,False,False),True])
        self.assertIsNone(d.report)
        self.assertFalse(d.isVisible())
        self.assertFalse(d.install.isEnabled())
        self.ui.build.assert_not_called()

    def test_closing_without_navigation_restores_incoming_multi_selection(self):
        selected=frozenset({("mesh",0),("mesh",1)})
        self.ui.view.selection=selected
        d=self.dialog(finding(target=("material",0)))
        self.ui.view.selection=frozenset({("material",0)})
        d.reject()
        self.assertEqual(self.ui.view.selection,selected)

    def test_material_target_and_text_are_preserved(self):
        d=self.dialog(finding(part="image",cause="<b>Missing texture</b>",target=("material",0)))
        self.assertIn("<b>Missing texture</b>",d.detail.toPlainText())
        self.assertEqual(self.ui.view.focus,("material",0))
        self.assertTrue(d.install.isEnabled())
        d.review.click()
        self.ui.navigate.assert_called_once_with(2)
        self.ui.show_material.assert_called_once_with(0)
        self.ui.material_editor.set_category.assert_called_once_with("textures")

    def test_manual_choices_require_explicit_replacement_then_restore(self):
        ui=self.ui
        saved=deepcopy(ui.p)
        d=self.dialog(finding())
        with (patch("import_dialog.preflight",side_effect=lambda p,**kw:(p,[],[])) as check,
              patch("import_dialog.apply_verified",return_value=[]),
              patch("activity.read_task",return_value=dict(issues=[],measurements={})),
              patch.object(QMessageBox,"question",return_value=QMessageBox.No) as confirm):
            d.apply(compat=True)
            d.apply(retry=True)
            check.assert_not_called()
            self.assertEqual(saved,ui.p)
            confirm.return_value=QMessageBox.Yes
            d.apply(compat=True)
            self.assertEqual(ui.p["config"]["wheel_source"],"native")
            self.assertEqual(len(ui.edits),2)
            self.assertTrue(d.undo.isEnabled())
            self.assertIsNone(d.current())
            d.undo.click()
            self.assertEqual(ui.p,saved)
            self.assertEqual(ui.edits,["previous"])
            self.assertEqual(ui.redos,["redo"])
            self.assertFalse(d.undo.isEnabled())

    def test_automatic_fix_rechecks_empty_report(self):
        ui=self.ui
        d=self.dialog(finding("Info","Automatic recovery",rule="fit.axes"))
        def safe(p,**kw):
            p["fit"]["guides"]=True
            return p,[],["Seat guides only"]
        with (patch("import_dialog.preflight",side_effect=safe),
              patch("import_dialog.apply_verified",return_value=[]),
              patch("activity.read_task",return_value=dict(issues=[finding("Blocking")],measurements={}))):
            d.repair.click()
        self.assertFalse(d.compile.isEnabled())
        self.assertFalse(d.install.isEnabled())
        self.assertEqual(ui.p["config"]["import_mode"],"manual")
        self.assertEqual(ui.p["config"]["wheel_source"],"imported")

    def test_small_layout_and_build_route(self):
        d=self.dialog(finding("Info"))
        d.resize(790,370)
        d.show()
        self.app.processEvents()
        self.assertLessEqual(d.width(),790)
        self.assertLessEqual(d.height(),370)
        self.assertTrue(d.rect().contains(d.install.geometry()))
        d.install.click()
        self.ui.build.assert_called_once_with(True)
