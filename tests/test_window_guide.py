"""An empty passive trim frame can guide a lift without moving its closed pane."""
import struct
import unittest
from types import SimpleNamespace

import numpy as np

from physics_pose import frames
from window_guide import (Guide, _chain, _direct_candidate, _direct_chain, _guide_direct,
                          _span_at, apply, tilt)


def rectangle(x0,x1,z0,z1):
    quad = np.array([[x0,-.4,z0],[x0,.4,z0],[x1,.4,z1],[x1,-.4,z1]])
    return quad[[[0,1,2],[0,2,3]]]


def cabin(side=1, extent=.96):
    scale = np.array([side,1.,1.])
    sheet = rectangle(.81,.66,.6,.95)*scale
    door = np.vstack([rectangle(x,x,.10,.62) for x in (.60,extent)])*scale
    travel = np.array([side*.20,0.,-.35])
    source = np.vstack([[.68*side,0.,.95],[.88*side,0.,.60]])
    return sheet,door,travel/np.linalg.norm(travel),source


class LiftTests(unittest.TestCase):
    def test_outward_slider_is_guided_by_both_surfaces(self):
        for side in (-1,1):
            sheet,door,axis,source = cabin(side)
            result = tilt(sheet,door,axis,source)
            self.assertIsNotNone(result)
            turn,report = result
            np.testing.assert_allclose(turn@turn.T,np.eye(3),atol=1.e-6)
            self.assertAlmostEqual(np.linalg.det(turn),1.)
            self.assertGreater(report["beforeOutside"],.06)
            self.assertEqual(report["afterOutside"],0)
            a,b = map(np.array,(report["strokeEstimate"],report["guidedStroke"]))
            np.testing.assert_allclose(a@turn,b)
            self.assertLess(abs(b[0]),abs(a[0]))
            self.assertLess(b[2],a[2])
            self.assertAlmostEqual(np.linalg.norm(a),np.linalg.norm(b))

    def test_clearance_single_skins_and_ambiguous_strokes_are_left_alone(self):
        self.assertIsNone(tilt(*cabin(extent=1.04)))
        sheet,door,axis,source = cabin()
        self.assertIsNone(tilt(sheet,door[2:],axis,source))
        self.assertIsNone(tilt(sheet,door,-axis,source))
        self.assertIsNone(tilt(sheet,door,axis,source*.1))
        self.assertIsNone(tilt(np.vstack([sheet,sheet+[.08,0.,0.]]),door,axis,source))

    def test_unordered_cavity_with_gaps_and_degenerate_faces(self):
        door = cabin()[1]
        rows = np.vstack([door[::-1],np.zeros((1,3,3))])
        lo,hi = _span_at(rows,np.array([[.15,.42],[.6,.35],[-.3,.24]]))
        np.testing.assert_allclose(lo,[.6,np.inf,.6])
        np.testing.assert_allclose(hi,[.96,-np.inf,.96])

    @staticmethod
    def rig():
        names = ("chassis","door_pside_f","doorcard_pside_f","doorlight_rf",
                 "window_rf_mover","window_rf")
        bones = [dict(name=name,index=i,parent=p,bind_matrix=np.eye(4)) for i,(name,p) in
                 enumerate(zip(names,(None,0,1,2,2,4)))]
        anchors = np.zeros((6,24),int)
        anchors[:,2:4] = [1,65535]
        blocks = np.zeros((2,12),int)
        blocks[1,6] = 1
        damage = SimpleNamespace(grid=SimpleNamespace(blocks=blocks,bones=anchors),regions={1:1})
        rig = SimpleNamespace(positions={},targets={},fixed_glass={},joints={"door_right":"door_pside_f"},
                              details={"window_rf":dict(liftRest=[0,0,0])})
        return bones,damage,rig

    def test_hinges_collidable_parts_and_bound_inserts_are_never_guides(self):
        bones,damage,rig = self.rig()
        def choose(groups=None):
            return _chain("window_rf","door_right",rig,bones,groups or {},damage)
        self.assertEqual(choose(),(2,4,5,(3,)))
        self.assertIsNone(choose({"doorcard_pside_f":{}}))
        bones.append(dict(name="doorlight_rf_glass",parent=3,index=6))
        self.assertEqual(choose(),(2,4,5,(3,)))
        bones[-1]["name"] = "lock"
        self.assertIsNone(choose())
        bones.pop()
        rig.fixed_glass[0] = {23:"doorcard_pside_f"}
        self.assertIsNone(choose())
        rig.fixed_glass.clear()
        bones[4]["parent"] = 1
        self.assertIsNone(choose())
        bones[4]["parent"] = 2
        bones[3]["name"] = "lock"
        self.assertIsNone(choose())

    def test_rebasing_compensates_the_pane_and_courtesy_lamp(self):
        bones,_,_ = self.rig()
        f = SimpleNamespace(v=bytearray(4096),draw=0)
        sk,desc,inv,local,grid = 256,512,1024,1536,2560
        pointers = {24:sk,160:2304,2336:grid,sk+40:desc,sk+48:inv,sk+56:local}
        f.ptr = pointers.__getitem__
        struct.pack_into("<Q",f.v,160,2304)
        struct.pack_into("<H",f.v,sk+108,len(bones))
        xyz = np.array([[0,0,0],[.8,.5,.3],[.78,.44,.28],[.75,.1,.18],[.69,.2,.65],[.72,.1,.74]])
        for i,b in enumerate(bones):
            step = xyz[i]-xyz[b["parent"] or 0]
            struct.pack_into("<7f",f.v,desc+i*80,0,0,0,1,*step)
            struct.pack_into("<3f",f.v,grid+i*48+16,*xyz[i])
            struct.pack_into("<4f",f.v,grid+i*48+32,0,0,0,1)
            for block,t in ((inv,-xyz[i]),(local,step)):
                m = np.eye(4,dtype="<f4")
                m[3,:3] = t
                f.v[block+i*64:block+(i+1)*64] = m.tobytes()
        def controller():
            return f.v[desc+320:desc+400],f.v[local+256:local+320]
        orig = controller()
        old = frames(f,bones)
        turn,_ = tilt(*cabin())
        apply(f,bones,[Guide(2,4,5,(3,),turn)])
        new = frames(f,bones)
        self.assertEqual(orig,controller())
        np.testing.assert_allclose(old[[0,1,3,5]],new[[0,1,3,5]],atol=1.e-6)
        np.testing.assert_allclose(new[4,:3,:3],turn,atol=1.e-6)
        anchor = np.frombuffer(f.v,"<f4",3,grid+4*48+16)
        np.testing.assert_allclose(new[4,3,:3],anchor,atol=1.e-6)


