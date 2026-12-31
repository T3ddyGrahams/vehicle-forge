"""Local measured capability records and cache isolation."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import donor_capabilities as facts
import donor_inventory as inventory
import donor_sources
import donor_support


class SourceMeasurements(unittest.TestCase):
    def test_xyz_and_running_clearance_are_distinct(self):
        wheels = {c:dict(centre=(x,y,.3),wheel_radius=.37) for c,x,y in
                  (("lf",-.76,1.3),("rf",.76,1.3),("lr",-.80,-1.2),("rr",.80,-1.2))}
        dims = facts.dimensions([[-1,-1.85,-.07],[1,2.1,1.43]],wheels)
        self.assertEqual((dims["length"],dims["height"],dims["wheelbase"]),(3.95,1.5,2.5))
        self.assertEqual((dims["front_track"],dims["rear_track"]),(1.52,1.6))
        self.assertEqual((dims["front_overhang"],dims["rear_overhang"]),(.8,.65))
        self.assertEqual(facts.ground_clearance(.05,wheels),.12)
        del wheels["rr"]["wheel_radius"]
        self.assertIsNone(facts.ground_clearance(.05,wheels))
        self.assertEqual(facts.count_axles(["lf","rf","lr","rr","lr_inr","rr_inr"]),2)
        self.assertEqual(facts.count_axles(["lf","rf","lm1","rm1","lr","rr"]),3)

    def test_movers_and_seat_meshes_do_not_inflate_capacity(self):
        names = ("chassis","seat_dside_f","seat_pside_r1","seat_pside_r","seat_base_lf_mover",
                 "seat_back_lf","indicator_lm","indicator_lm_glass","wheel_rr_inr","wheel_turn_rr")
        data = facts.anchors([dict(name=n,parent=0 if i else None,pivot=[i,0,0]) for i,n in enumerate(names)])
        self.assertEqual(len(data["seats"]),3)
        self.assertIsNone(data["parents"]["chassis"])
        self.assertEqual(data["driver"],[1,0,0])
        self.assertEqual(list(data["lights"]),["indicator_lm"])
        self.assertEqual(list(data["wheels"]),["rr_inr"])

    def test_incremental_recovery_and_safety(self):
        key = min(donor_sources.identities())
        calls = []
        def read(k):
            calls.append(k)
            return dict(version=len(calls))
        jobs = {k:lambda k=k:read(k) for k in ("geometry","components")}
        stamps = dict.fromkeys(jobs,"a")
        with tempfile.TemporaryDirectory() as tmp:
            cache = inventory.Measurements(Path(tmp)/"measured")
            before = cache.resolve(key,stamps,jobs)
            self.assertEqual(cache.resolve(key,stamps,jobs),before)
            stamps["components"]="b"
            after = cache.resolve(key,stamps,jobs)
            self.assertEqual(after["geometry"],before["geometry"])
            self.assertEqual(calls,["geometry","components","components"])
            record, = cache.base.iterdir()
            record.write_bytes(record.read_bytes()[:32])
            cache.resolve(key,stamps,jobs)
            self.assertEqual(cache.counts["corrupt"],1)
            stable = record.read_bytes()
            with patch.object(Path,"replace",side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    cache.resolve(key,dict.fromkeys(jobs,"c"),jobs)
            self.assertEqual(list(cache.base.iterdir()),[record])
            self.assertEqual(record.read_bytes(),stable)
            with self.assertRaises(ValueError):
                cache.resolve("../x",stamps,jobs)
            try:
                (Path(tmp)/"linked").hardlink_to(record)
            except OSError:
                return
            with self.assertRaises(ValueError):
                cache.resolve(key,stamps,jobs)

    def test_stale_cache_cannot_promote_a_donor(self):
        key = min(donor_sources.identities()-donor_support.eligible())
        self.assertFalse(inventory.available(dict(id=key,stage="gameplay",reason="")))
        self.assertFalse(inventory.qualification(key)["modes"])
        key = min(donor_support.eligible())
        self.assertFalse(inventory.available(dict(id=key,stage="missing",reason="Archive removed")))

    def test_cancel_does_not_rank_a_partial_inventory(self):
        index = inventory.Inventory.__new__(inventory.Inventory)
        index.names = dict.fromkeys(("x","y"))
        index.one = lambda k:k
        seen = []
        with self.assertRaises(inventory.Cancelled):
            index.scan(lambda n,t,k:seen.append(k),lambda:len(seen)>0,("y",))
        self.assertEqual(seen,["y"])


@unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"),"Needs authorized local title")
class LocalResources(unittest.TestCase):
    def test_actual_skeleton_paired_and_direct_and_original_labels(self):
        from title_data import vehicles,read_catalogue
        from component_catalog import identity
        pack = Path(os.environ["FORGE_TEST_PACKS"])
        definitions = vehicles(pack)
        names = facts.literal_labels(pack.with_name("data.rpf"))
        families = facts.lamp_groups(read_catalogue(pack))
        self.assertEqual(len(definitions),327)
        self.assertEqual(len(families),327)
        for key in ("sultan","astron","granger","phoenix"):
            with self.subTest(key=key):
                row = facts.identify(key,definitions[key],names)
                self.assertEqual(row["labelSource"],"Local title")
                resource = donor_sources.lookup(key).fragments[-1]
                row.update(facts.geometry(resource.decode(pack.with_name("levels.rpf"),fragment=True)))
                self.assertEqual(len(row["wheels"]),4)
                self.assertIn("hood",row["panels"])
                self.assertIn("trunk",row["panels"])
                self.assertTrue(row["damage"]["cells"])
                self.assertEqual(len(row["doors"]), 2 if key=="phoenix" else 4)
                self.assertTrue(families[identity(key)])
                if key in ("astron","granger"):
                    self.assertEqual(row["bindings"]["trunk"],["boot","boot"])
                    self.assertGreater(row["lidSpan"][2],.8)
