"""Light records in the add-on catalogue must not alias each other or the originals."""
import os
from pathlib import Path
import struct
import unittest
import zlib

import mmh3
import numpy as np

import lamp_catalog as catalog
from late_vehicle_package import directory, ENTRY, STORED, system, u


class SecondaryLamps(unittest.TestCase):
    AUX = (0xe111fc4e, 0xe9e7bce0)
    DAY = (0x084a80d6, 0x7c78402d)
    TAIL = (0xb1cfc52b, 0x4a467c56)

    def test_only_measured_daytime_optics_are_shared_with_circuits(self):
        import light_circuits
        self.assertEqual(struct.pack("<Q", light_circuits._DAYTIME), struct.pack("<II", *self.DAY))
        self.assertEqual(catalog.DAYTIME_OPTICS, {"warm": 0x20f1cded, "white": 0x08acb399})
        self.assertEqual(light_circuits._WHITE_DRL, catalog.DAYTIME_OPTICS["white"])
        self.assertEqual(light_circuits._WARM_DRL, catalog.DAYTIME_OPTICS["warm"])
        for variant in catalog.DAYTIME_OPTICS.values():
            self.assertTrue(set(light_circuits._DRL_CONTACTS).issubset(catalog._DAY_ANCHORS[variant]))
        self.assertEqual(set(catalog._DAY_ANCHORS)-set(catalog.DAYTIME_OPTICS.values()),
                         {0x875a01c9, 0xf10a11a3, 0x45466e45})

    @staticmethod
    def slot(kind, variant, xyz, axis=(0,1,0), reserved=0):
        return struct.pack("<12f4I", *xyz, xyz[0], *axis, axis[0], 0,0,1,0,
                           *kind, variant, reserved)

    def check_translation(self, raw, joints, deltas):
        original = bytes(raw)
        out = catalog.transform(raw, dict(revision=1, joints=joints))
        self.assertEqual(raw, original)
        self.assertEqual(len(out), len(deltas)*64)
        for i,delta in enumerate(deltas):
            at = i*64
            self.assertEqual(out[at+16:at+64], original[at+16:at+64])
            if delta is None:
                self.assertEqual(out[at:at+16], original[at:at+16])
                continue
            p = np.array(struct.unpack_from("<3f", original, at)) + delta
            np.testing.assert_allclose(struct.unpack_from("<4f", out, at), [*p,p[0]], atol=1e-6)

    def test_auxiliary_follows_parent_translation_without_using_outer_aim(self):
        from unittest.mock import patch
        bones, final = [], []
        for i,(name,x,dy) in enumerate((("headlight_m",.5,.063), ("headlight_m1",-.5,.04),
                                        ("headlight_r",.5,.31))):
            start = np.eye(4)
            start[3,0] = x
            bones.append(dict(index=i, name=name, bind_matrix=start.ravel().tolist()))
            end = start.copy()
            end[3,1] += dy
            if name=="headlight_r":
                end[:3,:3] = [[0,1,0],[-1,0,0],[0,0,1]]
            final.append(end)
        with patch("physics_pose.frames", return_value=np.array(final)):
            joints = catalog.fitted(object(), bones)["joints"]
        raw = self.slot(self.AUX,0x2ffc0e58,(.5002,0,0)) + self.slot(self.AUX,0x512221ba,(-.5,0,0))
        self.check_translation(raw,joints,[(0,.063,0),(0,.04,0)])
        self.check_translation(raw,{"headlight_r":joints["headlight_r"]},[None,None])

    def test_rear_standoff_keeps_its_own_axis_even_with_a_closer_outside_lamp(self):
        joints = dict(taillight_r=dict(origin=[.49,-.099,0],offset=[.1,0,0]),
                      taillight_m1=dict(origin=[.44,-.08,0],offset=[0,.02,0]),
                      taillight_m2=dict(origin=[-.5,-.05,0],offset=[0,.03,0]),
                      taillight_m3=dict(origin=[-.3,-.10,0],offset=[0,.04,0]))
        raw = (self.slot(self.TAIL,0xce2b42de,(.5,0,0),(-.6,-.8,0)) +
               self.slot(self.TAIL,0x11434323,(-.5,0,0),(0,-1,0)) +
               self.slot(self.TAIL,0x179ee099,(-.3,0,0),(0,-1,0)))
        self.check_translation(raw,joints,[(0,.02,0),(0,.03,0),(0,.04,0)])
        del joints["taillight_m1"]
        self.check_translation(raw[:64],joints,[None])

    def test_daylight_middle_rear_and_unconfirmed_case_are_independent(self):
        joints = dict(drlight_rf=dict(origin=[.5,0,0],offset=[0,.1,0]),
                      drlight_mf1=dict(origin=[.4,0,0],offset=[0,.2,0]),
                      drlight_mr=dict(origin=[0,-2,0],offset=[0,.3,0]))
        raw = (self.slot(self.DAY,0x08acb399,(.4,0,0)) +
               self.slot(self.DAY,0x875a01c9,(.5,0,0)) +
               self.slot(self.DAY,0x45466e45,(0,-2,0),(0,-1,0)) +
               self.slot(self.DAY,0x08acb399,(.588,0,0)) +
               self.slot(self.DAY,0x45466e45,(.5,0,0)))
        self.check_translation(raw,joints,[(0,.2,0),(0,.1,0),(0,.3,0),None,None])

    def test_ambiguous_unknown_unverified_or_stationary_remains_byte_exact(self):
        p = (.5,0,0)
        joints = dict(headlight_m=dict(origin=p,offset=[0,.1,0]),
                      headlight_m1=dict(origin=p,offset=[0,.2,0]),
                      drlight_mf=dict(origin=p,offset=[0,0,0]),
                      taillight_m1=dict(origin=p,offset=[0,.1,0]))
        raw = (self.slot(self.AUX,0x2ffc0e58,p) + self.slot(self.DAY,0x875a01c9,p) +
               self.slot(self.TAIL,0x179ee099,p) + self.slot((0xb5719b70,0xbcff8442),0x81cd25a3,p))
        self.check_translation(raw,joints,[None]*4)
        del joints["headlight_m1"]
        raw = (self.slot(self.AUX,1,p) + self.slot(self.AUX,0x3fd7f01b,p,reserved=1) +
               self.slot(self.AUX,0x4e019e39,(.502,0,0)))
        self.check_translation(raw,joints,[None]*3)