class DirectLiftTests(unittest.TestCase):
    @staticmethod
    def layout(side=1, *, outer=1.015, inner=.75, pivot=.10):
        mirror = np.array([side,1.,1.])
        pane = np.vstack([rectangle(x,x-.17,.0,.35) for x in (1.002,.998)])
        door = np.vstack([rectangle(outer,1.20,.02,-.45), rectangle(inner,inner,.02,-.45)])
        chord = np.array([.19,0.,-.35])
        return (pane*mirror, door*mirror, chord/np.linalg.norm(chord)*mirror,
                np.array([chord,[0.,0.,0.]])*mirror, np.array([.96,0.,pivot])*mirror)

    def test_limit_is_measured_from_the_contour_and_not_the_vehicle_or_side(self):
        for side in (-1,1):
            pane,door,axis,stock,pivot = self.layout(side)
            move,metrics = _direct_candidate(pane,door,axis,stock,pivot)
            self.assertTrue(all(m["beforeMetres"][0]<-.005 and min(m["afterMetres"])>=-.005
                                for m in metrics))
            self.assertAlmostEqual(move[0],0.)
            self.assertAlmostEqual(move[1],0.)
            self.assertGreater(move[2],0.)
            # Moving the rest sample along the same hinge must not change
            # the inferred final support height.
            earlier = pivot-[0.,0.,.01]
            adjusted,_ = _direct_candidate(pane,door,axis,stock,earlier)
            np.testing.assert_allclose(earlier+adjusted,pivot+move,atol=1.e-9)
            # A second pass must leave the supported pose alone.
            self.assertIsNone(_direct_candidate(pane,door,axis,stock,pivot+move))

    def test_no_direct_lift_when_geometry_is_ambiguous_or_motion_is_unsafe(self):
        pane,door,axis,stock,pivot = self.layout()
        self.assertIsNone(_direct_candidate(pane,door[:2],axis,stock,pivot))
        self.assertIsNone(_direct_candidate(pane,door,-axis,stock,pivot))
        self.assertIsNone(_direct_candidate(pane,door,axis,.1*stock,pivot))
        self.assertIsNone(_direct_candidate(pane,door,axis,stock[:0],pivot))
        self.assertIsNone(_direct_candidate(*self.layout(inner=1.)))
        self.assertIsNone(_direct_candidate(*self.layout(outer=1.15)))
        self.assertIsNone(_direct_candidate(*self.layout(pivot=.25)))
        doubled = np.vstack([pane,pane+[.08,0.,0.]])
        self.assertIsNone(_direct_candidate(doubled,door,axis,stock,pivot))

    @staticmethod
    def joint_data():
        names = ("chassis","door_droop_pside_r","door_pside_r","doorcard_pside_r",
                 "handle_pside_r","window_rr_mover","window_rr")
        parents = (None,0,1,2,2,2,5)
        bones = [dict(name=name,index=i,parent=p,bind_matrix=np.eye(4),translation=np.zeros(3))
                 for i,(name,p) in enumerate(zip(names,parents))]
        bones[3]["translation"] = np.array([.01,.01,0.])
        bones[5]["translation"] = np.array([-.02,-.4,.1])
        table = np.zeros((len(names),24),int)
        table[1,3] = 3
        table[2,1:4] = 1,1,4
        table[3:6,1:4] = 2,2,0xffff
        table[6,1:5] = 5,0xffff,0xffff,0xffff
        blocks = np.zeros((5,12),int)
        blocks[:,2] = 8
        blocks[:,3] = np.arange(5)*8
        blocks[:,8] = 0xffff
        blocks[1:,10] = (3,4,1,2)
        blocks[1:,6] = (1,2,1,2)
        blocks[2,7], blocks[4,7] = 1,3
        points = np.tile(np.indices((2,2,2)).reshape(3,-1).T.astype(float),(5,1))
        grid = SimpleNamespace(bones=table,blocks=blocks,points=points,decode=lambda x:x,project=lambda k,x:x)
        damage = SimpleNamespace(grid=grid,regions={2:2})
        groups = {names[2]:dict(parent=names[1],children=[1]),names[6]:dict(parent=names[2],children=[2])}
        rig = SimpleNamespace(
            details={"door_right_rear":dict(joint=names[2],anchor=names[1],basis="Source hinge",
                                             collision="Source collision bounds"),
                     "window_rr":dict(anchor=names[5],collision="Imported pane surface",liftRest=[.96,0.,.1])},
            positions={names[1]:np.array([.98,.4,0.]),names[6]:np.array([.9,.05,.22]),
                       names[4]:np.array([1.,-.35,.05])}, targets={names[2]:True}, static_panes=set())
        return rig,bones,groups,damage

    def test_manual_hinges_mirrors_and_unsupported_damage_regions_are_unchanged(self):
        rig,bones,groups,damage = self.joint_data()
        def choose():
            return _direct_chain("window_rr","door_right_rear",rig,bones,groups,damage)
        self.assertEqual(choose(),(1,2,5,6,(3,4)))
        groups["handle_pside_r"] = {}
        self.assertIsNone(choose())
        groups.pop("handle_pside_r")
        bones[3]["name"] = "mirror_r"
        self.assertIsNone(choose())
        bones[3]["name"] = "doorcard_pside_r"
        rig.details["door_right_rear"]["basis"] = "Manual pivot"
        self.assertIsNone(choose())
        rig.details["door_right_rear"]["basis"] = "Source hinge"
        damage.grid.points[-1,0] += .2
        self.assertIsNone(choose())
        damage.grid.points[-1,0] -= .2
        self.assertIsNotNone(choose())
        damage.grid.blocks[2,7] = 0
        self.assertIsNone(choose())

    def test_direct_lift_preserves_closed_glass_grip_and_original_hinge_line(self):
        rig,bones,groups,damage = self.joint_data()
        direct = _direct_chain("window_rr","door_right_rear",rig,bones,groups,damage)
        pane,door,axis,native,pivot = self.layout()
        before = {name:xyz.copy() for name,xyz in rig.positions.items()}
        stock = SimpleNamespace(positions=native, axes=np.column_stack([np.zeros(3),axis]))
        def prepare():
            _guide_direct("window_rr",direct,rig,bones,damage.grid,pane,door,stock)
        damage.grid.project = lambda k,x:x + ([.002,0,0] if k==2 else np.zeros(3))
        prepare()
        self.assertEqual(before.keys(),rig.positions.keys())
        damage.grid.project = lambda k,x:x
        prepare()
        for name,point in before.items():
            np.testing.assert_array_equal(rig.positions[name],point)
        self.assertNotIn("window_rr_mover",rig.positions)
        support = rig.positions["door_pside_r"]
        mount = rig.positions["door_droop_pside_r"]
        np.testing.assert_allclose(support[:2],mount[:2])
        np.testing.assert_allclose(rig.positions["doorcard_pside_r"],mount+bones[3]["translation"])
        guide = rig.details["window_rr"]["liftGuide"]
        np.testing.assert_allclose(support+bones[5]["translation"],guide["restAnchor"])
        self.assertGreater(support[2],mount[2])


