"""Source geometry and physical contacts must independently prove a plate light."""
from copy import deepcopy
import json
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
from late_vehicle_package import hash32
from plate_lamps import plan
import light_circuits as lc


def body_options(*,installed=(202,),inventory=(202,),circuits=(102,),target=102,primary=True,shared=False):
    """Two assemblies reference one visual. Only installed parts may qualify."""
    owner = lc.identity("vehicle")
    pools = {41:0x51019114,42:lc._CIRCUIT,44:lc._VISUAL,54:0x4a,56:0xfc1c7000,
             57:0xfc1c7000,75:0x78814510,118:lc._PART,119:lc._PART}
    data = {n:bytearray() for n in pools}
    def ids(row,offset,values):
        ref = len(data[54])<<20|54
        data[54].extend(struct.pack(f"<{len(values)}I",*values))
        struct.pack_into("<IIQ",row,offset,len(values),len(values),ref)
    def member(pool,size,key):
        row = data[pool] = bytearray(size)
        struct.pack_into("<I",row,8,key)
        return row
    group = member(75,208,10)
    struct.pack_into("<Q",group,24,owner)
    ids(group,40,inventory)
    child = member(56,240,11)
    struct.pack_into("<I",child,12,10)
    struct.pack_into("<Q",child,24,owner)
    appearance = member(41,144,12)
    struct.pack_into("<I",appearance,16,10)
    ids(appearance,32,installed)
    visual = member(44,48,13)
    struct.pack_into("<Q",visual,32,owner)
    for pool,key,refs in [(118,201,(102,) if shared else (101,)),(119,202,circuits)]:
        part = member(pool,72,key)
        struct.pack_into("<I",part,12,lc._PRIMARY if primary or pool==118 else 0)
        ids(part,32,(13,))
        ids(part,48,refs)
    for code,group in ((101,14),(target,15)):
        circuit = bytearray(80)
        struct.pack_into("<I",circuit,8,code)
        ids(circuit,16,(group,))
        ids(circuit,48,(25,))
        data[42].extend(circuit)
    body = bytearray(80+119*16)
    struct.pack_into("<Q",body,56,0x50000000+80)
    struct.pack_into("<H",body,76,119)
    for n in range(1,120):
        buf = data.get(n,b"")
        struct.pack_into("<IIQ",body,80+16*(n-1),pools.get(n,0),len(buf),0x50000000+len(body))
        body.extend(buf)
    return bytes(body)


class SharedPrimaryTest(unittest.TestCase):
    def switches(self, *, active=True, reverse=False, extra=False, **options):
        contacts = tuple(lc.Lamp(hash32(name),hash32(name),0x3941af2b67973bd3,31,
                                 (0.,0.,0.),bytes(64))
                         for name in ("brakelight_l","brakelight_r"))
        old, selected = lc.Wiring(101,(14,),(25,)),lc.Wiring(102,(15,),(25,))
        records = [selected,old] if reverse else [old,selected]
        lights = {14:(),15:contacts} if active else {14:contacts,15:()}
        if extra:
            lights[15] += (contacts[0],)
        index = lc.Index({lc.identity("vehicle"):records},lights,
                         {25:(0x6d5bc0dc,tuple(c.logical for c in contacts))},{},
                         steps={(25,c.logical):(1<<16,) for c in contacts})
        with patch.object(lc,"catalogue",return_value=index), \
                patch("title_data.stamp",return_value=("test.pak",())), \
                patch("title_data.read_catalogue",return_value=body_options(**options)) as read:
            observed = [lc.independent_stop_pair("vehicle","test.pak") for _ in range(3)]
            self.assertEqual(len(set(observed)),1)
            self.assertLessEqual(read.call_count,1)
            self.assertIsNone(index.resolve("vehicle"))
            self.assertEqual(index.by_body[lc.identity("vehicle")],records)
            return observed[0]

    def test_primary_assembly_is_shared_by_the_stop_pair_and_plate(self):
        for reverse in (True,False):
            with self.subTest(reverse=reverse):
                self.assertTrue(self.switches(reverse=reverse))
        self.assertTrue(self.switches(active=False,installed=(201,),inventory=(201,)))
        self.assertFalse(self.switches(active=False))
        self.assertFalse(self.switches(extra=True))
        self.assertFalse(self.switches(installed=(201,202)))
        self.assertFalse(self.switches(inventory=(201,)))
        self.assertFalse(self.switches(primary=False))
        self.assertFalse(self.switches(circuits=(101,102)))

    def test_no_contact_from_a_source_changed_during_resolution(self):
        selected = lc.Wiring(102,(15,),(25,))
        old = lc.Wiring(101,(14,),(25,))
        index = lc.Index({lc.identity("vehicle"):(old,selected)},{15:()},{25:(1,())},{})
        with patch("title_data.stamp",side_effect=[("a",1),("a",2)]), \
                patch("title_data.read_catalogue",return_value=body_options()):
            self.assertIsNone(lc.resolve_installed(index,"vehicle","a"))


