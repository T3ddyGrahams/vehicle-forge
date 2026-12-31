"""Independent fixed quarter glass must use an existing matching contact."""
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
import glass_contact as gc
import quarter_glass as q


def record(child):
    raw = bytearray(np.eye(4,dtype="<f4").tobytes()+bytes(48))
    struct.pack_into("<4sH",raw,64,b"CWGV",child)
    struct.pack_into("<3H",raw,72,8,7,9)
    struct.pack_into("<HH",raw,96,0,2)
    return bytes(raw)


def sockets():
    return tuple(q.Socket(i,"window_insert_"+side,"door_"+side+"side_r","window_"+corner,
                          sign,False,True,record(i),object())
                 for i,side,corner,sign in ((7,"d","lr",-1),(9,"p","rr",1)))


def links(slots):
    return {s.child-1:s.anchor for s in slots}


def sheet(s, i):
    pts = np.array([[.8,-1.,.52],[.79,-.85,.56],[.74,-.90,.82],[.73,-.95,.80]])
    part = SimpleNamespace(key=(i,0),ids=np.arange(4),side=s.sign)
    return q.Sheet(part,s.carrier,s.anchor,pts*[s.sign,1.,1.],s.ahead)


class QuarterAssignments(unittest.TestCase):
    def setUp(self):
        self.slots = sockets()
        self.pair = [sheet(s,i) for i,s in enumerate(self.slots)]
        self.rig = Rig(fixed_glass={p.island.key:dict.fromkeys(range(4),p.carrier) for p in self.pair},
                       targets={"chassis":np.ones((2,3))}, contact_panes={"window_lf":np.zeros((4,3))})

    def test_only_one_complete_compatible_pair(self):
        satisfy = lambda candidates, pairs:q._propose(candidates,self.rig,pairs)
        matches, = satisfy(self.slots,[self.pair])
        self.assertEqual(len(matches),2)
        self.assertFalse(satisfy(self.slots[:1],[self.pair]))
        self.assertFalse(satisfy(self.slots+self.slots,[self.pair]))
        self.assertFalse(satisfy(self.slots,[self.pair,self.pair]))
        self.assertFalse(satisfy(self.slots,[self.pair[:1]]))
        for field in ({"carrier":"chassis"},{"sign":-1},{"anchor":"window_rf"},{"ahead":True}):
            self.assertFalse(satisfy((self.slots[0],self.slots[1]._replace(**field)),[self.pair]))
        self.rig.static_panes.add(self.slots[0].name)
        self.assertFalse(satisfy(self.slots,[self.pair]))

    def test_does_not_replace_manual_bindings_or_modify_existing_rig(self):
        self.assertTrue(q._eligible({},self.rig))
        self.assertFalse(q._eligible({"retain_donor_windows":True},self.rig))
        for directive in ({"mode":"manual"},{"parts":{"door_left":"side"}},
                          {"colliders":{"door_left":"trim"}},{"pivots":{"door_left":[1.,2.,3.]}}):
            self.assertFalse(q._eligible({"articulation":directive},self.rig))
        matches, = q._propose(self.slots,self.rig,[self.pair])
        slot = self.slots[0]
        self.rig.panes[(0,0)] = slot.anchor
        self.rig.details[slot.anchor] = dict(fixedGlassJoints=[slot.carrier])
        new = q.augment(self.rig,matches)
        self.assertEqual(self.rig.details[slot.anchor]["fixedGlassJoints"],[slot.carrier])
        self.assertEqual(new.details[slot.anchor]["fixedGlassJoints"],[slot.name])
        self.assertEqual(new.positions,self.rig.positions)
        self.assertEqual(new.fixed_glass[(0,0)][0],self.slots[0].name)
        self.assertEqual(self.rig.fixed_glass[(0,0)][0],self.slots[0].carrier)
        self.assertNotIn(self.slots[0].name,self.rig.contact_panes)
        self.rig.fixed_glass[(0,0)][0] = "chassis"
        with self.assertRaises(ValueError):
            q.augment(self.rig,matches)

    def test_fixed_surface_must_border_the_right_adjacent_opening(self):
        fixed = self.pair[1].points
        moving = fixed + [0.,.26,0.]
        moving[[1,2],1] += .35
        self.assertIs(q._direction(fixed,moving,1),False)
        self.assertIsNone(q._direction(-fixed,moving,1))
        self.assertIsNone(q._direction(fixed+[0.,0.,.4],moving,1))
        self.assertIsNone(q._direction(fixed+[0.,-.5,0.],moving,1))

    def test_failed_contact_check_keeps_both_original_sections(self):
        damage = SimpleNamespace()
        with patch.object(q,"_sheets",return_value=[self.pair]), \
             patch.object(q,"discover",return_value=self.slots), \
             patch.object(q,"_surfaces",return_value={}), \
             patch.object(q,"_qualify",side_effect=ValueError("Poor contact")):
            result = q.plan({},None,{},None,None,self.rig,damage,lambda:[])
        self.assertIs(result,self.rig)
        self.assertFalse(hasattr(damage,"inserts"))
        self.assertIn("Poor contact",result.warnings[-1])


