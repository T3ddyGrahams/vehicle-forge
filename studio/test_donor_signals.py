"""Source-dependent signalling and evidence shown by the donor comparison."""
from copy import deepcopy
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import donor_adaptation as adaptation
import donor_display as display
import donor_ranking as rank
import lamp_catalog
from test_donor_ranking import fixture, measurement, native


class SignalFit(unittest.TestCase):
    def setUp(self):
        support = patch("donor_support.automatic",return_value=True)
        support.start()
        self.addCleanup(support.stop)
        self.s = fixture()
        names = ("reversinglight_l","reversinglight_r")
        points = [[-.42,-2.,.65],[.42,-2.,.65]]
        self.s.facts.update(lights={k:[p] for k,p in zip(names,points)},
                            lightRequirements=[dict(key=str(i),name=n,part="trunk")
                                               for i,n in enumerate(names)])
        self.s.facts["joints"].extend(names)
        self.direct = native(self.s)
        self.direct.update(lights=dict(zip(names,points)),movingLights=dict.fromkeys(names,"trunk"))
        self.alternate = deepcopy(self.direct)
        other = {"reversinglight_m":[.27,-1.7,.58],"reversinglight_m1":[-.27,-1.7,.58]}
        self.alternate.update(lights=other,movingLights=dict.fromkeys(other,"trunk"),
                              joints=list(set(self.direct["joints"])-set(names))+list(other))

    def test_equivalent_controller_and_original_position_do_not_change_rank(self):
        source = deepcopy(self.s.facts)
        self.alternate.update(missingTemplates={"led":["_hi","_mid"]})
        a,b = (rank.assess(self.s,row) for row in (self.direct,self.alternate))
        self.assertEqual(a.components,b.components)
        self.assertEqual(b.components["Surface controllers"][1],1.)
        with patch.object(adaptation,"measure",side_effect=[
                dict(measurement(),signals=1.,switched=1.),
                dict(measurement(),signals=0.,switched=1.)]):
            rank.refine(self.s,self.direct,a,None)
            rank.refine(self.s,self.alternate,b,None)
        self.assertEqual(a.score,b.score)
        self.assertNotEqual(a.details["signals"],b.details["signals"])
        self.assertEqual(source,self.s.facts)

    def test_missing_panel_support_and_body_size_still_matter(self):
        exact = rank.assess(self.s,self.alternate)
        self.direct["dimensions"]["length"] *= 1.25
        self.direct["lights"].update({"drlight_lf":[-.9,2.,.6],"drlight_rf":[.9,2.,.6]})
        self.assertLess(rank.assess(self.s,self.direct).score,exact.score)
        self.alternate["movingLights"].clear()
        self.assertLess(rank.assess(self.s,self.alternate).score,exact.score)

    def test_requested_regions_count_even_without_a_switch_decision(self):
        requirements = [dict(key=k,name=v) for k,v in (
            ("a","indicator_lm"),("b","indicator_lm"),("c","drlight_lf"))]
        switches = dict(a=dict(requested="indicator_lm",joint="indicator_lm1"),
                        b=dict(requested="indicator_lm",joint=None),
                        extra=dict(requested="indicator_rf",joint="indicator_rf"),
                        unknown=dict(requested=None,joint=None))
        before = deepcopy(switches)
        fitted = adaptation.signal_bindings(requirements,switches)
        self.assertEqual(fitted,{"a":("indicator_lm","indicator_lm1"),"b":("indicator_lm",None),
                                 "c":("drlight_lf",None),"extra":("indicator_rf","indicator_rf")})
        self.assertAlmostEqual(rank.signal_quality(list(fitted.values())),(2/3+2/4)/2)
        self.assertEqual(switches,before)
        switches["c"] = dict(requested="indicator_lf",joint="indicator_lf")
        self.assertIsNone(adaptation.signal_bindings(requirements,switches)["c"][1])

    def test_only_extend_the_shortlist_if_no_trial_qualifies(self):
        rows = {k:dict(self.direct,id=k) for k in "abcde"}
        progress = []
        review = dict(measurement(review=["No compatible switch"]),switched=.5)
        accepted = dict(measurement(),switched=1.)
        with patch.object(adaptation,"measure",side_effect=[review,review,accepted]) as trial:
            fits = rank.ranking(self.s,rows,None,depth=2,progress=lambda *a:progress.append(a))
        self.assertEqual(trial.call_count,3)
        self.assertEqual(rank.recommended(fits).key,"c")
        self.assertTrue(all(i<=n for i,n,_ in progress))
        with patch.object(adaptation,"measure",return_value=review) as trial:
            self.assertIsNone(rank.recommended(rank.ranking(self.s,rows,None,depth=2)))
        self.assertEqual(trial.call_count,4)
        with patch.object(adaptation,"measure",return_value=accepted) as trial:
            rank.ranking(self.s,rows,None,depth=2)
        self.assertEqual(trial.call_count,2)

    def test_summary_separates_switches_and_beams(self):
        match = rank.assess(self.s,self.direct)
        match.measured = True
        match.details = dict(measurement(),samples=10,rigidSamples=9,maxGap=.001,
                             overhang=[[.001]*3]*2,hingeErrors={},seatErrors={},
                             lights=dict(bound=1,switches=["low"],requested=3,
                                         alternates={"a":"indicator_lm1"},beams=[{}]))
        row = dict(self.direct,status="Qualified",missingTemplates={"led":["_mid"]})
        text = display.details(row,match,self.s)
        self.assertIn("Switched light regions    1 of 3",text)
        self.assertIn("equivalent native controllers    1",text)
        self.assertIn("selected trim    1",text)
        self.assertIn("shared LED material",text)