class Lights(unittest.TestCase):
    def setUp(self):
        self.joint = dict(origin=[1,2,0], offset=[-.3, .15, .16],
                          basis=[[0,1,0],[-1,0,0],[0,0,1]])
        self.layout = dict(revision=1, joints=dict(headlight_r=self.joint))
        self.raw = struct.pack("<12f4I",1.01,2,0,1.01, 0,1,0,0, 0,0,1,0,
                               0x92f4c1ac,0x2c9f9d62,3,44)

    def test_move_offset_direction_and_up_without_changing_selectors(self):
        tail = self.raw[:48]+struct.pack("<4I",0xb1cfc52b,0x4a467c56,7,2)
        other = self.raw[:48]+bytes(16)
        far = struct.pack("<4f",2,3,0,2)+self.raw[16:]
        changed = catalog.transform(self.raw+tail+other+far, self.layout)
        np.testing.assert_allclose(struct.unpack_from("<12f",changed),
                                   [.7,2.16,.16,.7,-1,0,0,-1,0,0,1,0],atol=1.e-6)
        self.assertEqual(changed[48:], self.raw[48:]+tail+other+far)
        self.layout["joints"]["headlight_l"]=dict(self.joint,offset=[0,0,0])
        self.assertEqual(catalog.transform(self.raw,self.layout), self.raw)

    def test_long_vehicle_lamp_needs_both_verified_joint_and_spatial_bounds(self):
        cache = {"low":np.array([-4,-6,-4]), "high":np.array([4,5,4]),
                 "pivots":{"headlight_r":[1,4.7,0]}}
        def check(y,delta=0,axis=0):
            start = np.array([1,y,0])
            return catalog.within_body("headlight_r",start,start+[axis,delta,0],
                                       "archive","donor",cache)
        self.assertTrue(check(4.7,-.4))
        self.assertTrue(check(4.7,.3))
        self.assertFalse(check(4.6))
        self.assertFalse(check(4.7,.31))
        self.assertFalse(check(4.7,0.,4.))
        with self.assertRaisesRegex(ValueError,"transform"):
            catalog.transform(self.raw,dict(self.layout,joints=dict(
                headlight_r=dict(self.joint,origin=[1,4.7,0]))))

    def test_reject_invalid_transforms_and_arrays(self):
        for x in (dict(offset=[0,0,float("inf")]), dict(origin=[4,5,6]),
                  dict(extra=1), dict(basis=np.diag([-1,1,1])),dict(offset=[1])):
            with self.assertRaises(ValueError):
                catalog.transform(self.raw,dict(self.layout,joints=dict(headlight_r=dict(self.joint,**x))))
        with self.assertRaisesRegex(ValueError,"coordinate"):
            catalog.transform(self.raw[:12]+bytes(4)+self.raw[16:],self.layout)
        with self.assertRaisesRegex(ValueError,"list"):
            catalog.transform(self.raw[:-1],self.layout)
        with self.assertRaisesRegex(ValueError,"allocation"):
            catalog.source(bytes(), [], bytes(192)+struct.pack("<IIQ",3,2,7))

    def test_multiple_addons_in_actual_catalogue(self):
        from startup_family import extend
        from donor_profiles import PINS
        path = os.environ.get("FORGE_TEST_DATA_ARCHIVE")
        if not path:
            self.skipTest("set FORGE_TEST_DATA_ARCHIVE next to authorized packs.rpf")
        with Path(path).with_name("packs.rpf").open("rb") as file:
            file.seek(ENTRY)
            stock = zlib.decompress(file.read(STORED))
        blocks = directory(stock)

        def data(body, table, i):
            _, n, p = table[i-1]
            return body[system(p):system(p)+n]

        def group(body, table, name):
            h = mmh3.hash64(name.encode(), signed=False)[0]
            rows = data(body,table,75)
            row, = [rows[a:a+208] for a in range(0,len(rows),208) if u("Q",rows,a+24)==h]
            return row

        for donor in PINS:
            parent = group(stock,blocks,donor)
            pool, original = catalog.source(stock,blocks,parent)
            key = next(a for a in range(0,len(original),64)
                       if struct.unpack_from("<II",original,a+48)==(0x92f4c1ac,0x2c9f9d62))
            point = struct.unpack_from("<3f",original,key)
            layouts = {name:dict(revision=1,joints=dict(headlight_l=dict(origin=point,offset=[0,delta,0])))
                       for name,delta in (("unit_lamp_a",.03),("unit_lamp_b",-.01))}
            result = extend(stock,"unit_lamp_a",donor=donor,lighting=layouts,
                            _packages=[(name,None,None,None) for name in layouts])
            table = directory(result)
            for i in (121,75,pool):
                self.assertTrue(data(result,table,i).startswith(data(stock,blocks,i)))
            pointers = {u("Q",parent,200)}
            for name,profile in layouts.items():
                child = group(result,table,name)
                child_pool, raw = catalog.source(result,table,child)
                pointers.add(u("Q",child,200))
                self.assertEqual(child_pool,pool)
                self.assertNotEqual(original,raw)
                self.assertEqual(raw,catalog.transform(original,profile))
            self.assertEqual(len(pointers),3)
