"""Private mirror contact aliases require independently proven mechanics and controls."""
from copy import deepcopy
from types import SimpleNamespace
import struct
import sys
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
import mirror_contacts as contacts
from plate_attachments import EMPTY, lookup
from reference_fragment import FragmentView, VIRTUAL
from signal_lamps import surfaces


def fragment(bones,extra=()):
    raw=bytearray(8192)
    draw,sk,tab,desc=64,128,256,1024
    from joint_names import skeleton_names
    local,parents,strings,tree=2048,3072,4096,6144
    idx=skeleton_names([b["name"] for b in bones])
    raw[tree:tree+len(idx)]=idx
    for pos,target in ((24,draw),(draw+24,sk),(sk+32,tab),(sk+40,desc),
                       (sk+56,local),(sk+64,parents),(sk+72,tree)):
        struct.pack_into("<Q",raw,pos,VIRTUAL+target)
    rows=[(EMPTY,0)]*64
    def insert(k,i):
        at=k&63
        while rows[at][0]!=EMPTY:
            at=(at+1)&63
        rows[at]=(k,i)
    for i,b in enumerate(bones):
        name,tag=contacts._keys(b["name"])
        if not i:tag=0
        struct.pack_into("<I",raw,desc+80*i+28,name)
        parent=b["parent"] if i else 0xffff
        struct.pack_into("<5H",raw,desc+80*i+70,parent,i,tag,i,i+1)
        struct.pack_into("<H",raw,parents+2*i,parent)
        struct.pack_into("<I",raw,local+64*i+60,name)
        at=strings+64*i
        struct.pack_into("<Q",raw,desc+80*i+48,VIRTUAL+at)
        text=b["name"].encode("ascii")
        raw[at:at+len(text)]=text
        insert(name,i)
        insert(tag,i)
    for k,i in extra:
        insert(k,i)
    struct.pack_into("<II",raw,sk+24,len(rows),2*len(bones)+len(extra))
    struct.pack_into("<H",raw,sk+108,len(bones))
    for j,row in enumerate(rows):
        struct.pack_into("<II",raw,tab+j*8,*row)
    return FragmentView(raw,bytearray())


def read(f):
    sk=f.ptr(f.draw+24)
    start=f.ptr(sk+32)
    slots,n=struct.unpack_from("<II",f.v,sk+24)
    return n,list(struct.iter_unpack("<II",f.v[start:start+slots*8]))


