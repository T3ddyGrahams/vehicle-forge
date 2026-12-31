"""The comparison presents evidence, never upgrades a donor's capabilities."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from donor_dialog import ComparisonDialog
import donor_display as show
import donor_matching as matching
import donor_overlays as overlays
from donor_ranking import Match
from preview_environment import World
from test_donor_ranking import fixture, native, measurement


class Presentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        s=self.s=fixture()
        self.owner=QWidget()
        self.owner.setAttribute(Qt.WA_DontShowOnScreen)
        self.owner.p=deepcopy(s.project)
        self.owner.view=SimpleNamespace(selection_style="wireframe",world=World())
        self.addCleanup(self.owner.deleteLater)
        self.row=dict(native(s),name="Example",status="Compiler validated")
        self.fit=Match(self.row["id"],measured=True)
        self.fit.add("alignment",1,.93)
        self.fit.details=dict(measurement(),shapes=[],animated=[s.facts["doors"][0]],
            panes=[],steeringBound=False,seats=s.facts["seats"],seatErrors={},hingeErrors={},
            grid=dict(points=[],edges=[]),outside=[],mounts={},paneOwners={},
            inactive=[],panels=s.facts["panels"],steering=[0,0,0],
            lights=dict(requested=3,bound=2,beams=[],switches=[],positions={}))
        self.fit.differences=dict(scale=[1,1,1],shift=[0,0,0],hubs={"lf":.0254},distortion=0)
        self.cmp=matching.Comparison(s,None,{self.fit.key:self.row},[self.fit])
        self.scene=overlays.Scene([],list(map(np.array,[[-1,-1,-1],[1,1,1]])),[],
                                 s.config,dict(lf=(.32,.19)),.5)

    def dialog(self):
        d=ComparisonDialog(self.owner,self.cmp)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        return d

    def test_feature_evidence_is_separate_from_native_capabilities(self):
        before=deepcopy(self.fit)
        facts={key:text for key,_,text in show.fit_evidence(self.row,self.fit,self.s)}
        self.assertIn("1 of 2 linked",facts["doors"])
        self.assertIn("2 of 3",facts["lights"])
        self.assertIn("25.4 mm",facts["wheels"])
        self.assertIn("1.00 in",show.fit_evidence(self.row,self.fit,self.s,imperial=True)[0][-1])
        self.assertEqual(self.fit,before)
        self.fit.measured=False
        self.assertIn("estimated",show.top_line(self.row,self.fit))
        self.assertFalse(any("linked" in text for _,_,text in show.fit_evidence(self.row,self.fit,self.s)))
        self.fit.blocked=["Missing required positions"]
        self.assertFalse(show.fit_evidence(self.row,self.fit,self.s))

    def test_no_saved_count_is_invented_when_data_is_partial(self):
        self.fit.details.clear()
        facts={key:text for key,_,text in show.fit_evidence(self.row,self.fit,self.s)}
        self.assertEqual(facts["doors"],"Not measured")
        self.assertEqual(facts["lights"],"Not measured")
        self.assertNotIn("0 of",show.details(self.row,self.fit,self.s))
        self.assertNotIn("wheelbase",show.proportions({"category":1}))

    def test_overview_keeps_measured_fit_separate_from_donor_qualification(self):
        d=self.dialog()
        self.assertIn("measured fit",d.subtitle.text())
        self.assertNotIn("Compiler",d.subtitle.text())
        self.assertIn("Compiler validated",d.details.toPlainText())
        self.assertIn("Confidence",d.details.toPlainText())
        self.assertTrue(d.inspect.isHidden())
        self.assertNotIn(" · ",d.count.text())
        self.fit.measured=False
        d.fill()
        self.assertIn("estimated fit",d.subtitle.text())
        self.assertFalse(d.inspect.isHidden())
        self.assertFalse(d.auto.isEnabled())

    def test_data_labels_keep_dimensions_and_unknowns_separate(self):
        row=dict(category=1,doors=[1,2],seats=[1,2,3],dimensions=dict(wheelbase=3.048))
        self.assertEqual(show.dimensions(row,imperial=True)["Wheelbase"],"10.00 ft")
        values=show.dimensions(row)
        self.assertEqual((values["Doors"],values["Seats"]),("2","3"))
        self.assertNotIn("L × W × H",values)

    def test_source_and_fitted_modes_share_camera_without_changing_wheel_choice(self):
        original=deepcopy(self.s.project)
        d=self.dialog()
        g=d.geometry
        with patch.object(overlays,"imported",wraps=overlays.imported) as load:
            g.display(d.key,self.scene)
            self.assertEqual(g.model,"imported")
            self.assertEqual(g.view.edit_config["wheel_source"],"imported")
            old=[g.view.yaw,g.view.pitch]
            g.show_model("fitted")
            self.assertEqual(g.view.edit_config,self.s.config)
            self.assertEqual(g.primary,"wheels")
            self.assertTrue(g.view.lines)
            g.show_model("imported")
            self.assertFalse(g.view.lines)
            self.assertEqual(load.call_count,1)
            np.testing.assert_allclose((np.array([g.view.yaw,g.view.pitch])-old+180)%360-180,0,atol=1.e-6)
        self.assertEqual(self.s.project,original)
        self.assertEqual(self.owner.p,original)
        self.assertIsNone(d.selection)

    def test_comparison_style_retains_manual_multi_selection(self):
        d=self.dialog()
        g=d.geometry
        g.display(d.key,self.scene,original=False)
        g.pick(3,False)
        g.pick(8,True)
        g.mode.setCurrentIndex(g.mode.findData("outline"))
        self.assertEqual(g.view.selection_style,"outline")
        self.assertEqual(g.view.selection,frozenset({("mesh",3),("mesh",8)}))

    def test_manual_profile_requires_a_choice_for_an_unknown_default(self):
        from donor_selection import DonorDialog
        original=deepcopy(self.s.project)
        manual=DonorDialog(self.owner,original,self.s.doc,self.s.data,initial="not_a_fixed_profile",importing=True)
        manual.setAttribute(Qt.WA_DontShowOnScreen)
        manual.resize(530,365)
        manual.show()
        self.app.processEvents()
        self.assertFalse(manual.confirm.isEnabled())
        self.assertTrue(manual.donor.placeholderText())
        manual.accept()
        self.assertTrue(manual.isVisible())
        manual.donor.setCurrentIndex(0)
        self.assertTrue(manual.confirm.isEnabled())
        self.assertTrue(manual.rect().contains(manual.confirm.mapTo(manual,manual.confirm.rect().center())))
        manual.reject()
        self.assertEqual(original,self.s.project)

    def test_guides_are_selectable_and_presets_are_reversible(self):
        d=self.dialog()
        g=d.geometry
        g.display(d.key,self.scene,original=False)
        g.layer.setCurrentIndex(g.layer.findData("fit"))
        self.assertEqual(g.layers,["wheels","shell"])
        g.choices["doors"].trigger()
        self.assertEqual(g.primary,"doors")
        self.assertEqual(g.layer.currentData(),"custom")
        self.assertEqual(g.travel.value(),35)
        self.assertTrue(g.view.lines)
        g.travel.setValue(72)
        g.adjust.reset.click()
        self.assertEqual(g.travel.value(),35)
        self.assertTrue(g.edit.isEnabled())
        g.layer.setCurrentIndex(g.layer.findData("clean"))
        self.assertFalse(g.view.lines)
        self.assertFalse(g.view.selection)
        self.assertFalse(any(action.isChecked() for action in g.choices.values()))
        self.assertFalse(g.edit.isEnabled())

    def test_donor_vertices_are_real_bounded_and_optional(self):
        cloud=np.arange(15000,dtype=float).reshape(-1,3)
        with patch("donor_deformation.rigid_samples",return_value=[(None,cloud,None)]):
            points=overlays.stock_points(object(),self.scene)
        self.assertEqual(len(points),4096)
        np.testing.assert_allclose((points[-1][1]+points[-1][2])/2,self.scene.normalized(cloud[-1]))
        with patch("donor_deformation.rigid_samples",side_effect=ValueError("Unknown format")):
            self.assertFalse(overlays.stock_points(object(),self.scene))
        d=self.dialog()
        g=d.geometry
        g.display(d.key,self.scene,original=False)
        self.assertFalse(g.models["donor"].isEnabled())
        self.assertFalse(g.choices["donor"].isEnabled())
        self.scene.donor=points
        g.display(d.key,self.scene,original=False)
        g.models["donor"].click()
        self.assertEqual(len(g.view.lines),len(points))
        self.assertFalse(g.view.parts)
        self.assertFalse(g.edit.isEnabled())

    def test_recommendation_is_never_based_on_a_score_alone(self):
        self.fit.measured=False
        d=self.dialog()
        self.assertFalse(d.auto.isEnabled())
        self.assertFalse(d.reset.isEnabled())
        self.assertEqual(d.status.text(),"Estimate")
        self.assertTrue(d.inspect.isEnabled())
        self.assertIn("~",d.table.topLevelItem(0).text(1))
        self.fit.measured=True
        d.fill()
        self.assertTrue(d.auto.isEnabled())
        self.assertEqual(d.status.text(),"Recommended")
        self.fit.blocked=["No compatible seat positions"]
        d.filters.reset()
        self.assertFalse(d.auto.isEnabled())
        self.assertIn(self.fit.blocked[0],d.summary.text())
        self.assertFalse(d.tabs.isTabEnabled(1))
        self.assertFalse(d.manual.isEnabled())

    def test_small_view_expands_and_first_escape_returns_to_the_list(self):
        d=self.dialog()
        d.resize(805,380)
        d.show()
        self.app.processEvents()
        g=d.geometry
        g.display(d.key,self.scene,original=False)
        d.tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertLessEqual(d.width(),805)
        self.assertLessEqual(d.height(),380)
        self.assertTrue(d.sidebar.isVisible())
        width=g.view.width()
        g.expand.click()
        self.app.processEvents()
        self.assertGreater(g.view.width(),width)
        self.assertTrue(d.sidebar.isHidden())
        d.reject()
        self.assertFalse(d.sidebar.isHidden())
        self.assertTrue(d.isVisible())
        self.assertIsNone(d.selection)
        d.reject()
        self.assertFalse(d.isVisible())