class QuarterEvidence(unittest.TestCase):
    def setUp(self):
        self.slots = sockets()
        self.raw = {i:record(i) for i in links(self.slots)}
        self.names = {s.name:10+i for i,s in enumerate(self.slots)}

    def test_verified_missing_base_only(self):
        source_links = links(self.slots)
        raw,active,panes = q.templates(self.raw,source_links,{},self.names,self.slots,base=True)
        for s in self.slots:
            self.assertNotIn(s.child,self.raw)
            self.assertNotIn(s.child,source_links)
            self.assertEqual(raw[s.child],s.medium_record)
            self.assertEqual(active[s.child],s.name)
            self.assertIs(panes[self.names[s.name]],s.medium_sample)
        with self.assertRaises(ValueError):
            q.templates(self.raw,source_links,{},self.names,self.slots,base=False)
        with self.assertRaises(ValueError):
            q.templates({},source_links,{},self.names,self.slots,base=True)
        with self.assertRaises(ValueError):
            q.templates(raw,source_links,{},self.names,self.slots,base=True)
        with self.assertRaises(ValueError):
            q.templates(self.raw,{}, {},self.names,self.slots,base=True)

    def test_wrong_owner_and_empty_sentinel_are_never_templates(self):
        sources = links(self.slots)
        bad = bytearray(record(self.slots[0].child))
        struct.pack_into("<3H",bad,72,1,1,0)
        for value in (record(125),bad):
            slots = (self.slots[0]._replace(medium_record=value),self.slots[1])
            with self.assertRaises(ValueError):
                q.templates(self.raw,sources,{},self.names,slots,base=True)
        with self.assertRaises(ValueError):
            q.templates(self.raw,{**sources,7:"unrelated"}, {},self.names,self.slots,base=True)

    def test_readback_requires_matching_physics_and_disallows_unrelated_names(self):
        bones, groups = [], {}
        for s in self.slots:
            i = len(bones)
            for name,parent in [(s.carrier,None),(s.anchor+"_mover",i),(s.anchor,i+1),(s.name,i)]:
                bones.append(dict(index=len(bones),name=name,parent=parent))
            groups[s.anchor] = dict(parent=s.carrier,children=[s.child-1])
            groups[s.name] = dict(parent=s.carrier,children=[s.child])
        records = {**self.raw,**{s.child:s.medium_record for s in self.slots}}
        with patch.object(q,"read_groups",return_value=groups):
            found = q.checked_links(None,bones,records,links(self.slots),self.slots)
            self.assertEqual(found[7],self.slots[0].name)
            with self.assertRaises(ValueError):
                q.checked_links(None,bones,{**records,81:record(81)},links(self.slots),self.slots)
            with self.assertRaises(ValueError):
                q.checked_links(None,bones,records,links(self.slots),self.slots[:1])
            with self.assertRaises(ValueError):
                q.checked_links(None,bones,records,{},self.slots)
            bones[-1]["parent"] = 2
            with self.assertRaises(ValueError):
                q.checked_links(None,bones,records,links(self.slots),self.slots)

    def test_level_identity_must_not_change(self):
        cache = {}
        ordinary = links(self.slots)
        self.assertEqual(q.readback(None,[],self.raw,ordinary,None,cache),ordinary)
        with self.assertRaisesRegex(ValueError,"across vehicle LODs"):
            q.readback(None,[],{**self.raw,7:record(7)},ordinary,None,cache)

    def test_unknown_reference_into_old_table_prevents_relocation(self):
        data = bytearray(384)
        struct.pack_into("<Q",data,q.vg.GLASS_FIELD,q.VIRTUAL+256)
        struct.pack_into("<I",data,256+8,80)
        f = SimpleNamespace(v=data,ptr=lambda field:256)
        self.assertEqual(q.table_references(f),(q.vg.GLASS_FIELD,))
        struct.pack_into("<Q",data,24,q.VIRTUAL+280)
        self.assertEqual(q.table_references(f),(24,q.vg.GLASS_FIELD))


class QuarterContacts(unittest.TestCase):
    def test_tapered_insert_can_use_positive_in_plane_rotation(self):
        p = np.array([[0,0,0],[.2,0,0],[0,.17,0]],float)
        faces = np.array([[0,1,2]])
        raw = q.gf.rebuild(record(7),p,faces)
        frame = np.eye(4)[:,:3]
        reverse = -p+[.2,.17,0]
        hull = np.vstack((reverse+[0,0,.005],reverse-[0,0,.005]))
        box = gc.limits(hull)
        envelope = np.array([[-1,-1,-1],[1,1,1.]])
        neighbour = p+[.31,0,0]
        local, pose, _, _ = gc.seat_insert(raw,hull,frame,box,p,envelope,box,faces,None,neighbour)
        self.assertAlmostEqual(np.linalg.det(pose),1.,places=5)
        self.assertTrue((local[1]>local[0]).all())
        rays = q._rays([(p,np.tile([0,0,1.],(3,1)),faces)],raw,np.array([0.,0.,1.]))
        moved = ((hull-box[0])*np.ptp(local,axis=0)/np.ptp(box,axis=0)+local[0])@pose
        self.assertLess(q._hits(rays,hull[faces]),.05)
        self.assertGreater(q._hits(rays,moved[faces]),.98)
        self.assertEqual(q._hits(rays,moved[faces]+[0.,0.,.04]),0.)
        self.assertIsNone(gc.seat_insert(raw,hull,frame,box,p,envelope,box,None,None,neighbour))
        self.assertIsNone(gc.seat_insert(raw,hull,frame,box,p,envelope,box,faces,None,None))


if __name__ == "__main__":
    unittest.main()
