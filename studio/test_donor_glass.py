"""A transferable material must never supply a physical window or a wheel proof."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import donor_adaptation as adaptation
import donor_display
import donor_inventory
import donor_ranking as rank
from test_donor_ranking import fixture, measurement, native
from vehicle_glass import GLASS_SHADER


class GlassTrial(unittest.TestCase):
    def setUp(self):
        def tier(suffix, family):
            f = SimpleNamespace(v=bytearray(b"original"))
            return suffix,f,dict(drawable=dict(shaders=[dict(name_hash=family)]))
        self.tiers = [tier("","412da645"),tier("_mid","fa9cc069"),tier("_hi","412da645")]

    def read(self,resolve,glass=True):
        shared = []
        def check(tiers):
            for _,f,_ in tiers:
                self.assertEqual(f.v,b"original")
            return SimpleNamespace(windows=frozenset())
        with (patch.object(adaptation,"stock_tiers",return_value=self.tiers),
              patch.object(adaptation.DamageMap,"from_tiers",side_effect=check),
              patch.object(adaptation.native_materials,"local_glass",side_effect=resolve)):
            f,_,damage = adaptation.read_native(None,"example",glass=glass,shared_glass=shared)
        self.assertIs(f,self.tiers[0][1])
        self.assertFalse(damage.windows)
        return shared

    def test_only_missing_materials_are_resolved_including_base(self):
        calls = []
        def resolve(f,shaders,tier):
            calls.append(tier)
            offset = len(f.v)
            f.v.extend(GLASS_SHADER.to_bytes(4,"little"))
            return dict(record_off=offset),{}
        self.assertEqual(self.read(resolve,glass=False),[])
        self.assertEqual(self.read(resolve),["base","_hi"])
        self.assertEqual(calls,["","_hi"])

    def test_base_only_trial_checks_the_actual_wheel_mode_before_promotion(self):
        s = fixture()
        s.facts["glassMaterial"] = True
        row = dict(native(s,"blast"),**donor_inventory.qualification("blast"))
        self.assertNotIn("glass",row["missingTemplates"])
        detail = dict(measurement(),sharedGlass=["base"])
        for proof in (row["proof"],{},dict.fromkeys(row["modes"],"0"*64)):
            with self.subTest(valid=proof==row["proof"]), patch.object(adaptation,"measure",return_value=detail):
                candidate = dict(row,proof=proof)
                trial = rank.assess(s,candidate)
                self.assertFalse(trial.blocked)
                rank.refine(s,candidate,trial,None)
                if proof==row["proof"]:
                    self.assertTrue(trial.measured)
                    self.assertFalse(trial.blocked)
                else:
                    self.assertFalse(trial.measured)
                    self.assertIn("wheel mode evidence",trial.blocked[0])
                    self.assertIsNone(rank.recommended([trial]))

    def test_failed_or_wrong_material_never_survives_the_probe(self):
        for fail in (True,False):
            def resolve(f,shaders,tier):
                offset = len(f.v)
                f.v.extend(b"data")
                if fail:
                    raise ValueError("Missing shared sampler")
                return dict(record_off=offset),{}
            with self.subTest(fail=fail):
                with self.assertRaisesRegex(ValueError,"shared"):
                    self.read(resolve)
                for _,fragment,_ in self.tiers:
                    self.assertEqual(fragment.v,b"original")

    def test_a_fixed_pane_is_visible_without_claiming_a_regulator(self):
        row = dict(doors=[],panels={},windows={})
        detail = dict(animated=[],panes=[],glass=0.,sharedGlass=["base","_mid","_hi"])
        text = donor_display.fitted_parts(row,detail)
        self.assertIn("Static on the body",text[2])
        self.assertEqual(text[3],"Side glass with a regulator    None detected")
        self.assertNotIn("glass",donor_display.capabilities(row))
        detail["glass"] = None
        self.assertEqual(donor_display.fitted_parts(row,detail)[2],"Glass    None detected")

    def test_proof_allows_a_trial_without_a_penalty_or_automatic_promotion(self):
        s = fixture()
        s.facts["glassMaterial"] = True
        row = dict(native(s,"outlaw"),**donor_inventory.qualification("outlaw"))
        self.assertTrue(row["missingTemplates"]["glass"])
        ordinary = rank.assess(s,dict(row,missingTemplates={}))
        trial = rank.assess(s,row)
        self.assertFalse(trial.blocked)
        self.assertEqual(trial.components,ordinary.components)
        self.assertIsNone(rank.recommended([trial]))
        for proof in ({},{"native":"0"*64}):
            self.assertTrue(rank.assess(s,dict(row,proof=proof)).blocked)
        with (patch.object(adaptation.native_materials,"local_glass",side_effect=ValueError("Invalid glass")),
              patch.object(adaptation,"stock_tiers",return_value=self.tiers)):
            rank.refine(s,row,trial,SimpleNamespace(archive=None))
        self.assertEqual(trial.blocked,["Invalid glass"])
        self.assertIsNone(rank.recommended([trial]))


@unittest.skipUnless(os.getenv("FORGE_TEST_PACKS") and os.getenv("FORGE_TEST_PHOENIX_DIR"),
                     "Needs local title and prepared reference fragments")
class LocalGlass(unittest.TestCase):
    def test_real_material_transfer_never_creates_a_shatter_owner(self):
        import reference_data
        root = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        pack = Path(os.environ["FORGE_TEST_PACKS"])
        def reference(name="phoenix.zft"):
            path = root/name
            return path,reference_data.extract(path)
        with patch.object(reference_data,"reference",side_effect=reference):
            for donor,expected in (("outlaw",["base","_mid","_hi"]),("airtug",["base"]),
                                   ("blast",["base"]),("transgressor",["base"]),("wastelander",["base"])):
                with self.subTest(donor=donor):
                    shared = []
                    _,_,damage = adaptation.read_native(pack,donor,glass=True,shared_glass=shared)
                    self.assertEqual(shared,expected)
                    self.assertFalse(damage.windows)
