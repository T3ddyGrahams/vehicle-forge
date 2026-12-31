"""Persist the reviewed donor choice and return to it without damaging user edits."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from test_donor_ranking import fixture, native, measurement
import donor_adaptation
import donor_inventory
import donor_matching as dm
from donor_profiles import fingerprint
import donor_sources
from startup_family import ATTACHMENTS
import project


class DonorModes(unittest.TestCase):
    def setUp(self):
        self.s = fixture()
        self.p = self.s.project
        self.p["config"].update(material_overrides={"0":{"name":"custom"}},
                                lighting={"roles":{"left":"low"}},seat_preview={"left":{"yaw":1.5}})
        self.p["fit"].update(omit_visuals=list(ATTACHMENTS),handling_overrides={"fMass":1467.},
                             native_audio="zorrusso")
        self.before = deepcopy(self.p)
        self.rows = {k:dict(native(self.s,k),build=donor_sources.VERSION)
                     for k in ("zion2","vectre","phoenix")}
        self.reader = Mock(archive=Path("packs.rpf"))
        self.reader.scan.return_value=self.rows
        for p in (patch.object(dm.project,"native_build_inputs",return_value={"archive":self.reader.archive}),
                  patch.object(dm.project,"validate"),patch.object(dm.donor_source,"source",return_value=self.s),
                  patch.object(donor_adaptation,"measure",side_effect=lambda *a:measurement())):
            p.start()
            self.addCleanup(p.stop)

    def test_select_prepare_restore_and_persist(self):
        cmp=self.compare()
        selected=cmp.choose("zion2")
        project.native_build_inputs.assert_called_once_with("zion2")
        info=selected["donorSelection"]
        self.assertEqual(info["mode"],"manual")
        self.assertEqual(info["build"],donor_sources.VERSION)
        self.assertEqual(info["fingerprint"],fingerprint("zion2"))
        self.assertNotIn("omit_visuals",selected["fit"])
        self.assertEqual(info["visibility"]["phoenix"],list(ATTACHMENTS))
        self.assertIn("saved",dm.change_note(self.p,"zion2"))
        self.assertEqual(selected["template"],selected["config"]["donor"])
        for k in ("material_overrides","lighting","seat_preview","wheel_source"):
            self.assertEqual(selected["config"][k],self.p["config"][k])
        for k in ("native_audio","handling_overrides"):
            self.assertEqual(selected["fit"][k],self.p["fit"][k])
        self.assertEqual(self.p,self.before)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"test.vehicle"
            project.save(out,selected)
            reopened=project.load(out)
            self.assertEqual(reopened,selected)
        self.s.project=reopened
        automatic=self.compare().choose()
        self.assertEqual(automatic["donorSelection"]["mode"],"auto")
        self.assertEqual(automatic["template"],"phoenix")
        self.assertEqual(automatic["fit"]["omit_visuals"],list(ATTACHMENTS))
        self.assertEqual(reopened,selected)

    def compare(self):
        return dm.compare(self.s.project,None,None,reader=self.reader)

    def test_no_guess_when_fitting_inconclusive(self):
        donor_adaptation.measure.side_effect=lambda *args:measurement(review=["Large seat mismatch"])
        cmp=self.compare()
        self.assertIsNone(cmp.best)
        with self.assertRaisesRegex(ValueError,"seat mismatch"):
            cmp.choose()
        self.assertEqual(cmp.choose("vectre")["donorSelection"]["confidence"],"Moderate")
        self.assertEqual(self.p,self.before)

    def test_reject_replaced_workspace_or_unsupported_manual_selection(self):
        cmp=self.compare()
        self.reader.check.side_effect=ValueError("Resources changed")
        with self.assertRaisesRegex(ValueError,"Resources changed"):
            cmp.choose()
        project.native_build_inputs.assert_not_called()
        self.reader.check.side_effect=None
        self.rows["zion2"]["stage"]="experimental"
        with self.assertRaisesRegex(ValueError,"verified compiler"):
            cmp.choose("zion2")
        with self.assertRaises(donor_inventory.Cancelled):
            cmp.choose("vectre",cancelled=lambda:True)
        self.assertEqual(self.p,self.before)

    def test_preparation_fails_before_switch(self):
        cmp=self.compare()
        project.native_build_inputs.side_effect=ValueError("Missing tier")
        with self.assertRaisesRegex(ValueError,"Missing tier"):
            cmp.choose()
        self.assertEqual(self.p,self.before)
        self.assertEqual(self.p["fit"]["omit_visuals"],list(ATTACHMENTS))

    def test_limited_source_still_lists_unsupported_rows(self):
        dm.donor_source.source.side_effect=ValueError("Set the four wheel anchors")
        cmp=self.compare()
        self.assertIn("anchors",cmp.advice())
        self.assertEqual(len(cmp.matches),len(self.rows))
        self.assertIsNone(cmp.best)
        with self.assertRaisesRegex(ValueError,"anchors"):
            cmp.choose("vectre")
        project.native_build_inputs.assert_not_called()

    def test_extra_candidate_checks_without_mutating_current_source(self):
        cmp=dm.compare(self.p,None,None,reader=self.reader,depth=1)
        self.assertFalse(cmp.get("zion2").measured)
        self.assertTrue(cmp.inspect("zion2").measured)
        self.assertEqual(donor_adaptation.measure.call_count,2)
        cmp.inspect("zion2")
        self.assertEqual(donor_adaptation.measure.call_count,2)
        self.assertEqual(self.p,self.before)


class StoredEvidence(unittest.TestCase):
    def test_changed_donor_reference_and_selection_rejected_on_load(self):
        p=dm.configure(fixture().project,"zion2",dict(mode="manual"))
        for k in ("id","mode","fingerprint","build"):
            stale=deepcopy(p)
            stale["donorSelection"][k]="outdated"
            with self.assertRaisesRegex(ValueError,"Donor references changed"):
                project.validate(stale,source_only=True)
