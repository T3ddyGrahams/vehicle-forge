import math
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import numpy as np

from collision_fit import compare_levels, describe, offsets, read_envelope
from reference_fragment import FragmentView, ReferenceFragment, VIRTUAL


def fixture():
    # A translated, obliquely rotated box. Two opposite corners miss the lateral extrema.
    buf = bytearray(768)
    for slot, target in ((16,64),(24,112),(40,192),(96,272),(240,512),
                         (384,448),(392,576),(448,512)):
        struct.pack_into("<Q", buf, slot, VIRTUAL+target)
    struct.pack_into("<4H", buf, 48, 1,1,1,1)
    struct.pack_into("<2H", buf, 424, 1,1)
    buf[288] = 6
    q = math.sqrt(.5)
    struct.pack_into("<16f", buf, 576, q,q,0,0, -q,q,0,0, 0,0,1,0, 1,2,3,1)
    for slot, xyz in ((160,(-1,0,2)), (176,(3,4,4)),
                      (544,(2,1,1)), (560,(-2,-1,-1)),
                      (304,(1+3*q,2+3*q,4)), (320,(1-3*q,2-3*q,2))):
        struct.pack_into("<3f", buf, slot, *xyz)
    return FragmentView(buf,b"")


class CollisionFit(unittest.TestCase):
    def test_projected_box_and_signed_axes(self):
        count, physical, visual = read_envelope(fixture())
        self.assertEqual(count,1)
        self.assertAlmostEqual(physical[0,0],1-3*math.sqrt(.5),places=6)
        self.assertIn("collision",describe(offsets(physical,visual)))
        self.assertIn("visual",describe(offsets(visual,physical)))
        self.assertEqual(offsets(np.array([[-1,-2,-3],[4,5,6]]),np.zeros((2,3))),
                         dict(left=1,rear=2,bottom=3,right=4,front=5,top=6))
        self.assertIn("below",describe(offsets(physical,physical)))

    def test_missing_children_or_corrupt_transform(self):
        for slot, fmt, value in [(16,"Q",0), (384,"Q",VIRTUAL+765), (240,"Q",VIRTUAL+500),
                                 (424,"H",2), (266,"H",1), (560,"f",3.), (304,"f",40.),
                                 (576,"f",float("nan")), (576,"f",2.), (160,"f",float("inf"))]:
            with self.subTest(slot=slot,value=value):
                f = fixture()
                struct.pack_into("<"+fmt, f.v, slot, value)
                with self.assertRaisesRegex(ValueError,"(?i)collision"):
                    read_envelope(f)

    def test_lod_disagreement_rejects_physics_changes_only(self):
        base = count, bounds, visible = read_envelope(fixture())
        self.assertEqual(len(compare_levels([base,base,(count,bounds,visible+1)])),3)
        for different in ((2,bounds,visible), (count,bounds+.05,visible)):
            with self.assertRaisesRegex(ValueError,"detail levels"):
                compare_levels([base,different,base])

    def test_external_tyres_use_every_axle_and_do_not_mutate_either_box(self):
        from collision_fit import include_catalogue_tyres
        from wheel_fit import Mount
        visible = np.array([[-.84,-1.9,-.3],[.84,1.9,.94]])
        col = np.array([[-1.,-2.,-.8],[1.,2.,1.]])
        before = visible.copy()
        positions, mounts = {}, {}
        for axle, y, z, track, radius, width in (
                ("f",1.3,-.25,1.6,.38,.2),("r",-1.56,-.27,1.54,.46,.32),
                ("m1",-.3,-.25,1.5,.4,.3),("m1_inr",-.3,-.25,1.22,.44,.28)):
            for side, sign in (("l",-1),("r",1)):
                positions["wheel_"+side+axle] = [sign*track*.5,y,z]
                mounts[side+axle] = Mount(width,radius,.14,.25,.02,.16)
        n, outer, filled = include_catalogue_tyres((12,col,visible),mounts,positions)
        self.assertEqual(n,12)
        self.assertIs(col,outer)
        np.testing.assert_array_equal(visible,before)
        np.testing.assert_allclose(filled,[[-.93,-2.02,-.73],[.93,1.9,.94]])
        self.assertAlmostEqual(offsets(outer,filled)["bottom"],.07)

    def test_rotated_pair_projects_width_separately_and_needs_valid_centres(self):
        from collision_fit import include_catalogue_tyres
        from wheel_fit import Mount
        level = (2,np.zeros((2,3)),np.zeros((2,3)))
        mounts = dict.fromkeys(("lr","rr"),Mount(.2,.4,.1,.2,0.,0.))
        positions = {"wheel_lr":np.array([-.8,-.6,0]),"wheel_rr":np.array([.8,.6,0])}
        _,_,filled = include_catalogue_tyres(level,mounts,positions)
        np.testing.assert_allclose(filled,[[-1.12,-.98,-.4],[1.12,.98,.4]])
        positions["wheel_lr"] = positions["wheel_rr"]
        with self.assertRaisesRegex(ValueError,"axle"):
            include_catalogue_tyres(level,mounts,positions)
        with self.assertRaisesRegex(ValueError,"paired wheel"):
            include_catalogue_tyres(level,mounts,{})

    def test_clearance(self):
        import import_rules
        import project
        from fit_scene import auto_fit
        from donor_profiles import PINS, TIERS
        path = project.ROOT / "examples/kiri86/kiri86.glb"
        doc, blob = project.read_geometry_source(path)
        p = project.new(path)
        cfg = p["config"]
        cfg.update(auto_fit(doc,blob,cfg))
        a = import_rules.Analysis(p,doc,blob)
        a.key = "fit.clearance"
        a.selected_path = path
        a.selected_reference = dict(source_sha256=PINS[p["template"]][TIERS.index("")],
            wheel_mounts=[dict(bone="wheel_"+k,centre=[x,y,0]) for k,x,y in
                          (("lf",-1,2),("rf",1,2),("lr",-1,-2),("rr",1,-2))])
        with patch("reference_fragment.ReferenceFragment",return_value=fixture()):
            import_rules.clearance(a)
        row = a.data["clearance"]
        self.assertEqual(row["children"],1)
        self.assertGreater(row["estimatedOffsets"]["front"],row["estimatedOffsets"]["rear"])
        self.assertGreater(row["estimatedOffsets"]["top"],row["estimatedOffsets"]["bottom"])
        self.assertIn("contact", a.rows[0]["action"])
        self.assertEqual(a.rows[0]["severity"],"Info")

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"),"Prepared donor required")
    def test_prepared_composites(self):
        from donor_profiles import TIERS, PINS, pinned_reference
        from reference_data import extract
        folder = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        checked = 0
        for donor in PINS:
            if not any((folder/(donor+tier+".zft")).exists() for tier in TIERS):
                continue
            with self.subTest(donor=donor):
                levels = []
                for tier in TIERS:
                    path = folder / (donor+tier+".zft")
                    pinned_reference(donor,tier,extract(path))
                    fragment = ReferenceFragment(path)
                    levels.append(read_envelope(fragment))
                    struct.pack_into("<Q",fragment.v,fragment.ptr(40)+48,0)
                    with self.assertRaisesRegex(ValueError,"collision dependency"):
                        read_envelope(fragment)
                self.assertEqual(len(compare_levels(levels)),len(TIERS))
                checked += 1
        self.assertGreater(checked,0)
