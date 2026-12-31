import hashlib
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import drive_profiles as profiles
import handling_catalog as handling
import handling_info
from late_vehicle_package import hash32, u


class SelectionTests(unittest.TestCase):
    def test_explicit_and_implicit(self):
        self.assertEqual(profiles.choice({},"structure"),"structure")
        for value in (None,False,4,"..","a/xx","x"*66,[]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                profiles.choice(dict(private_handling_info=True,handling_profile=value),"structure")
        with self.assertRaises(ValueError):
            profiles.choice(dict(handling_profile="family"),"structure")
        self.assertEqual(profiles.choice(dict(privateHandlingInfo=True,handlingProfile="family"),
                                         "structure",manifest=True),"family")

    def test_unknown_extent_fails_closed(self):
        import io
        from unittest.mock import Mock
        archive=Mock()
        archive.open.return_value=io.BytesIO(b"corrupt")
        with patch.object(profiles,"EXTENT",(0,7,"0"*64)), self.assertRaises(ValueError):
            profiles.members(archive)


@unittest.skipUnless(os.environ.get("FORGE_TEST_DATA_ARCHIVE"),"requires local original archives")
class RealHandling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data=Path(os.environ["FORGE_TEST_DATA_ARCHIVE"])
        cls.archive=data.with_name("packs.rpf")
        cls.source=handling.original(data)
        cls.available,cls.failures=profiles.catalogue(cls.archive)

    def test_accounting_types_and_early_dependencies(self):
        self.assertEqual(len(self.available)+len(self.failures),327)
        self.assertTrue(set(self.available).isdisjoint(self.failures))
        self.assertGreater(len(self.available),100)
        self.assertGreaterEqual(len({entry.member.size for entry in self.available.values()}),3)
        self.assertGreaterEqual(len({entry.components for entry in self.available.values()}),8)
        self.assertEqual(self.available["infernus2"].mass,1575)
        for profile in ("phoenix","deviant","italirsx","schafter3"):
            ref=handling_info.source(profile)
            self.assertEqual(ref,self.available[profile].member)
        with self.assertRaises(ValueError):
            profiles.require(next(iter(self.failures)),self.archive)

    def test_all_eligible_sources_are_reversible_and_independent(self):
        donors={"drive_"+k:k for k in self.available}
        for name,donor in donors.items():
            raw=handling_info.clone(self.archive,name,donor)
            at=handling_info.owner_field(raw[16:])
            self.assertEqual(u("Q",raw,16+at),handling_info.owner_id(name))
            self.assertNotEqual(u("Q",raw,16+at),handling_info.owner_id(donor))
            self.assertEqual(handling_info.inspect_private(raw,name,donor,archive=self.archive),hash32(name))
            with self.assertRaises(ValueError):
                handling_info.inspect_private(raw[:-1]+bytes([raw[-1]^1]),name,donor,archive=self.archive)
        stock=handling.split(self.source)
        extended=handling.split(handling.extend(self.source,donors,donors=donors,archive=self.archive))
        for kind,b in stock.items():
            if kind!=62:
                self.assertEqual(extended[kind][:len(b)],b)
        strides=profiles.sizes(self.source)
        for i,name in enumerate(sorted(donors)):
            p=len(stock[79])+72*i
            row=extended[79][p:p+72]
            self.assertEqual(u("I",row,8),hash32(name))
            profile=self.available[donors[name]]
            components=profiles.components(extended,row,strides)
            self.assertEqual(u("f",components[65],8),profile.mass)
            self.assertEqual(u("f",components[86],8),profile.steering)
            self.assertEqual(u("f",components[86],96),profile.bias)
            self.assertGreaterEqual(u("Q",components[96],8)>>20,len(stock[105]))

    def test_active_secondary_payload_is_private_and_never_advertises_other_keys(self):
        import zlib
        from late_vehicle_package import directory, system
        positions=set()
        with self.archive.open("rb") as src:
            for profile in self.available.values():
                if profile.member.size < 30000:
                    continue
                src.seek(profile.member.offset)
                old=zlib.decompress(src.read(profile.member.stored))
                name="isolated_"+profile.name
                previous=profiles.entries(old)
                capacity=directory(old)[2][1]//14880
                self.assertIn(capacity,(2,4))
                self.assertEqual(len(previous),capacity)
                slot=profiles.selected_slot(old,hash32(profile.name))
                positions.add(u("Q",old,slot+16)>>20)
                raw=handling_info.clone(self.archive,name,profile.name)
                body=raw[16:]
                self.assertEqual(set(profiles.entries(body,private=True)),{hash32(name)})
                selected=profiles.selected_slot(body,hash32(name),private=True)
                self.assertEqual(body[selected+4:selected+32],old[slot+4:slot+32])
                start=system(directory(old)[0][2])
                self.assertEqual(body[96:start],old[96:start])
                self.assertEqual(u("Q",body,handling_info.owner_field(body)),handling_info.owner_id(name))
                bad=bytearray(old)
                bad[slot+24]=0
                with self.assertRaises(ValueError):
                    profiles.selected_slot(bad,hash32(profile.name))
                bad=bytearray(raw)
                struct.pack_into("<Q",bad,16+selected+16,u("Q",body,selected+16)^(14880<<20))
                with self.assertRaises(ValueError):
                    handling_info.inspect_private(bad,name,profile.name,archive=self.archive)
        self.assertEqual(positions,{0,14880,29760})

    def test_variable_axles_and_maps_remain_validated(self):
        from copy import deepcopy
        blocks=handling.split(self.source)
        strides=profiles.sizes(self.source)
        tested=set()
        for i in range(0,len(blocks[79]),72):
            row=blocks[79][i:i+72]
            try:
                result=profiles.components(blocks,row,strides)
            except ValueError:
                continue
            for key in profiles.MAPS.keys() & result.keys() - tested:
                changed=deepcopy(blocks)
                n,_,p=struct.unpack_from("<IIQ",row,16)
                offset=next(v>>20 for v in struct.unpack_from(f"<{n}Q",blocks[7],p>>20) if v&0xfffff==key)
                changed[key][offset+16]^=1
                with self.assertRaisesRegex(ValueError,"map"):
                    profiles.components(changed,row,strides)
                tested.add(key)
        self.assertEqual(tested,profiles.MAPS.keys())

    def test_four_profile_byte_parity(self):
        donors={"vfqa_"+c:c for c in ("phoenix","deviant","schafter3","italirsx")}
        result=handling.extend(self.source,donors,donors=donors)
        self.assertEqual(hashlib.sha256(result).hexdigest(),
                         "2188800e69043aaba4be36bdabd685414a321ddeed3af6d6044b56b784e26050")

    def test_shared_structure_independent_coefficients_and_axle_rejection(self):
        donors={"first":"sultan","second":"sultan"}
        out=handling.split(handling.extend(self.source,donors,{"first":{"fMass":1555}},
                                          donors=donors,archive=self.archive))
        strides=profiles.sizes(self.source)
        one=profiles.components(out,out[79][-144:-72],strides)
        two=profiles.components(out,out[79][-72:],strides)
        self.assertEqual(u("f",one[65],8),1555)
        self.assertEqual(u("f",two[65],8),self.available["sultan"].mass)
        self.assertNotEqual(u("Q",one[96],8),u("Q",two[96],8))
        refs=u("Q",out[79],len(out[79])-72+24)>>20
        off=next(v>>20 for v in struct.unpack_from("<6Q",out[7],refs) if v&0xfffff==96)
        struct.pack_into("<HH",out[96],off+16,3,3)
        with self.assertRaises(ValueError):
            profiles.components(out,out[79][-72:],strides)
        with self.assertRaises(ValueError):
            handling.extend(self.source,donors,{"first":{"fSuspensionRaise":.01}},donors=donors,
                            archive=self.archive)
