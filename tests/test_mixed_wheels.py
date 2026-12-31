"""Hybrid wheel fitting and native mount schema checks."""
import math
import struct
import unittest

from late_vehicle_package import hash32
from component_catalog import identity
from startup_component import WHEEL_HEADER, WHEEL_DATA
from wheel_assembly import CORNERS, FAMILIES, select_components, retained_brake_scales
from wheel_fit import catalog_mounts, dimensions, mixed_fit


def rows():
    return b"".join(struct.pack("<I6f",hash32("wheel_"+k),.3,.4,.18 if k[1]=="f" else .28,
                                .2 if k[1]=="f" else .25,.03,.13)
                    for k in ("rr","lf","lr","rf"))


def catalog(name):
    fields = ("wheelBone", "wheelWidth", "wheelRadius", "rimWidth", "rimRadius",
              "brakediscWidth", "brakediscRadius")
    raw = bytearray(b"PSIN"+struct.pack(">I",224))
    for k,n in ((WHEEL_DATA,112),(WHEEL_HEADER,56)):
        raw.extend(struct.pack("<IIQ",k,n,0xaaaaaaaaaaaaaaaa))
    raw.extend(bytes(8)+rows()+struct.pack("<8xQIIQ32x",identity(name),4,4,1))
    raw.extend(b"LSCH"+struct.pack(">I",40+16*len(fields)))
    raw.extend(struct.pack("<I12xQ6xH",WHEEL_DATA,0xaaaaaaaaaaaaaaaa,len(fields)))
    for i,word in enumerate(fields):
        raw.extend(struct.pack("<4I",hash32(word),4*i,0x21 if i else 0x4a,0))
    return raw


class MixedWheels(unittest.TestCase):
    def test_named_fields_and_asymmetric_records(self):
        c = catalog("another_donor")
        spec = catalog_mounts(c,"another_donor")
        self.assertAlmostEqual(spec["lf"].wheel_width,.3)
        self.assertAlmostEqual(spec["lf"].disc_radius,.13)
        self.assertAlmostEqual(spec["rr"].disc_width,.03)
        self.assertAlmostEqual(spec["lr"].rim_radius,.25)
        self.assertAlmostEqual(spec["rf"].rim_width,.18)
        with self.assertRaisesRegex(ValueError,"one native"):
            catalog_mounts(c,"missing")
        c[-16] ^= 1
        with self.assertRaisesRegex(ValueError,"wheel fields"):
            catalog_mounts(c,"another_donor")

    def test_rotor_dimensions_allow_absence_but_reject_partial_or_invalid_values(self):
        for width,radius in ((.01,0),(0,.1),(.1,.45),(math.nan,.2),(-.1,.2),(.01,math.inf)):
            payload = bytearray(rows())
            struct.pack_into("<ff",payload,20,width,radius)
            with self.assertRaisesRegex(ValueError,"brake dimensions"):
                dimensions(payload)
        struct.pack_into("<ff",payload,20,0.,0.)
        self.assertEqual(dimensions(payload)["rr"].disc_radius,0.)

    def test_same_catalogue_clearance_for_all_lods_when_rolling_parts_are_replaced(self):
        from wheel_assembly import WheelPlan
        native = dimensions(rows())
        bones = [dict(name=part+"_"+c) for c in CORNERS for part in ("brakedisc","caliper")]
        radii = {c:(.4, .2 if c[1]=="f" else .15) for c in CORNERS}
        plan = WheelPlan(("rims","tyres"),{},radii,mounts=native)
        for samples in ({},None,{"wrongLOD":None}):
            sizes = retained_brake_scales(plan,1,samples,bones)
            for c in CORNERS:
                for part in ("brakedisc","caliper"):
                    self.assertAlmostEqual(sizes[part+"_"+c],1. if c[1]=="f" else .6)
            no_rotors = plan._replace(components=plan.components+("brakediscs",))
            keys = retained_brake_scales(no_rotors,1,samples,bones)
            self.assertEqual(set(keys),{"caliper_"+c for c in CORNERS})

    def test_invalid_radii_and_ambiguous_parts(self):
        for v in (0,-1,.49,math.nan,math.inf):
            p = bytearray(rows())
            struct.pack_into("<f",p,16,v)
            with self.assertRaises(ValueError):
                dimensions(p)
        with self.assertRaisesRegex(ValueError,"separate"):
            select_components({c:(c,{"rims","tyres"}) for c in CORNERS},retain_tyres=True)

    def test_donor_tyres_constrain_each_rim_and_its_brakes_without_changing_sockets(self):
        roles = {(c,k):(c,{k}) for c in CORNERS for k in FAMILIES}
        normal = select_components(roles)
        self.assertEqual(set(normal.components),FAMILIES)
        both = select_components(roles,retain_tyres=True)
        self.assertEqual(set(both.components),FAMILIES-{"tyres"})
        self.assertFalse(any(k=="tyres" for c,k in both.bindings))
        diagnostics = {c:dict(families=dict(rims=dict(radius=.3,width=.31))) for c in CORNERS}
        both=both._replace(diagnostics=diagnostics)
        result = mixed_fit(both,dimensions(rows()))
        self.assertEqual(result.bindings,both.bindings)
        for corner in CORNERS:
            sx,sy,sz=result.scales[corner]
            self.assertEqual(sy,sz)
            self.assertAlmostEqual(sy*.3,.2 if corner[1]=="f" else .25)
            self.assertLessEqual(sx*.31,(.18 if corner[1]=="f" else .28)+1e-7)
            self.assertNotIn("nativeWheel",diagnostics[corner])
        self.assertEqual(retained_brake_scales(result._replace(components=("rims",)),1,{},[]),{})
        self.assertIs(mixed_fit(normal,{}),normal)
