"""Source identity, variable info layouts, auxiliary owners and separated wheel sockets."""
from hashlib import sha256
import struct
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np

import component_catalog as cat
from donor_profiles import PINS
import donor_sources as sources
import reference_data
from startup_package import info_resource
from late_vehicle_package import directory, system
from test_component_catalog import Catalog
from startup_component import prepare


def info(kinds, donor="test", extra=True):
    data = bytearray(256)
    refs,root = kinds.index(7)+1, kinds.index(cat.INFO_ROOT)+1
    owner = kinds.index(cat.OWNER)+1
    n = 1+int(extra)
    blocks = []
    for k in kinds:
        value = bytearray()
        if k==cat.INFO_ROOT:
            value = bytearray(184)
            struct.pack_into("<IIQ",value,40,n,n,refs)
        if k==cat.OWNER:
            value = bytearray(192*n)
            for i,key in enumerate((donor,"secondary")[:n]):
                struct.pack_into("<Q",value,192*i+8,cat.identity(key))
        if k==7:
            value = b"".join(struct.pack("<Q",owner|((192*i)<<20)) for i in range(n))
        blocks.append((k,len(value),0x50000000+len(data)))
        data.extend(value)
    struct.pack_into("<Q",data,8,0x50000080)
    struct.pack_into("<I",data,32,root)
    for field in (40,56):
        struct.pack_into("<Q",data,field,0x50000000+len(data))
    struct.pack_into("<HH",data,76,len(kinds),len(kinds))
    for block in blocks:
        data.extend(struct.pack("<IIQ",*block))
    return data


