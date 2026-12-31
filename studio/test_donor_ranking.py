"""Source structure, independent donor scoring and the promotion boundary."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

import donor_adaptation as adaptation
import donor_inventory
import donor_ranking as rank
import donor_source as ds
import project


def fixture():
    path = project.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle"
    p = project.load(path)
    p["source"] = str(path.with_suffix(".glb"))
    doc, data = project.read_geometry_source(Path(p["source"]))
    for n in doc["nodes"]:
        if n.get("name") == "DoorLeft":
            n["name"] = "door_dside_f"
        if n.get("name") == "DoorRight":
            n["name"] = "door_pside_f"
    for side,x in (("dside",-.4), ("pside",.4)):
        doc["scenes"][doc.get("scene",0)]["nodes"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(name=f"seat_{side}_f",translation=[x,.45,0]))
    return ds.source(p,doc,data)


def native(s, key="a"):
    a = s.facts
    return deepcopy(dict(id=key, stage="compiler", category=6, modes=["native","mixed","imported"],
                         name="Unknown", reason="", axles=a["axles"], seats=a["seats"], doors=a["doors"],
                         panels=a["panels"], wheels=a["wheels"], driver=a["driver"], steering=[-.4,.1,.6],
                         collision=dict(bounds=a["bodyBounds"]), damage=dict(bounds=a["bodyBounds"]),
                         dimensions=a["dimensions"], bounds=a["bounds"], windows={}, engine=None,
                         joints=a["joints"], suspension={}, lights={}, exhausts={}, roofJoints=[],
                         drive=dict(mass=1380.,ratios=5,steering=.7,bias=.5)))


def measurement(coverage=1.,review=()):
    return dict(coverage=coverage,nearCoverage=coverage,articulation=1.,hinges=1.,reach=1.,contact=1.,
                glass=None,signals=None,switched=None,warnings=list(review),review=list(review),errors=[])


class RearProfile(unittest.TestCase):
    def source(self, length=4.,height=1.48,radius=.32,scale=1.):
        return dict(dimensions=dict(length=length/scale,height=height/scale,
                                    width=1.9/scale,height_ratio=height/length),
                    bounds=[[0,0,0],[1.9/scale,length/scale,height/scale]],
                    tailgate=True,metres=scale,wheels={k:{"wheel_radius":radius/scale}
                    for k in ("lf","rf","lr","rr")},doors=range(4),axles=2,drive={},
                    seats={},sliding=False)

    def test_short_hatch_does_not_become_suv_by_length_alone(self):
        for scale in (.01,1.,100.):
            a = self.source(scale=scale)
            self.assertIn("hatch",ds.classify(a)["label"])
            a = self.source(length=5.1,height=1.66,radius=.39,scale=scale)
            self.assertIn("SUV",ds.classify(a)["label"])
            a = self.source(height=1.94,length=4.98,radius=.34,scale=scale)
            self.assertIn("SUV",ds.classify(a)["label"])

    def test_rear_screen_can_indicate_an_estate_without_adding_a_moving_lid(self):
        a = self.source(4.9)
        del a["tailgate"]
        a["panelBoxes"] = {"windscreen_r":[[.4,.15,.93],[1.5,.75,1.34]]}
        old = deepcopy(a)
        self.assertIn("estate",ds.classify(a)["label"])
        self.assertEqual(a,old)
        a["tailgate"] = False
        self.assertIn("saloon",ds.classify(a)["label"])
        del a["tailgate"]
        a["panelBoxes"]["windscreen_r"][1][1] = 1.5
        self.assertIn("saloon",ds.classify(a)["label"])


class Matching(unittest.TestCase):
    def setUp(self):
        enable = patch("donor_support.automatic",return_value=True)
        enable.start()
        self.addCleanup(enable.stop)
        self.s = fixture()
        self.a = self.s.facts
        self.row = native(self.s)

    def test_downscaled_export_needs_four_plausible_matching_wheels(self):
        bounds = np.array([[-.011,-.023,0],[.011,.023,.015]])
        wheels = {k:dict(centre=[x,y,.0034],wheel_radius=.0034)
                  for k,x,y in (("lf",-.008,.013),("rf",.008,.013),
                                ("lr",-.008,-.013),("rr",.008,-.013))}
        self.assertEqual(ds.unit_scale(bounds,wheels),100.)
        self.assertIsNone(ds.unit_scale(bounds,{k:v for k,v in wheels.items() if k != "rr"}))
        for bad in (dict(centre=[-.009,-.013,.0034]),dict(wheel_radius=.012),
                    dict(centre=[.008,.011,.0034]),dict(centre=[.02,-.013,.0034])):
            self.assertIsNone(ds.unit_scale(bounds,dict(wheels,rr={**wheels["rr"],**bad})))

    def test_synthetic_source_and_units(self):
        self.assertEqual(self.a["classification"]["confidence"],"High")
        self.assertEqual(self.a["axles"],2)
        self.assertEqual(set(self.a["doors"]),{"door_left","door_right"})
        self.assertEqual(set(self.a["seats"]),{"seat_dside_f","seat_pside_f"})
        self.assertAlmostEqual(self.a["dimensions"]["wheelbase"],2.72)
        self.assertEqual(self.a["metres"],1.)
        # A radius of 33 in an unlabeled file could be cm or inches.
        self.assertIsNone(ds.unit_scale(np.asarray(self.a["bounds"])*100,{"x":{"wheel_radius":33}}))
        self.assertEqual(ds.unit_scale(np.asarray(self.a["bounds"])*100,{"x":{"wheel_radius":36}}),.01)
        self.assertEqual(ds.unit_scale(np.asarray(self.a["bounds"])*1000,{"x":{"wheel_radius":330}}),.001)
        self.assertIsNone(ds.unit_scale(np.asarray(self.a["bounds"]),{}))
        self.assertEqual(ds.requested_wheels({"wheel_source":"imported","retain_native_tyres":True}),"mixed")
        self.assertEqual(ds.requested_wheels({"wheel_source":"native","retain_native_tyres":True}),"native")

    def test_matching_source_target_does_not_hide_large_donor_hinge_relocation(self):
        target = {"door_left":[-.8,.5,.32],"hood":[0,1.3,.57]}
        anchors = {"door_left":"door_droop_dside_f","hood":"boot"}
        native = {"door_left":[-.8,.9,.32],"hood":[0,1.3,.57]}
        fitted = {"door_droop_dside_f":target["door_left"],"boot":[0,1.31,.57]}
        error,moved = adaptation.hinge_offsets(target,anchors,native,fitted,np.asarray)
        self.assertAlmostEqual(error["door_left"],0.)
        self.assertAlmostEqual(moved["door_left"],.4)
        self.assertAlmostEqual(error["hood"],.01)
        self.assertAlmostEqual(moved["hood"],.01)

    def test_native_glass_motion_distinguishes_cabin_and_lifting_hatch(self):
        self.a["windows"] = {"windscreen_r":[0,-1.,.8]}
        self.row.update(windows={"windscreen_r":{"mover":False}},
                        bindings={"trunk":["bonnet_mesh","bonnet"]},
                        groups={"windscreen_r":{"parent":"chassis"}})
        hatch = deepcopy(self.row)
        hatch["groups"]["windscreen_r"]["parent"] = "bonnet"
        for target,good,bad in (("body",self.row,hatch),("trunk",hatch,self.row)):
            self.a["rearGlassSupport"] = target
            exact,other = (rank.assess(self.s,r) for r in (good,bad))
            self.assertFalse(other.blocked)
            self.assertTrue(other.uncertain)
            self.assertGreater(exact.score,other.score)
            self.assertTrue(any("Rear glass" in msg for msg in other.concerns))

    def test_ties_have_no_source_or_brand_preference(self):
        first, second = self.row, native(self.s,"b")
        second.update(make="Test",name=self.s.project["name"])
        for items in ((first,second),(second,first)):
            rows={v["id"]:v for v in items}
            initial=rank.ranking(self.s,rows,None,depth=0)
            self.assertEqual(initial[0].score,initial[1].score)
            self.assertIsNone(rank.recommended(initial))
            with patch.object(adaptation,"measure",return_value=measurement()):
                final=rank.ranking(self.s,rows,None)
            self.assertEqual(rank.recommended(final).key,"a")
            self.assertEqual(final[0].confidence,"High")
            json.dumps([vars(r) for r in final],allow_nan=False)

    def test_prefer_verified_measurement_over_estimate(self):
        with patch.object(adaptation,"measure",side_effect=[
                measurement(review=["Steering reach"]),measurement(.93)]):
            matches=rank.ranking(self.s,{"a":self.row,"b":native(self.s,"b")},None)
        actual, uncertain = matches
        self.assertLess(actual.score,uncertain.score)
        self.assertEqual(rank.recommended(matches).key,"b")
        self.assertIn("Steering reach",uncertain.summary)
        self.assertNotEqual(uncertain.confidence,"High")

    def test_missing_source_doors_cannot_use_native_seats_as_evidence_of_motion(self):
        self.assertTrue(self.a["seats"])
        self.assertTrue(self.row["doors"])
        for name in self.a["doors"]:
            self.a["panels"].pop(name,None)
        self.a["doors"]=[]
        current=rank.assess(self.s,self.row)
        self.assertFalse(current.blocked)
        self.assertTrue(current.uncertain)
        self.assertIn("No separate source door",current.summary)
        current.measured=True
        self.assertIsNone(rank.recommended([current]))

    def test_mismatch_and_incomplete_source(self):
        for changes in (dict(doors=[]),dict(seats={}),dict(axles=3),dict(driver=None),dict(collision={}),
                        dict(damage={}),dict(wheels={}),dict(modes=[]),dict(stage="experimental")):
            with self.subTest(changes=changes):
                m=rank.assess(self.s,dict(self.row,**changes))
                self.assertEqual(m.confidence,"Incompatible")
                self.assertEqual(m.score,0)
        self.a["vehicleType"]="VC_PLANES"
        self.assertTrue(rank.assess(self.s,self.row).blocked)
        self.a.update(vehicleType="",glassMaterial=True)
        self.assertTrue(rank.assess(self.s,dict(self.row,missingTemplates={"glass":["_mid"]})).blocked)
        self.a.update(doors=[],seats={},driver=None)
        self.assertTrue(rank.assess(self.s,self.row).uncertain)

    def test_changed_dynamics_scale_motion_and_anchors_are_measured(self):
        matched = rank.assess(self.s,self.row)
        self.assertFalse(matched.uncertain)
        row=deepcopy(self.row)
        row["dimensions"]["length"]*=1.5
        row["dimensions"]["wheelbase"]*=1.5
        for wheel in row["wheels"].values():
            wheel["centre"][1]*=1.5
        stretched = rank.assess(self.s,row)
        self.assertTrue(stretched.uncertain)
        self.assertLess(stretched.score,matched.score)
        self.assertLess(stretched.differences["metres"]["wheelbase"],-1)
        self.a["seats"]["seat_dside_f"][0]=.4
        self.assertTrue(rank.assess(self.s,row).blocked)
        self.assertLess(rank.signal_quality([("brake",None),("indicator","lf")]),1)
        self.assertIsNone(rank.signal_quality([]))

    def test_selection_rechecks_evidence_on_errors_or_cancellation(self):
        with patch.object(adaptation,"measure",side_effect=[ValueError("broken glass"),measurement()]):
            rows=rank.ranking(self.s,{"a":self.row,"b":native(self.s,"b")},None,depth=1)
        self.assertEqual(rows[1].blocked,["broken glass"])
        self.assertEqual(rank.recommended(rows).key,"b")
        with self.assertRaises(donor_inventory.Cancelled):
            rank.ranking(self.s,{"a":self.row},None,cancelled=lambda:True)
        with patch("donor_support.automatic",return_value=False):
            self.assertTrue(rank.assess(self.s,self.row).blocked)

    def test_body_classes_use_shape_before_category(self):
        a=self.a
        self.assertIn("coupe",ds.classify(a)["label"])
        a["engine"]=[0.,-1.,.55]
        self.assertIn("engine",ds.classify(a)["label"])
        a.update(doors=list(range(4)),tailgate=True)
        self.assertIn("hatch",ds.classify(a)["label"])
        a["dimensions"]["height_ratio"]=.37
        self.assertIn("SUV",ds.classify(a)["label"])
        a["sliding"]=True
        self.assertIn("van",ds.classify(a)["label"])
        a["bed"]=True
        self.assertIn("Pickup",ds.classify(a)["label"])
        a["axles"]=3
        self.assertIn("Multi",ds.classify(a)["label"])
