"""Offline drive selection must keep structural and user settings independent."""
from copy import deepcopy
from pathlib import Path
from dataclasses import replace
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
import main
import project
import drive_profiles
from drive_selection import DriveDialog, rank, select


class HandlingUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.first=drive_profiles.Profile("one",2,2030,.6,.45,.4,.2,9,(),None)
        cls.second=drive_profiles.Profile("two",6,1490,.7,0.,.5,.1,6,(),None)

    def setUp(self):
        path=project.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle"
        self.p=project.load(path)
        self.p["source"]=str(path.with_suffix(".glb"))
        self.p["fit"]=dict(vehicle_class="SPORT",private_handling_info=True,handling_overrides={"fMass":1660})
        self.p["gta5"]=dict(sourceHandling=dict(fDriveBiasFront=0,fMass=1550,fSteeringLock=40,
                                             nInitialDriveGears=6))
        self.profiles={p.name:p for p in (self.first,self.second)}

    def test_evidence_and_tie_breaks(self):
        ordered=rank(self.p,self.profiles)
        self.assertEqual(ordered[0].profile.name,"two")
        self.assertIn("drivetrain 100%",ordered[0].reasons)
        p=deepcopy(self.p)
        p["gta5"]["vehicle"]={"audioNameHash":"one"}
        self.assertGreater(rank(p,self.profiles,sound=True)[0].score,0)
        cars={"two":self.second,"one":replace(self.second,name="one")}
        self.assertEqual(rank(self.p,cars)[0].profile.name,"one")
        measures=dict(one=dict(length=5.1,wheelbase=3.1),two=dict(length=4.4,wheelbase=2.5))
        self.assertEqual(rank(self.p,cars,dimensions=measures["two"],measurements=measures)[0].profile.name,"two")

    def test_search_uses_both_display_name_and_id_and_keeps_real_profile(self):
        rows=rank(self.p,self.profiles,measurements={"two":{"title":"Silver Saloon"}})
        dialog=DriveDialog(None,self.p,None,None,comparison=(rows,0))
        self.addCleanup(dialog.close)
        for word in ("saloon","two"):
            dialog.filter.setText(word)
            self.assertEqual(dialog.matches,1)
        dialog.table.selectRow(0)
        dialog.confirm()
        self.assertEqual(dialog.selection["fit"]["handling_profile"],"two")
        self.assertIs(dialog.chosen.profile,self.second)
        self.assertEqual(dialog.chosen.title,"Silver Saloon")

    def test_selected_drive_survives_reload_without_clamping(self):
        p=select(self.p,self.second)
        self.assertNotIn("handling_profile",self.p["fit"])
        self.assertEqual(self.p["template"],p["template"])
        self.assertEqual(self.p["config"],p["config"])
        p.pop("gta5")
        with patch("main.runners.detect"):
            ui=main.Studio()
        self.addCleanup(ui.hide)
        ui.confirm_leave=lambda:True
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"test.vehicle"
            project.save(file,p)
            self.assertTrue(ui.open(file))
            ui.sync()
            self.assertTrue(ui.phoenix_handling.isHidden())
            self.assertEqual(ui.p["fit"]["handling_profile"],"two")
            self.assertEqual(ui.p["fit"]["handling_overrides"],{"fMass":1660})
            self.assertEqual(select(ui.p,None)["template"],self.p["template"])
            self.assertNotIn("handling_overrides",select(ui.p,self.first,preserve=False)["fit"])

    def test_search_does_not_confirm_hidden_result(self):
        dialog=DriveDialog(None,self.p,None,None,comparison=(rank(self.p,self.profiles),4))
        self.addCleanup(dialog.close)
        dialog.recommend()
        self.assertTrue(dialog.ok.isEnabled())
        self.assertEqual(dialog.current().profile.name,"two")
        dialog.filter.setText("AWD")
        self.assertFalse(dialog.ok.isEnabled())
        dialog.confirm()
        self.assertIsNone(dialog.selection)
        dialog.table.selectRow(1)
        dialog.confirm()
        self.assertEqual(dialog.selection["fit"]["handling_profile"],"one")
        self.assertNotIn("handling_profile",self.p["fit"])

    def test_engine_profile_search_default_and_structural_independence(self):
        from engine_audio import Voice
        voices=dict(one=Voice("one",2,((5,7),(8,9))),two=Voice("two",6,((5,12),),self.second))
        self.p["gta5"]["vehicle"]={"audioNameHash":"ONE"}
        selected=select(self.p,self.second)
        ordered=rank(selected,voices,sound=True)
        self.assertEqual(ordered[0].profile.name,"one")
        ui=DriveDialog(None,selected,None,None,sound=True,comparison=(ordered,1))
        self.addCleanup(ui.close)
        ui.recommend()
        self.assertEqual(ui.current().profile.name,"one")
        ui.confirm()
        self.assertEqual(ui.selection["fit"]["native_audio"],"one")
        self.assertEqual(ui.selection["fit"]["handling_profile"],"two")
        self.assertEqual(ui.selection["template"],self.p["template"])
        self.assertEqual(select(ui.selection,None,sound=True),selected)