class PlateLamps(unittest.TestCase):
    def setUp(self):
        self.binary = bytearray()
        self.doc = dict(nodes=[dict(name="rear",mesh=0)],scenes=[dict(nodes=[0])],
                        accessors=[],bufferViews=[],meshes=[dict(primitives=[])],materials=[])
        self.prims = self.doc["meshes"][0]["primitives"]
        self.config = {}
        self.rig = Rig()
        self.bones = []
        self.points = []
        self.bone("chassis",None)
        self.bone("boot",0)
        self.bone("boot_mesh",1)
        self.bone("bumper_r",0)
        self.index = SimpleNamespace(by_body={},sets={15:self.points},resolve=lambda donor:SimpleNamespace(sets=(15,)),
                                     commands=lambda row,logical:(0xc6a2c4f2,))
        self.placement = np.eye(4)
        self.plate()

    def bone(self,name,parent,x=0):
        self.bones.append(dict(index=len(self.bones),name=name,parent=parent,pivot=[x,-2.,.15]))

    def bulb(self,name="platelight",parent=3,x=0,cover=True):
        self.bone(name,parent,x)
        if cover:
            self.bone(name+"_glass",len(self.bones)-1,x)
        code = hash32(name)
        self.points.append(SimpleNamespace(joint=code,logical=code,kind=0x7b5e14be7f549727,offset=(0.,0.,0.)))

    def pair(self,parent=3):
        # The suffix is not a side indicator.
        self.bulb(parent=parent,x=.06)
        self.bulb("platelight1",parent,-.06)

    def accessor(self,xyz,kind):
        integer = kind=="SCALAR"
        data = np.asarray(xyz,dtype="<u2" if integer else "<f4").tobytes()
        slot = len(self.doc["accessors"])
        self.doc["bufferViews"].append(dict(buffer=0,byteOffset=len(self.binary),byteLength=len(data)))
        self.doc["accessors"].append(dict(type=kind,componentType=5123 if integer else 5126,
                                         bufferView=slot,count=len(xyz)))
        self.binary.extend(data)
        return slot

    def surface(self,shader,points):
        index = len(self.prims)
        material = dict(name=shader,extras=dict(sourceShader=shader))
        if shader=="vehicle_lightsemissive":
            material["emissiveFactor"] = [.8]*3
        self.doc["materials"].append(material)
        attrs = dict(POSITION=self.accessor(points,"VEC3"))
        indices = [j+i for j in range(0,len(points),4) for i in (0,1,2,0,2,3)]
        self.prims.append(dict(material=index,attributes=attrs,indices=self.accessor(indices,"SCALAR")))

    def plate(self,z=2.):
        self.surface("vehicle_licenseplate",[(-.15,0,z),(.15,0,z),(.15,.14,z),(-.15,.14,z)])

    def chip(self,xs,glass=True,y=.16):
        # Screen coordinates are Y-up, +Z rear. Two islands can share a primitive.
        points = [(x+dx,y,2.01+dz) for x in xs
                  for dx,dz in ((-.02,-.01),(.02,-.01),(.02,.01),(-.02,.01))]
        self.surface("vehicle_lightsemissive",points)
        if glass:
            self.surface("vehicle_vehglass",[(x,y-.001,z) for x,y,z in points])

    def marker(self,x=0,name="platelight",y=.15,z=2.02):
        i = len(self.doc["nodes"])
        self.doc["nodes"].append(dict(name=name,extras=dict(sourceJoint=5,pivot=[x,y,z])))
        self.doc["nodes"][0].setdefault("children",[]).append(i)

    def result(self):
        with patch("light_circuits.catalogue",return_value=self.index):
            return plan(self.doc,self.binary,self.config,self.bones,self.placement,self.rig,"vehicle")

    def variant(self,*,reverse=False,omit_control=False,omit_set=False,**options):
        active = lc.Wiring(102,(15,),(25,))
        old = active if options.get("shared") else lc.Wiring(101,(14,),(25,))
        groups = {14:()} if omit_set else {14:(),15:self.points}
        controls = {} if omit_control else {25:(0xc6a2c4f2,(hash32("platelight"),))}
        self.index = lc.Index({lc.identity("vehicle"):[active,old] if reverse else [old,active]},
                              groups,controls,{})
        with patch("title_data.current_archive",return_value="test.pak"), \
                patch("title_data.stamp",return_value=("test.pak",())), \
                patch("title_data.read_catalogue",return_value=body_options(**options)):
            return self.result()

    def test_only_the_installed_primary_body_selects_a_circuit(self):
        self.bulb()
        self.marker()
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                result = self.variant(reverse=reverse)
                self.assertEqual(list(result.positions),["platelight"])
                self.assertFalse(result.warnings)
                self.assertIsNone(self.index.resolve("vehicle"))
        # A usable spare circuit is no evidence for the installed part.
        self.assertFalse(self.variant(installed=(201,),inventory=(201,)).positions)
        self.config = dict(light_positions={"joint:platelight":True})
        manual = self.variant()
        self.assertFalse(manual.positions)
        self.assertEqual(manual.sources["platelight"]["reason"],"manual")

    def test_shared_circuit_is_one_record_with_one_link_per_part(self):
        self.bulb()
        self.marker()
        self.assertTrue(self.variant(shared=True).positions)
        self.assertFalse(self.variant(shared=True,installed=(201,202)).positions)
        self.assertFalse(self.variant(shared=True,circuits=(102,102)).positions)
        self.assertFalse(self.variant(shared=True,omit_control=True).positions)
        self.assertFalse(self.variant(shared=True,omit_set=True).positions)

    def test_registered_part_must_keep_its_own_links_after_relocation(self):
        from startup_family import verify_inherited_links
        from late_vehicle_package import directory
        stock = body_options(circuits=(7,102,9))
        table = directory(stock)
        verify_inherited_links(stock,table,119,202,(7,102,9))
        for ref,key,expected in [(118,202,(7,102,9)),(119,201,(7,102,9)),(119,202,(7,101,9)),
                                 (119,202,(7,9,102)),(119,202,(7,102))]:
            with self.subTest(ref=ref,key=key,expected=expected), self.assertRaises(ValueError):
                verify_inherited_links(stock,table,ref,key,expected)

    def test_uncertain_primary_or_foreign_circuit_retains_the_original(self):
        self.bulb()
        self.marker()
        for options in (dict(installed=(201,202)),dict(installed=(203,)),dict(installed=(202,202)),
                        dict(inventory=(201,)),dict(primary=False),dict(circuits=()),
                        dict(circuits=(101,102)),dict(circuits=(102,102)),dict(circuits=(103,),target=103)):
            with self.subTest(**options):
                result = self.variant(**options)
                self.assertFalse(result.positions)
                self.assertTrue(result.warnings)

    def test_byte_colours_keep_untagged_white_lenses_but_exclude_a_signal(self):
        self.pair()
        self.chip([.11,-.10])
        slot = len(self.doc["accessors"])
        offset = len(self.binary)
        self.doc["bufferViews"].append(dict(buffer=0,byteOffset=offset,byteLength=32))
        self.doc["accessors"].append(dict(type="VEC4",componentType=5121,bufferView=slot,count=8))
        self.prims[1]["attributes"]["_GTA5_COLOUR0"] = slot
        self.binary.extend(bytes((255,255,255,0))*8)
        for normalized in (False,True):
            self.doc["accessors"][slot]["normalized"] = normalized
            self.binary[offset+3] = 0
            good = self.result()
            self.assertEqual(len(good.positions),2)
            self.binary[offset+3] = 7
            self.assertFalse(self.result().positions)

    def test_islands_and_covers_are_preferred_and_inputs_are_immutable(self):
        self.pair()
        self.marker()
        self.chip([.11,-.10])
        self.doc["meshes"][0]["_source_primitives"] = [5,7,9]
        self.prims[1]["attributes"]["_GTA5_COLOUR0"] = self.accessor([(255.,255.,255.,0.)]*8,"VEC4")
        state = (self.doc,self.binary,self.config,self.bones,self.rig)
        before = deepcopy(state)
        result = self.result()
        self.assertEqual(state,before)
        self.assertEqual(result.warnings,[])
        np.testing.assert_allclose(result.positions["platelight"],[.11,-2.01,.16])
        np.testing.assert_allclose(result.positions["platelight1"],[-.10,-2.01,.16])
        self.assertEqual(result.owners["platelight1"],"joint:platelight1")
        row = result.sources["platelight1"]
        self.assertEqual((row["plate"],row["emitter"],row["cover"]),((0,5,0),(0,7,4),(0,9,4)))
        self.assertEqual((row["plateJoint"],row["lampJoint"]),("chassis","bumper_r"))
        self.assertTrue(row["applied"])
        json.dumps(result.sources,allow_nan=False)

    def test_single_contact_uses_single_marker_instead_of_one_side(self):
        self.bulb()
        self.marker()
        self.chip([.09,-.09])
        self.plate(-2.)
        result = self.result()
        self.assertEqual(list(result.positions),["platelight"])
        self.assertEqual(result.sources["platelight"]["kind"],"joint")
        np.testing.assert_allclose(result.positions["platelight"],[0.,-2.02,.15])

    def test_two_markers_use_transformed_coordinates_once(self):
        self.pair()
        self.marker(.07)
        self.marker(-.08,"platelight__vf_2")
        self.doc["nodes"][0]["translation"] = [.03,.01,.1]
        self.placement = np.diag([1.2,1.3,1.4,1.])
        self.placement[:3,3] = [.01,.02,-.04]
        result = self.result()
        np.testing.assert_allclose(result.positions["platelight1"],[-.05,-2.928,.228])
        self.assertEqual(result.sources["platelight1"]["pivot"],2)

    def test_one_centre_for_two_bulbs_preserves_one_per_half(self):
        self.pair(1)
        self.marker()
        self.rig.joints = {"trunk":"boot_mesh"}
        self.rig.selected = {(0,0):"trunk"}
        result = self.result()
        self.assertEqual(result.warnings,[])
        for name,x in (("platelight",.075),("platelight1",-.075)):
            np.testing.assert_allclose(result.positions[name],[x,-2.02,.15])
            row = result.sources[name]
            self.assertEqual((row["plateHinge"],row["lampHinge"],row["kind"]),("boot","boot","plateHalf"))

    def test_wrong_hinge_reports_but_never_moves_the_light(self):
        self.pair(1)
        self.rig.joints = {"rear_bumper":"bumper_r"}
        self.rig.selected = {(0,0):"rear_bumper"}
        self.marker()
        result = self.result()
        self.assertEqual((result.positions,result.owners),({},{}))
        self.assertEqual(len(result.warnings),1)
        for row in result.sources.values():
            self.assertEqual((row["plateHinge"],row["lampHinge"]),(None,"boot"))
            self.assertEqual(row["reason"],"differentPanel")
            self.assertFalse(row["applied"])
            self.assertEqual(len(row["target"]),3)

    def test_unverified_carrier_is_not_the_chassis(self):
        self.bone("unknown_attachment",0)
        self.bulb(parent=4)
        self.marker()
        result = self.result()
        self.assertEqual(result.positions,{})
        self.assertEqual(result.sources["platelight"]["reason"],"unknownMount")

    def test_manual_offsets_aim_and_inactive_entries_take_priority_per_bulb(self):
        self.pair()
        self.chip([-.11,.11])
        for setting in ("light_positions","headlamp_aim","inactive_lamp_edits"):
            with self.subTest(setting=setting):
                self.config = {setting:{"joint:platelight1":True}}
                result = self.result()
                self.assertEqual(list(result.positions),["platelight"])
                self.assertEqual(result.sources["platelight1"]["reason"],"manual")
                self.assertFalse(result.warnings)

    def test_explicit_masks_or_material_edits_are_not_repurposed(self):
        self.pair()
        self.chip([-.11,.11])
        self.marker()
        for config in (dict(lighting=dict(changes={"0:1:4":dict(role="ignore")})),
                       dict(lighting=dict(changes={"0:1":dict(role="brake")})),
                       dict(material_overrides={"vehicle_lightsemissive":{}})):
            self.config = config
            self.assertFalse(self.result().positions)
        self.config = dict(lighting=dict(changes={"0:1:30":dict(role="ignore")}))
        self.assertEqual(len(self.result().positions),2)

    def test_missing_source_evidence_keeps_stock_without_warning(self):
        self.bulb()
        self.chip([0.],glass=False)
        self.marker(y=.01)
        self.assertFalse(self.result().positions)
        self.assertFalse(self.result().warnings)
        self.marker()
        self.doc["materials"][0]["extras"] = {}
        self.assertFalse(self.result().positions)

    def test_no_contact_missing_controller_or_unverified_catalogue(self):
        self.marker()
        self.assertTrue(self.result().warnings)
        self.bulb()
        self.index.commands = lambda row,logical:(0x1234,)
        self.assertFalse(self.result().positions)
        self.index.resolve = lambda donor:None
        self.assertFalse(self.result().positions)
        with patch("light_circuits.catalogue",side_effect=OSError):
            result = plan(self.doc,self.binary,self.config,self.bones,self.placement,self.rig,"vehicle")
        self.assertFalse(result.positions)

    def test_other_functions_offsets_duplicates_and_foreign_children_are_retained(self):
        self.bulb(cover=False)
        self.marker()
        self.assertTrue(self.result().positions)
        for prop,value in (("logical",0),("kind",0),("offset",(.1,0.,0.))):
            with patch.object(self.points[0],prop,value):
                self.assertFalse(self.result().positions)
        self.points.append(self.points[0])
        self.assertFalse(self.result().positions)
        self.points.pop()
        self.bone("other_function",4)
        self.assertFalse(self.result().positions)

    def test_extra_missing_or_colocated_bulbs_are_not_guessed(self):
        self.pair()
        self.marker()
        self.points.pop()
        self.assertFalse(self.result().positions)
        self.points.append(SimpleNamespace(joint=hash32("platelight1"),logical=hash32("platelight1"),
                                           kind=0x7b5e14be7f549727,offset=(0.,0.,0.)))
        self.bones[6]["pivot"][0] = .06
        self.assertFalse(self.result().positions)
        self.bones[6]["pivot"][0] = -.06
        self.bulb("platelight_ls")
        self.assertFalse(self.result().positions)

    def test_duplicate_or_hidden_sources_and_asymmetric_markers(self):
        self.pair()
        self.marker(.10)
        self.assertFalse(self.result().positions)
        self.marker(.08,"platelight1")
        self.assertFalse(self.result().positions)
        self.marker(-.09,"platelight2")
        self.assertFalse(self.result().positions)
        self.rig.hidden = {2}
        self.assertEqual(len(self.result().positions),2)
        self.plate()
        self.assertFalse(self.result().positions)
        self.rig.hidden = {0}
        self.assertFalse(self.result().positions)

    def test_generic_local_marker_follows_orientation_and_does_not_create_contacts(self):
        self.bulb()
        self.marker()
        self.doc["nodes"][1] = dict(name="platelight",translation=[0.,.15,2.02])
        self.doc["nodes"][0]["rotation"] = [0.,1.,0.,0.]
        self.config["orientation"] = [0.,1.,0.,0.]
        np.testing.assert_allclose(self.result().positions["platelight"],[0.,-2.02,.15])
        self.config["orientation"] = [0.,0.,0.,1.]
        self.assertFalse(self.result().positions)

    def test_more_emitters_than_sockets_and_duplicate_covers_stay_unresolved(self):
        self.bulb()
        self.chip([-.11,.11])
        self.assertFalse(self.result().positions)
        self.marker()
        self.prims.append(deepcopy(self.prims[2]))
        result = self.result()
        self.assertFalse(result.positions)
        self.assertTrue(result.warnings)

    def test_coloured_channel_or_separate_moving_cover_is_not_a_white_light(self):
        self.bulb()
        self.chip([0.])
        self.assertTrue(self.result().positions)
        self.prims[1]["extras"] = dict(gta5LightChannel=10)
        self.assertFalse(self.result().positions)
        self.prims[1]["extras"] = {}
        self.doc["materials"][1]["emissiveFactor"] = [1.,0.,0.]
        self.assertFalse(self.result().positions)
        self.doc["materials"][1]["emissiveFactor"] = [.7]*3
        self.rig.joints = {"trunk":"boot_mesh"}
        self.rig.selected = {(0,2):"trunk"}
        self.assertFalse(self.result().positions)
        self.rig.selected = {}
        self.prims[1]["attributes"]["_GTA5_COLOUR0"] = self.accessor([(255.,255.,255.,7.)]*4,"VEC4")
        self.assertFalse(self.result().positions)


if __name__=="__main__":
    unittest.main()