class FittedOwnership(unittest.TestCase):
    def test_generated_contact_is_counted_and_posed_like_a_compiled_one(self):
        # The regular surface decision must consume the verified moving
        # contact before ranking and the fit must pose the same new origin.
        doc=dict(nodes=[dict(mesh=0)],materials=[{}],
                 meshes=[dict(primitives=[dict(material=0)])])
        data=dict(white=set(),leds={},edits={},lamps={},regions={},all_emitters={},
                  rear={},manual={},bounds=[])
        src=SimpleNamespace(doc=doc,data=b"",materials=[],lighting=data)
        cfg={"donor":"unseen"}
        contact=dict(joint="mirror_glass_l",contact="indicator_lm",
                     contactPosition=[-.8,.6,.35],contactOffset=[0.,0.,0.])
        def decisions(*args,contacts=None,**kwargs):
            if not contacts:
                return {},{"0:0:2":dict(requested="indicator_lm",joint=None)}
            return {},{"0:0:2":dict(requested="indicator_lm",**contacts["0:0:2"])}
        def assign(fragment,bones,switches,positions,owners):
            for key,record in switches.items():
                target=record["joint"]
                positions[target]=np.array(record["contactPosition"])
                owners[target]=key
        with (patch("mirror_contacts.plan",return_value={"0:0:2":contact}) as plan,
              patch("mirror_contacts.apply",side_effect=assign),
              patch.object(adaptation.signal_lamps,"surfaces",side_effect=decisions),
              patch.object(adaptation,"scene_instances",return_value=np.eye(4)),
              patch.object(adaptation.emitter_layout,"layout",return_value={}),
              patch("lamp_pose.aim_headlights"),patch("lamp_pose.verify_lamp_pose")):
            _,fit=adaptation.lamp_fit(src,cfg,{"drawable":{"skeleton":[]}},None,Mock(),Mock())
        plan.assert_called_once()
        self.assertEqual(fit["unlit"],[])
        self.assertEqual(fit["positions"],{"mirror_glass_l":contact["contactPosition"]})
        self.assertEqual(fit["owners"],{"mirror_glass_l":"0:0:2"})

    def test_fitted_plate_preserves_an_explicit_projector_edit(self):
        from plate_lamps import PlateLamps
        lamp="platelight"
        source="1:0:4"
        doc=dict(materials=[])
        data=dict(white=set(),leds={},edits={},lamps={},regions={},all_emitters={},
                  rear={},manual={},bounds=[])
        src=SimpleNamespace(doc=doc,data=b"",materials=[],lighting=data)
        plate=PlateLamps(positions={lamp:np.array([.1,-1.7,.6])},owners={lamp:"joint:"+lamp})
        custom=[-.03,-2.,.84]
        for field in (None,"light_positions","headlamp_aim","inactive_lamp_edits"):
            cfg={"donor":"unseen"}
            if field:
                cfg[field]={source:custom}
            with (self.subTest(field=field),patch("plate_lamps.plan",return_value=plate),
                  patch.object(adaptation.signal_lamps,"surfaces",return_value=({},{})),
                  patch.object(adaptation,"scene_instances",return_value=np.eye(4)),
                  patch.object(adaptation.emitter_layout,"layout",return_value={}),
                  patch.object(adaptation.emitter_layout,"compile_layout",
                               return_value=({lamp:np.array(custom)},{lamp:source},{})),
                  patch("lamp_pose.aim_headlights"),patch("lamp_pose.verify_lamp_pose")):
                _,fit=adaptation.lamp_fit(src,cfg,{"drawable":{"skeleton":[]}},None,Mock(),None)
                self.assertEqual(fit["owners"][lamp],source if field else "joint:"+lamp)
                self.assertEqual(fit["positions"][lamp],custom if field else plate.positions[lamp].tolist())

    def test_filtered_primitives_use_the_exporters_original_indices(self):
        doc = dict(nodes=[dict(mesh=0)],materials=[],
                   meshes=[dict(_source_primitives=[3],primitives=[{}])])
        data = dict(white=set(),leds={},edits={},lamps={},regions={},all_emitters={},
                    rear={},manual={},bounds=[])
        source = SimpleNamespace(doc=doc,data=b"",materials=[],lighting=data)
        slots = {(0,0):{2:"indicator_lf"}}
        with (patch.object(adaptation.signal_lamps,"surfaces",return_value=(slots,{})),
              patch.object(adaptation,"scene_instances",return_value=np.eye(4)),
              patch.object(adaptation.emitter_layout,"layout",return_value={})):
            fitted,_ = adaptation.lamp_fit(source,{},{"drawable":{"skeleton":[]}},None,Mock(),None)
        self.assertEqual(fitted,{(0,3):{2:"indicator_lf"}})

    def test_only_the_default_trim_contributes_beams(self):
        selected = bytearray(208)
        struct.pack_into("<I",selected,196,1)
        stock = bytes(208)+selected
        index = SimpleNamespace(stock=stock,archive=None)
        table = [(lamp_catalog.GROUP,len(stock),0)]
        profile = dict(revision=1,joints=dict(headlight_l=dict(origin=[-1,2,0],offset=[.2,0,0])))
        tags = next(tags for tags,names in lamp_catalog.KINDS.items() if "headlight_l" in names)
        raw = struct.pack("<12f4I",-1,2,0,-1, 0,1,0,0, 0,0,1,0, *tags,0,0)

        def family(body,bins,rows,key):
            self.assertEqual(key,"sample")
            self.assertEqual(rows(1,208),[bytes(208),selected])
            return rows(1,208)[1],[],[]

        with (patch("late_vehicle_package.directory",return_value=table),
              patch("late_vehicle_package.system",side_effect=lambda n:n),
              patch("startup_family.native_family",side_effect=family),
              patch.object(lamp_catalog,"fitted",return_value=profile),
              patch.object(lamp_catalog,"source",return_value=(0,raw)) as read):
            beams = adaptation.beams(index,"sample",None,[])
        read.assert_called_once_with(stock,table,selected)
        self.assertEqual(beams,[dict(point=[-.8,2.,0.],direction=[0.,1.,0.])])
