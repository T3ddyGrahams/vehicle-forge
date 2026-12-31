"""Exercise comparison controls without native files or desktop input."""
from copy import deepcopy
from pathlib import Path
import threading
import unittest
from unittest.mock import patch, Mock

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

from test_donor_ranking import fixture, native, measurement
from donor_dialog import ComparisonDialog
import donor_adaptation
import donor_controls as dc
import donor_display as show
import donor_matching as dm
import donor_sources
import project


class ComparisonUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent=QWidget()
        self.parent.view=Mock(selection_style="wireframe")
        self.addCleanup(self.parent.deleteLater)
        self.s=fixture()
        self.p=self.parent.p=self.s.project
        self.original=deepcopy(self.p)
        self.rows={key:dict(native(self.s,key),build=donor_sources.VERSION,status="Qualified",
                            name=name,year=1981)
                   for key,name in [("zion2","Test A"),("vectre","Test B")]}
        self.rows["phoenix"]=dict(self.rows["zion2"],id="phoenix",stage="blocked",
                                  reason="No matching mounts",status="Blocked",modes=[])
        self.reader=Mock(archive=Path("packs.rpf"))
        self.reader.scan.return_value=self.rows
        for p in (patch.object(project,"native_build_inputs",return_value={"archive":self.reader.archive}),
                  patch.object(project,"validate"),patch.object(dm.donor_source,"source",return_value=self.s),
                  patch.object(donor_adaptation,"measure",side_effect=self.measure)):
            p.start()
            self.addCleanup(p.stop)

    def measure(self,*a):
        return dict(measurement(),samples=10,rigidSamples=9,maxGap=.001,overhang=[[.001]*3]*2,
                    hingeErrors={},seatErrors={},lights=dict(bound=1,switches=["low"],beams=[]))

    def dialog(self,**kw):
        cmp=dm.compare(self.p,None,None,reader=self.reader,**kw)
        return ComparisonDialog(self.parent,cmp)

    def test_source_motion_summary_ignores_unbound_native_joints(self):
        row=dict(doors=["door_left","door_right"],panels={"hood":1,"trunk":2},
                 windows={"window_lf":{"mover":True},"window_rf":{"mover":True},
                          "windscreen":{"mover":False}})
        self.assertFalse(show.fitted_parts(row,{}))
        current=dict(animated=["front_bumper","trunk"],panes=["windscreen"])
        lines=show.fitted_parts(row,current)
        self.assertEqual(lines[0],"Doors    None detected")
        self.assertEqual(lines[1],"Lids    Trunk")
        self.assertEqual(lines[2],"Glass    Windscreen")
        self.assertEqual(lines[3],"Side glass with a regulator    None detected")
        self.assertIn("Door left, Door right, Hood",lines[4])
        current.update(animated=["door_right","door_left","hood","trunk"],panes=["window_rf"])
        lines=show.fitted_parts(row,current)
        self.assertEqual(lines[3],"Side glass with a regulator    Window rf")
        self.assertNotIn("without separate source panels"," ".join(lines))

    def test_find_including_blocked_range_filters_and_reset(self):
        d=self.dialog()
        self.assertEqual(d.table.topLevelItemCount(),2)
        d.filters.search.setText("1981 vectre")
        d.fill()
        self.assertEqual(d.key,"vectre")
        d.filters.ranges["length"][0].setValue(45)
        d.fill()
        self.assertIsNone(d.key)
        self.assertFalse(d.manual.isEnabled())
        d.filters.reset()
        self.assertEqual(d.table.topLevelItemCount(),3)
        d.fill("phoenix")
        self.assertFalse(d.manual.isEnabled())
        self.assertFalse(d.openView.isEnabled())
        self.assertTrue(d.summary.text())
        d.go_best()
        self.assertEqual(d.key,d.cmp.best.key)
        self.assertIn("Sample".casefold(),d.details.toPlainText().casefold())
        self.assertEqual(self.p,self.original)

    def test_only_offer_review_for_uncertain_fit(self):
        def poor(*args):
            return dict(self.measure(),review=["Large seat mismatch"],warnings=["Large seat mismatch"])
        donor_adaptation.measure.side_effect=poor
        d=self.dialog()
        self.assertFalse(d.auto.isEnabled())
        self.assertTrue(d.manual.isEnabled())
        self.assertIn("Large seat mismatch",d.details.toPlainText())
        d.choose(False)
        self.assertEqual(d.selection["donorSelection"]["mode"],"manual")
        self.assertEqual(self.p,self.original)

    def test_unmeasured_needs_separate_confirmation(self):
        d=self.dialog(depth=0)
        self.assertTrue(d.inspect.isEnabled())
        d.choose(False)
        self.assertIsNone(d.selection)
        self.assertFalse(d.inspect.isEnabled())
        self.assertTrue(d.manual.isEnabled())
        d.choose(False)
        self.assertEqual(d.selection["template"],d.key)
        self.assertEqual(self.p,self.original)

    def test_no_donor_change_on_cancel_or_missing_archive(self):
        d=self.dialog()
        event=threading.Event()
        def work(progress,cancelled):
            progress("Inspecting",1,2)
            event.wait(2)
            self.assertTrue(cancelled())
            return "discard"
        d.footer.setDisabled(True)
        QTimer.singleShot(10,d.reject)
        QTimer.singleShot(40,event.set)
        self.assertIsNone(d.task("Test scan",work))
        self.assertFalse(d.reading)
        self.assertFalse(d.footer.isEnabled())
        self.assertTrue(d.panes.isEnabled())
        project.native_build_inputs.side_effect=OSError("Missing archive")
        d.choose(True)
        self.assertIsNone(d.selection)
        self.assertIn("Missing archive",d.activity.details)
        self.assertEqual(self.p,self.original)

    def test_diagnostics_scope_and_navigation(self):
        d=self.dialog()
        selected=show.selection(self.s,"doors","door_left")
        self.assertTrue(selected)
        self.assertLess(len(selected),len(show.selection(self.s,"doors")))
        d.geometry.layer.setCurrentIndex(d.geometry.layer.findData("doors"))
        d.geometry.view.selection=selected
        d.jump()
        self.assertEqual(d.route,(3,selected))
        self.assertIsNone(d.selection)

    def test_saved_note_has_no_control_over_project(self):
        chosen=self.dialog().cmp.choose()
        self.assertIn("Automatic",dc.caption(chosen))
        for key,bad in (("score",{}),("score",float("nan")),("summary",[]),("concerns",1),
                        ("alternatives",[None]),("results","unknown")):
            p=deepcopy(chosen)
            p["donorSelection"][key]=bad
            self.assertIn("Recalculate",dc.caption(p))
        ui=Mock(p=deepcopy(self.p),edits=[],redos=[])
        dc.apply(ui,chosen)
        ui.p["name"]="Later edit"
        dc.restore(ui,ui.edits[-1][1])
        self.assertEqual(ui.p,dict(self.original,name="Later edit"))
        dc.restore(ui,ui.edits[-1][2])
        self.assertEqual(ui.p,dict(chosen,name="Later edit"))


if __name__=="__main__":
    unittest.main()