class ReferenceShapes(unittest.TestCase):
    def test_texture_name_relocated_on_page_boundary(self):
        for prefix, separated in ((144, False), (65520, True)):
            ref = 65600 if separated else prefix + 16
            data = bytearray(ref+16)
            struct.pack_into("<QI",data,prefix,6,0x76543210)
            struct.pack_into("<Q",data,ref+8,17)
            links = {48:ref,ref:prefix+5}
            f = SimpleNamespace(v=data,ptr=links.__getitem__)
            self.assertEqual(reference_data.texture_name_hash(f,0),0x76543210)
            struct.pack_into("<QI",data,prefix-16,6,0x76543210)
            links[ref] -= 16
            with self.assertRaises(ValueError):
                reference_data.texture_name_hash(f,0)
            if separated:
                links[ref] += 16
                struct.pack_into("<Q",data,ref+8,0)
                with self.assertRaises(ValueError):
                    reference_data.texture_name_hash(f,0)

    def test_float_positions_preserve_joint_and_deformation_streams(self):
        from donor_deformation import rigid_samples, PHYSICAL
        v, p = bytearray(1024), bytearray(192)
        links = {80:100,100:120,120:140,148:180,180:208,216:240,304:400}
        f = SimpleNamespace(v=v,p=p,ptr=links.__getitem__,draw=0)
        v[108] = v[156] = 1
        struct.pack_into("<I",v,248,len(p)//4)
        struct.pack_into("<Q",v,264,PHYSICAL)
        struct.pack_into("<Q",v,712,2<<10)
        v[400],v[480],v[532] = 96,128,144
        v[608],v[660],v[628],v[641],v[693] = 12,6,1,8,16
        struct.pack_into("<I",p,0,0x3063)
        struct.pack_into("<I",p,68,0x4842)
        struct.pack_into("<6f",p,96,-1,2,3,4,0,6)
        struct.pack_into("<BB",p,128,7,9)
        struct.pack_into("<QQ",p,144,21,34)
        ((ids,coords,damage),) = tuple(rigid_samples(f,0))
        self.assertEqual(ids.tolist(),[7,9])
        self.assertEqual(coords.tolist(),[[-1,2,3],[4,0,6]])
        self.assertEqual(damage.tolist(),[21,34])
        v[608] = 8
        with self.assertRaisesRegex(ValueError,"descriptor"):
            list(rigid_samples(f,0))
        v[608] = 12
        struct.pack_into("<f",p,100,np.inf)
        with self.assertRaisesRegex(ValueError,"Non-finite"):
            list(rigid_samples(f,0))


class ReferenceIndex(unittest.TestCase):
    def test_pins_match_all_originals(self):
        for name, pins in PINS.items():
            row = sources.lookup(name)
            self.assertEqual(row.pins, pins[:4])
        data = sources._load()
        self.assertEqual(len(data),327)
        self.assertEqual(sum(r.catalogue is not None for r in data.values()),324)
        self.assertGreater(len({t.split for r in data.values() for t in r.fragments}),1)
        with self.assertRaises(ValueError):
            sources.verify_inventory(set(data)-{next(iter(data))})
        with self.assertRaises(ValueError):
            sources.lookup("../donor")

    def test_member_limits_and_combined_digest(self):
        stream = (13,16,"a"*64)
        digest = sha256(bytes(16)).hexdigest()
        valid = [16,1,digest,stream]
        row = sources.unpack(valid,False)
        self.assertEqual(row.assemble([bytes(16)],fragment=False),bytes(16))
        with self.assertRaises(ValueError):
            row.assemble([bytes(17)],fragment=False)
        for args in ([0,1,digest,(1,1<<32,digest)], [3,1,digest,stream], [16,0,digest,stream]):
            with self.assertRaises(ValueError):
                sources.unpack(args,False)
        with self.assertRaises(ValueError):
            sources.unpack(valid,True)

    def test_independent_auxiliary_owners_and_shifted_catalogues(self):
        for layout in cat.LINK_LAYOUTS:
            catalog = Catalog(layout,[("test",4,28,90)]).build()
            expected = (0,1,sha256(catalog).hexdigest())
            for kinds in cat.INFO_TYPES:
                for extra in (False,True):
                    src = info(kinds,extra=extra)
                    a = info_resource(src,"own_a","test")
                    b = info_resource(src,"own_b","test")
                    _,_,fields = cat.info_contract(a[16:],"own_a")
                    self.assertEqual(len(fields),1+extra)
                    for off in fields:
                        self.assertNotEqual(a[16+off:24+off],b[16+off:24+off])
                        self.assertNotIn(a[16+off:24+off],src)
                    with patch.object(cat,"source_for",return_value=expected):
                        linked=cat.link_donor_info(a,catalog,"own_a","test")
                        self.assertEqual(len(directory(linked[16:])),len(kinds)+len(cat.LINKED_TYPES))
                        refs,_,_=prepare(linked, [None]*121, "own_a", lambda *_: 4, bytearray())
                        self.assertEqual(len(refs),1)
                        with self.assertRaisesRegex(ValueError,"catalog"):
                            cat.link_donor_info(a,catalog+b"x","own_a","test")
                        if extra:
                            tamper = bytearray(a)
                            tamper[16+fields[-1]] ^= 1
                            with self.assertRaises(ValueError):
                                cat.link_donor_info(tamper,catalog,"own_a","test")

    def test_wrong_ownership_and_duplicate_root_reference(self):
        kinds = min(cat.INFO_TYPES,key=len)
        data = info(kinds)
        with self.assertRaises(ValueError):
            info_resource(data,"addon","other")
        tag,_,p=directory(data)[kinds.index(7)]
        data[system(p)+8:system(p)+16] = data[system(p):system(p)+8]
        with self.assertRaisesRegex(ValueError,"references"):
            info_resource(data,"addon","test")

    def test_each_wheel_uses_its_own_child_and_keeps_visual_offset(self):
        poses = np.tile(np.eye(4)[:,:3],(12,1,1))
        names = ("wheel_lr","wheel_rf","wheel_lf","wheel_rr")
        groups, bones = {}, []
        fragment = SimpleNamespace(v=bytearray(128))
        for name,i in zip(names,(11,4,0,9)):
            groups[name] = dict(children=[i])
            poses[i,3,1] = i
            fragment.v[i+16] = 8
            bones.append(dict(name=name,pivot=[.02,i,0.]))
        tables = None,None,poses,list(range(12)),groups
        with patch("physics_pose._physical_parts",return_value=tables), patch(
                "physics_pose._box",return_value=np.array([[-.1,-.3,-.3],[.1,.3,.3]])):
            output = reference_data.wheel_mounts(fragment,bones)
            self.assertEqual([x["centre"] for x in output],[b["pivot"] for b in bones])
            groups["wheel_rf"]["children"] = [5]
            with self.assertRaises(ValueError):
                reference_data.wheel_mounts(fragment,bones)
            groups["wheel_rf"]["children"] = [4,5]
            with self.assertRaises(ValueError):
                reference_data.wheel_mounts(fragment,bones)