class PairedLiftTests(unittest.TestCase):
    @staticmethod
    def profile(side, z, *, shift=0., **kw):
        from window_guide import _paired_profile
        pane, door, axis, native, pivot = DirectLiftTests.layout(side,pivot=z,**kw)
        stock = SimpleNamespace(axes=np.column_stack([np.zeros(3),axis]),positions=native)
        return _paired_profile(pane+[shift,0.,0.],door,stock,pivot,side)

    def test_equalizes_only_an_outward_error_at_matching_apertures(self):
        from window_guide import _paired_candidate
        for sign in (-1,1):
            low = self.profile(sign,.1)
            upper = .1+low[5]
            high = self.profile(-sign,upper)
            move,metrics = _paired_candidate(low,high)
            np.testing.assert_allclose(move,[0.,0.,upper-.1])
            self.assertTrue(all(m["afterMetres"][0] >= m["beforeMetres"][0] for m in metrics))
            self.assertTrue(all(m["afterMetres"][1] >= .005 for m in metrics))
            self.assertIsNone(_paired_candidate(high,low))
            self.assertIsNone(_paired_candidate(low,low))
            self.assertIsNone(_paired_candidate(low,None))

    def test_rejects_mismatched_cavity_unsafe_inside_and_unrelated_guide(self):
        from window_guide import _paired_candidate
        base = self.profile(1,.1)
        z = .1+base[5]
        for other in (self.profile(-1,z,shift=.02), self.profile(-1,z,outer=1.2),
                      self.profile(-1,z,inner=1.), self.profile(-1,z+.02)):
            self.assertIsNone(_paired_candidate(base,other))
        self.assertIsNone(_paired_candidate(self.profile(1,.1,outer=1.2),self.profile(-1,z,outer=1.2)))
        self.assertIsNone(_paired_candidate(self.profile(1,.1,inner=1.),self.profile(-1,z,inner=1.)))

    def test_mirror_requires_unique_native_child_and_linked_cage(self):
        from window_guide import _supported_siblings
        bones = [dict(name=n) for n in ("door_pside_f","doorcard_pside_f","mirror_r","mirror_cable_r_upr")]
        groups = {"mirror_r":dict(parent="door_pside_f",children=[1])}
        table = np.zeros((4,5),int)
        table[1:,1:4] = (0,1,0xffff)
        table[2,3] = 2
        blocks = np.zeros((4,11),int)
        blocks[2,6],blocks[2,10] = 2,3
        blocks[3,6:8],blocks[3,10] = (2,1),2
        grid = SimpleNamespace(bones=table,blocks=blocks)
        def allowed():
            return _supported_siblings((1,2,3),bones,groups,grid,0,1,"window_rf")
        self.assertTrue(allowed())
        groups["mirror_r"]["children"].append(4)
        self.assertFalse(allowed())
        groups["mirror_r"]["children"].pop()
        blocks[3,10] = 1
        self.assertFalse(allowed())
        blocks[3,10] = 2
        bones[3]["name"] = "window_rr_mover"
        self.assertFalse(allowed())

    def test_rounding_preserves_the_world_pose_of_pinned_siblings(self):
        rig,bones,groups,damage = DirectLiftTests.joint_data()
        direct = _direct_chain("window_rr","door_right_rear",rig,bones,groups,damage)
        pane,door,axis,native,pivot = DirectLiftTests.layout()
        hand = np.float32(.4131278)
        bones[3]["translation"] = np.asarray([.0,.0,hand])
        bones[2]["pivot"] = np.asarray([.4,.4,.14])
        for i in (3,4):
            bones[i]["pivot"] = bones[2]["pivot"] + bones[i]["translation"]
        stock = SimpleNamespace(positions=native,axes=np.column_stack([np.zeros(3),axis]))
        offset = np.array([.0,.0,.054432131])
        _guide_direct("window_rr",direct,rig,bones,damage.grid,pane,door,stock,paired=(offset,[]))
        guide = rig.details["window_rr"]["liftGuide"]
        z = guide["displacement"][2]
        self.assertAlmostEqual(z,offset[2],places=6)
        self.assertEqual(float(np.float32(float(hand)-z))+z,float(hand))
        np.testing.assert_allclose(rig.positions["doorcard_pside_r"],rig.positions["door_droop_pside_r"]+[0,0,hand])
