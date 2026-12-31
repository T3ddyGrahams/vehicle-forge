"""Private preparation, evidence separation and actual component ownership."""
from collections import Counter
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import donor_profiles
import donor_sources as sources
import donor_support as support
import donor_workspace as workspace
from late_vehicle_package import hash32, directory
from wheel_parts import COMPLETE, separable, verified_parts, wheel_choices


class NativeQualification(unittest.TestCase):
    def test_inventory_and_tiers_have_distinct_pins(self):
        names = sources.identities()
        self.assertEqual(len(names),327)
        self.assertLessEqual(support.eligible(),names)
        self.assertTrue(set(donor_profiles.PINS) <= support.eligible())
        for name in names:
            row = support.evidence(name)
            with self.subTest(name=name):
                self.assertEqual(len(sources.lookup(name).pins),4)
                self.assertEqual(len(workspace.files(name)),4)
                if name in donor_profiles.PINS:
                    self.assertEqual(donor_profiles.PINS[name][:4],sources.lookup(name).pins)
                if name not in support.eligible():
                    self.assertTrue(row["reason"])
                    with self.assertRaises(ValueError):
                        donor_profiles.require(name)
                self.assertEqual(support.automatic(name),row["stage"] in {"compiler","gameplay"})
                row["stage"]="unknown"
                self.assertNotEqual(support.evidence(name)["stage"],"unknown")
        with self.assertRaises(ValueError):
            sources.verify_inventory(sorted(names)[:-1])
        for arg in ("../a","newcar",None):
            with self.assertRaises(ValueError):
                workspace.files(arg)

    def test_compiler_evidence_is_complete_and_read_only(self):
        import json
        from tools.export_donor_evidence import serialize
        raw = Path(support.__file__).with_name("donor-qualification.json").read_bytes()
        doc = json.loads(raw)
        self.assertEqual(hashlib.sha256(serialize(doc)).hexdigest(),support.DIGEST)
        counts = Counter()
        for name,row in doc["models"].items():
            self.assertEqual(support.wheel_modes(name),frozenset(row.get("wheels",())))
            if support.automatic(name):
                support.verify_modes(row,doc["compiler"],name)
                counts.update(row["wheels"])
                exposed = support.evidence(name)
                exposed["wheels"].clear()
                self.assertIn("native",support.wheel_modes(name))
            else:
                self.assertFalse(support.wheel_modes(name))
        self.assertEqual(counts,dict(native=188,imported=159,mixed=159))

    def test_incomplete_or_contradictory_evidence_fails_closed(self):
        proof="0"*64
        valid=dict(mounts=4,proof={"native":proof},wheels=["native"])
        support.verify_modes(valid,proof,"test")
        for values in (dict(wheels=[]),dict(proof={}),dict(wheels=["imported","native"]),
                       dict(proof={"native":"a"*62}),dict(limitations={"native":"blocked"}),
                       dict(mounts=6,wheels=["mixed","native"],proof={"mixed":proof,"native":proof})):
            with self.assertRaises(ValueError):
                support.verify_modes({**valid,**values},proof,"test")

    def test_managed_references_require_private_intact_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"ref"
            digest = hashlib.sha256(b"ref").hexdigest()
            member = sources.Resource(0,1,digest,((3,3,digest),))
            p.write_bytes(b"ref")
            self.assertEqual(workspace.checked(p,member),p)
            p.write_bytes(b"Ref")
            with self.assertRaisesRegex(ValueError,"Modified"):
                workspace.checked(p,member)
            p.write_bytes(b"ref")
            try:
                (Path(tmp)/"alias").hardlink_to(p)
            except OSError:
                return
            with self.assertRaisesRegex(ValueError,"Invalid"):
                workspace.checked(p,member)

    def test_group_type_and_combined_wheels(self):
        keys = (62010,110,23,71)
        rows = list(zip(keys,map(hash32,("rims_rear","tyres","brakediscs_front","calipers_rear"))))
        rows.append((3,COMPLETE))
        choices = wheel_choices({},rows)
        self.assertFalse(separable((3,23,71),choices))
        self.assertTrue(separable(keys,choices))
        self.assertFalse(separable(keys+(3,),choices))
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            wheel_choices({},rows+[(62010,hash32("tyres"))])
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            wheel_choices({hash32("wheels"):{62010}},rows)


@unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"),"Needs authorized title resources")
class OriginalEvidence(unittest.TestCase):
    def test_native_part_catalogues_and_preset_fallbacks(self):
        from startup_family import component_choices
        from title_data import read_catalogue
        archive = Path(os.environ["FORGE_TEST_PACKS"])
        stock = read_catalogue(archive)
        table = directory(stock)
        rec = verified_parts(archive,stock,table)
        families = wheel_choices(component_choices(stock,table),rec)
        self.assertEqual({k:len(v) for k,v in families.items()},
                         dict(rims=1154,tyres=111,brakediscs=26,calipers=20,complete=56))
        self.assertIn(0x84d34f89,families["calipers"])
        self.assertIn(0xe00aa295,families["tyres"])
        self.assertEqual(Counter(g for _,g in rec)[COMPLETE],56)

    def test_prepare_reuse_and_reject_a_modified_reference(self):
        import reference_data
        archive = Path(os.environ["FORGE_TEST_PACKS"])
        title = archive.parent/"game_scarlett_master.exe"
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(workspace.workspace_paths,"root",return_value=Path(tmp)), \
                patch.object(reference_data,"environment",return_value={"title":str(title)}):
            model = "sultan"
            with patch.object(workspace,"require_space",side_effect=ValueError("No space")):
                with self.assertRaisesRegex(ValueError,"No space"):
                    workspace.ensure(model)
            dest=workspace.ensure(model)
            paths=list(dest.iterdir())
            self.assertEqual({p.name for p in paths},set(workspace.files(model)))
            self.assertEqual(list(dest.parent.glob(".prepare-*")),[])
            old=[p.stat().st_mtime_ns for p in paths]
            with patch.object(sources.Resource,"decode",side_effect=AssertionError):
                self.assertEqual(workspace.ensure(model),dest)
            self.assertEqual([p.stat().st_mtime_ns for p in paths],old)
            path,ref=workspace.reference(model+"_hi.zft")
            self.assertEqual(ref["source_sha256"],sources.lookup(model).pins[0])
            path.write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError,"Modified"):
                workspace.ensure(model)
            self.assertEqual(path.read_bytes(),b"unexpected")