class MirrorContacts(unittest.TestCase):
    def setUp(self):
        self.bones=[]
        self.bone("chassis",None)
        self.bone("door_dside_f",0)
        self.bone("mirror_l",1)
        self.bone("mirror_glass_l",2)
        self.grid=SimpleNamespace(blocks=np.zeros((3,11),dtype=int),bones=np.zeros((4,24),dtype=int),
                                  points=np.array([[-1.,0.,0.],[-.8,.2,.2]]))
        self.grid.blocks[2,[2,6]]=[2,2]
        self.grid.bones[3,:5]=[3,2,2,65535,0]
        self.damage=SimpleNamespace(grid=self.grid,regions={0:0,1:1,2:2,3:2})
        self.rig=Rig(joints={"door_left":"door_dside_f"},selected={(0,4):"door_left"})
        self.groups={"mirror_l":dict(parent="door_dside_f",children=[43])}
        self.windows={}
        self.doc=dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
                      nodes=[dict(mesh=0)],meshes=[dict(primitives=[dict(material=0,extras=dict(gta5LightChannel=5))],
                                                           _source_primitives=[4])])
        self.key="0:0:0"
        self.cfg={}
        self.lamp=dict(role="side",confidence="high",side="left",yaw=0,label="repeater",
                       material=0,position=[-.98,.1,-.05])
        self.lamps={self.key:self.lamp}
        self.regions={self.key:[0,1,2]}
        self.extra=[(),(),()]
        self.enabled=True
        self.offset=(0.,.019,0.)

    def bone(self,name,parent):
        self.bones.append(dict(index=len(self.bones),name=name,parent=parent,pivot=[-.9,.1,.1],
                               bind_matrix=np.eye(4).ravel().tolist()))

    def plan(self,lenses=()):
        records=[(fragment(self.bones,rows),dict(drawable=dict(skeleton=self.bones)))for rows in self.extra]
        circuits=SimpleNamespace(can_supply=lambda donor,name,archive:self.enabled,
                                 contact_offset=lambda donor,name,archive:self.offset)
        with patch.object(contacts,"_references",return_value=records),\
                patch("complex_drawable.scene_instances",return_value=np.eye(4)),\
                patch("panels.read_groups",return_value=self.groups),\
                patch("vehicle_glass.read_windows",return_value=self.windows),\
                patch.dict(sys.modules,{"light_circuits":circuits}):
            return contacts.plan(self.doc,self.cfg,self.lamps,self.regions,self.rig,self.damage,"generic",lens_contacts=lenses)

    def surfaces(self,planned):
        rows=[dict(name="strip",role="light",notes=[])]
        app=dict(automotive=rows,materials=[{}])
        return surfaces(self.doc,self.cfg,app,self.lamps,self.regions,{}, {}, {}, {},self.bones,
                        self.rig,self.damage,contacts=planned)

    def test_inherited_spring_clipping_moves_optics_not_the_physical_leaf(self):
        self.rig.positions["chassis"]=np.array([-.91,.19,.1])
        with patch("pane_support._error",side_effect=[np.array([.032,0.]),np.zeros(2)]):
            plan=self.plan()
        offset=plan[self.key]["emitterOffset"]
        np.testing.assert_allclose(offset,[-.08,-.05,0.],atol=1.e-6)
        _,choices=self.surfaces(plan)
        for tier in self.extra:
            positions,owners={},{}
            f=fragment(self.bones,tier)
            contacts.apply(f,self.bones,choices,positions,owners)
            for name in ("mirror_l","mirror_glass_l"):
                np.testing.assert_allclose(positions[name],[-.9,.1,.1])
                self.assertEqual(owners[name],self.key)
            self.check_readback(f)
        with patch("pane_support._error",return_value=np.zeros(2)):
            self.assertNotIn("emitterOffset",self.plan()[self.key])
        self.grid.blocks[2,8]=65535
        self.assertNotIn("emitterOffset",self.plan()[self.key])

    def test_only_empty_slots_added_and_original_leaf_identity_still_resolves(self):
        planned=self.plan()
        self.assertEqual(planned[self.key]["contact"],"indicator_lm")
        geometry,decisions=self.surfaces(planned)
        self.assertEqual(geometry,{(0,0):dict.fromkeys(range(3),"mirror_glass_l")})
        self.assertEqual(decisions[self.key]["mode"],"switch")
        f=fragment(self.bones)
        before,old=read(f)
        original=f.v[:]
        positions={"brakelight_r":[0.,1.,0.]}
        owners={"brakelight_r":"other"}
        contacts.apply(f,self.bones,decisions,positions,owners)
        current,new=read(f)
        self.assertEqual(current,before+2)
        self.assertEqual(sum(a!=b for a,b in zip(old,new)),2)
        for i,(k,j) in enumerate(old):
            if k!=EMPTY:
                self.assertEqual(new[i],old[i])
                self.assertEqual(lookup(new,k),j)
        for k in contacts._keys("indicator_lm"):
            self.assertEqual(lookup(new,k),3)
        self.assertEqual(owners,{"brakelight_r":"other","mirror_glass_l":self.key})
        self.assertEqual(positions["brakelight_r"],[0.,1.,0.])
        np.testing.assert_allclose(positions["mirror_glass_l"]+self.offset,[-.98,.05,.1])
        self.assertEqual(len(f.v),len(original))
        self.assertEqual(original[1024:1024+80*3],f.v[1024:1024+80*3])
        self.assertEqual(original[2048:2048+64*3+60],f.v[2048:2048+64*3+60])
        self.assertEqual(original[3072:4096+64*3],f.v[3072:4096+64*3])
        self.assertEqual(f.v[4288:4303],b"indicator_lm\0\0\0")
        self.check_readback(f)

    def check_readback(self,f,revision=2):
        from light_circuits import check_contacts
        sk=f.ptr(f.draw+24)
        layout=[]
        for i in range(len(self.bones)):
            desc=f.ptr(sk+40)+80*i
            start=f.ptr(desc+48)
            name=f.v[start:f.v.index(0,start)].decode("ascii")
            parent,_,tag=struct.unpack_from("<3H",f.v,desc+70)
            layout.append((name,parent,tag))
        spec=dict(revision=revision,active=["indicator_lm"],present=[],protected=[],
                  added={"indicator_lm":"mirror_glass_l"})
        if revision==3:
            spec["lensContacts"]=["indicator_lm"]
        actual=check_contacts(spec,layout,f.v,sk,lambda field,length:f.ptr(field))
        self.assertEqual([x[0] for x in actual],[b["name"] for b in self.bones])
        self.assertEqual(layout[3][0],"indicator_lm" if revision in (2,3) else "mirror_glass_l")

    def test_isolated_lens_lookup_keeps_all_existing_keys_and_requires_exact_revision(self):
        normal=fragment(self.bones)
        _,a=self.surfaces(self.plan())
        contacts.apply(normal,self.bones,a,{}, {})
        self.assertNotIn("lensLookup",a[self.key])
        trial=fragment(self.bones)
        _,b=self.surfaces(self.plan(("indicator_lm",)))
        self.assertTrue(b[self.key]["lensLookup"])
        contacts.apply(trial,self.bones,b,{}, {})
        n,rows=read(normal)
        new,table=read(trial)
        self.assertEqual(new,n+2)
        changes={i for i,record in enumerate(rows) if record!=table[i]}
        self.assertEqual(len(changes),2)
        self.assertTrue(all(rows[i]==(EMPTY,0) for i in changes))
        for name in ("mirror_glass_l","indicator_lm","indicator_lm_glass"):
            for key in contacts._keys(name):
                self.assertEqual(lookup(table,key),3)
        self.check_readback(trial,3)
        self.check_readback(normal,2)
        with self.assertRaises(ValueError):
            self.check_readback(normal,3)
        with self.assertRaises(ValueError):
            self.check_readback(trial,2)
        # Compare the complete virtual fragment after normalising only
        # the count and the two newly occupied slots in this test copy.
        sk=normal.ptr(normal.draw+24)
        first=normal.ptr(sk+32)
        trial.v[sk+28:sk+32]=normal.v[sk+28:sk+32]
        for i in changes:
            off=first+8*i
            trial.v[off:off+8]=normal.v[off:off+8]
        self.assertEqual(trial.v,normal.v)

    def test_lens_lookup_rejects_foreign_or_repeated_contact_and_collision_on_any_tier(self):
        self.assertFalse(self.plan(("indicator_rm",)))
        self.assertFalse(self.plan(("indicator_lm","indicator_lm")))
        self.extra[2]=[(contacts._keys("indicator_lm_glass")[0],1)]
        self.assertFalse(self.plan(("indicator_lm",)))
        self.assertTrue(self.plan())

    def test_primary_name_index_pose_key_and_tag_must_agree(self):
        _,decisions=self.surfaces(self.plan())
        f=fragment(self.bones)
        contacts.apply(f,self.bones,decisions,{}, {})
        for offset in (6144+10,1024+3*80+28,1024+3*80+74,2048+3*64+60,3072+6,4288):
            with self.subTest(offset=offset):
                f.v[offset]^=1
                with self.assertRaises(ValueError):
                    self.check_readback(f)
                f.v[offset]^=1
        self.check_readback(f)
        with self.assertRaises(ValueError):
            self.check_readback(f,1)

    def test_legacy_contacts_keep_their_mechanical_layout(self):
        f=fragment(self.bones,[(k,3) for k in contacts._keys("indicator_lm")])
        self.check_readback(f,1)
        with self.assertRaises(ValueError):
            self.check_readback(f)

    def test_invalid_name_or_unrecognized_references_do_not_change_any_field(self):
        _,decisions=self.surfaces(self.plan())
        for offset in (6148,2048+3*64+60,4288,1024+3*80+78,3072+6,None):
            f=fragment(self.bones)
            if offset is None:
                struct.pack_into("<Q",f.v,8100,VIRTUAL+4288)
            else:
                f.v[offset]^=1
            old=bytes(f.v)
            with self.assertRaisesRegex(ValueError,"Inconsistent"):
                contacts.apply(f,self.bones,decisions,{}, {})
            self.assertEqual(f.v,old)

    def test_existing_fixed_repeater_remains_unchanged(self):
        self.bone("indicator_lm",0)
        self.grid.bones=np.vstack((self.grid.bones,np.zeros((1,24),int)))
        self.damage.regions[4]=0
        planned=self.plan()
        self.assertEqual(planned[self.key]["contact"],"indicator_lm1")
        _,decisions=self.surfaces(planned)
        f=fragment(self.bones)
        contacts.apply(f,self.bones,decisions,{}, {})
        _,table=read(f)
        for i,name in ((4,"indicator_lm"),(3,"indicator_lm1")):
            for k in contacts._keys(name):
                self.assertEqual(lookup(table,k),i)
        self.bones[4]["parent"]=2
        self.assertFalse(self.plan())
        self.assertEqual(self.surfaces({})[1][self.key]["joint"],"indicator_lm")

    def test_hidden_collision_guide_has_no_visible_contact(self):
        self.rig.hidden.add(0)
        self.assertFalse(self.plan())
        self.rig.hidden={4}  # original primitive index is not a hidden node
        self.assertEqual(self.plan()[self.key]["contact"],"indicator_lm")

    def test_existing_holder_or_independent_physics_prevents_alias(self):
        self.rig.fixed_glass[(1,0)]={0:"mirror_glass_l"}
        self.assertFalse(self.plan())
        self.rig.fixed_glass.clear()
        self.groups["mirror_glass_l"]=dict(parent="mirror_l",children=[44])
        self.assertFalse(self.plan())
        del self.groups["mirror_glass_l"]
        self.windows[43]=b"native"
        self.assertFalse(self.plan())
        self.windows.clear()
        self.rig.positions["mirror_glass_l"]=[0.,0.,0.]
        self.assertFalse(self.plan())
        self.rig.positions.clear()
        self.bone("moving_child",3)
        self.grid.bones=np.vstack((self.grid.bones,np.zeros((1,24),int)))
        self.assertFalse(self.plan())

    def test_wrong_side_damage_or_distant_match_keeps_original_surface_policy(self):
        self.lamp["position"][0]=.9
        self.assertFalse(self.plan())
        self.lamp["position"][0]=-2.
        self.assertFalse(self.plan())
        self.lamp["position"][0]=-.9
        self.grid.blocks[2,6]=1
        self.assertFalse(self.plan())
        self.grid.blocks[2,6]=2
        self.damage.regions[3]=0
        self.assertFalse(self.plan())
        self.damage.regions[3]=2
        self.rig.selected[(0,4)]="door_right"
        self.assertFalse(self.plan())

    def test_preexisting_key_even_in_last_tier_blocks_allocation(self):
        self.extra[-1]=[(contacts._keys("indicator_lm")[1],1)]
        self.assertFalse(self.plan())
        self.extra[-1]=[(contacts._keys("indicator_lm")[0],1)]
        self.assertFalse(self.plan())
        self.extra[-1]=[(0xffee0012,3)]
        self.assertFalse(self.plan())

    def test_no_guess_without_electrical_proof_or_verified_offset(self):
        self.enabled=False
        self.assertFalse(self.plan())
        self.enabled=True
        self.offset=None
        self.assertFalse(self.plan())
        self.offset=(0.,float("nan"),0.)
        self.assertFalse(self.plan())

    def test_no_override_of_manual_or_ambiguous_source(self):
        valid=self.plan()
        self.cfg={"light_positions":{self.key:[1.,1.,1.]}}
        self.assertFalse(self.plan())
        self.cfg={"material_overrides":{"strip":{}}}
        self.assertFalse(self.surfaces(valid)[1])
        self.cfg={}
        self.lamp["manual"]=True
        self.assertFalse(self.plan())
        del self.lamp["manual"]
        self.lamps["0:0:3"]=deepcopy(self.lamp)
        self.assertFalse(self.plan())
        del self.lamps["0:0:3"]
        self.doc["meshes"][0]["primitives"][0]["extras"]["gta5LightChannel"]=6
        self.assertFalse(self.plan())

    def test_reject_occupied_pose_and_late_conflict_without_mutation(self):
        _,decisions=self.surfaces(self.plan())
        f=fragment(self.bones)
        old=bytes(f.v)
        with self.assertRaisesRegex(ValueError,"Conflicting"):
            contacts.apply(f,self.bones,decisions,{"mirror_glass_l":[1.,0.,0.]},{})
        self.assertEqual(bytes(f.v),old)
        f=fragment(self.bones,[(contacts._keys("indicator_lm")[0],1)])
        old=bytes(f.v)
        with self.assertRaisesRegex(ValueError,"Inconsistent"):
            contacts.apply(f,self.bones,decisions,{}, {})
        self.assertEqual(bytes(f.v),old)

    def unoccupied_insert(self):
        # The native leaf has no drawable vertices. Its parent owns a measured
        # block and the leaf explicitly references that same deformation cell.
        self.doc["asset"]["generator"]="independent glTF"
        self.doc.pop("extras")
        self.doc["meshes"][0]["primitives"][0]["extras"].clear()
        self.lamp["mirrorIndicator"]=True
        self.damage.regions.pop(3)

    def test_inferred_glb_contact_inherits_only_the_proven_parent_region(self):
        self.unoccupied_insert()
        self.lamp.pop("mirrorIndicator")
        self.assertFalse(self.plan())
        self.assertNotIn(3,self.damage.regions)
        self.lamp["mirrorIndicator"]=True
        before=deepcopy(self.bones),self.grid.bones.copy(),self.grid.blocks.copy()
        planned=self.plan()
        self.assertEqual(self.damage.regions,{0:0,1:1,2:2,3:2})
        self.assertEqual(self.plan(),planned)
        self.assertEqual(before[0],self.bones)
        np.testing.assert_array_equal(before[1],self.grid.bones)
        np.testing.assert_array_equal(before[2],self.grid.blocks)
        geometry,decisions=self.surfaces(planned)
        self.assertEqual(geometry,{(0,0):dict.fromkeys(range(3),"mirror_glass_l")})
        self.assertIsNone(decisions[self.key]["channel"])
        self.assertEqual(decisions[self.key]["mode"],"switch")
        self.assertEqual(decisions[self.key]["contact"],"indicator_lm")
        for tier,rows in enumerate(self.extra):
            with self.subTest(tier=tier):
                f=fragment(self.bones,rows)
                contacts.apply(f,self.bones,decisions,{}, {})
                self.check_readback(f)

    def test_right_insert_cannot_claim_the_left_controller(self):
        self.unoccupied_insert()
        for i,name in enumerate(("door_pside_f","mirror_r","mirror_glass_r"),1):
            self.bones[i].update(name=name,pivot=[.9,.1,.1])
        self.groups={"mirror_r":dict(parent="door_pside_f",children=[43])}
        self.rig=Rig(joints={"door_right":"door_pside_f"},selected={(0,4):"door_right"})
        self.lamp["position"][0]=.98
        self.assertFalse(self.plan())
        self.lamp["side"]="right"
        planned=self.plan()
        geometry,decisions=self.surfaces(planned)
        self.assertEqual(geometry,{(0,0):dict.fromkeys(range(3),"mirror_glass_r")})
        self.assertEqual(decisions[self.key]["contact"],"indicator_rm")
        f=fragment(self.bones)
        contacts.apply(f,self.bones,decisions,{}, {})
        _,table=read(f)
        for key in contacts._keys("indicator_rm"):
            self.assertEqual(lookup(table,key),3)
        for key in contacts._keys("indicator_lm"):
            self.assertIsNone(lookup(table,key))

    def test_inferred_evidence_cannot_overwrite_another_source_channel_or_edit(self):
        self.unoccupied_insert()
        for channel in (3,6,9,13,91):
            with self.subTest(channel=channel):
                self.lamp["sourceChannel"]=channel
                self.assertFalse(self.plan())
        self.lamp.pop("sourceChannel")
        for field in ("light_positions","headlamp_aim","inactive_lamp_edits"):
            for key in (self.key,"joint:mirror_glass_l","joint:indicator_lm"):
                with self.subTest(field=field,key=key):
                    self.cfg={field:{key:[0.,0.,0.]}}
                    self.assertFalse(self.plan())
        self.assertNotIn(3,self.damage.regions)

    def test_suffix_glass_name_requires_same_side_and_parent(self):
        self.bones[3]["name"]="mirror_l_glass"
        chosen=contacts._leaf("l","door_dside_f",self.rig,self.damage,self.bones)
        self.assertEqual(chosen, ("mirror_l_glass","indicator_lm"))
        self.bones[3]["name"]="mirror_r_glass"
        self.assertIsNone(contacts._leaf("l","door_dside_f",self.rig,self.damage,self.bones))

    def test_inferred_empty_leaf_needs_exact_attachment_without_its_own_block(self):
        self.unoccupied_insert()
        for col,new in ((0,512),(1,1),(2,0),(3,2),(4,65535)):
            with self.subTest(column=col):
                old=self.grid.bones[3,col]
                self.grid.bones[3,col]=new
                self.assertFalse(self.plan())
                self.assertNotIn(3,self.damage.regions)
                self.grid.bones[3,col]=old
        self.grid.blocks[0,6]=3
        self.assertFalse(self.plan())
        self.grid.blocks[0,6]=0
        self.grid.blocks[2,6]=1
        self.assertFalse(self.plan())
        self.grid.blocks[2,6]=2
        del self.damage.regions[2]
        self.assertFalse(self.plan())
        self.assertNotIn(3,self.damage.regions)

    def test_inferred_insert_is_not_registered_until_all_tiers_are_clear(self):
        self.unoccupied_insert()
        expected=dict(self.damage.regions)
        # One occupied electrical field in any tier vetoes the entire insertion.
        for tier in range(len(self.extra)):
            for key in contacts._keys("indicator_lm"):
                with self.subTest(tier=tier,key=key):
                    self.extra[tier]=[(key,1)]
                    self.assertFalse(self.plan())
                    self.assertEqual(self.damage.regions,expected)
                    self.extra[tier]=()
        self.enabled=False
        self.assertFalse(self.plan())
        self.assertEqual(self.damage.regions,expected)
        self.enabled=True
        self.assertIn(self.key,self.plan())
