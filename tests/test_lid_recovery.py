"""Only detached surfaces with corroborating geometry may follow a missing hinge."""
import unittest
from unittest.mock import patch

import numpy as np

from component_hints import exported
from lid_recovery import recover, _lamp_inserts


BOX = np.array([[-1,-2.5,0],[1,2.5,1.5]])


def marker(sign=1, *, controls=None, ambiguous=False, shift=0.):
    # The translated source joint has no renderable child. A detached skin
    # stores the same world pivot in local extras, with unrelated labels.
    pivot = [0,.95,-sign]
    mesh = dict(mesh=0, extras=dict(pivot=pivot))
    doc = dict(nodes=[dict(translation=pivot),mesh,dict(mesh=1),dict(mesh=2),mesh])
    matrices = [np.eye(4) for _ in doc["nodes"]]
    matrices[0][:3,3] = pivot
    matrices[1][0,3] = shift
    hint = ("trunk" if sign>0 else "hood",0)
    nodes = {0:(hint,hint)}
    skin = np.array([[-.8,1,.95],[.8,2.35,.67],[0.,2.3,.7]])*[1,sign,1]
    loose = {(1,0):(skin,"paint"),(2,0):(skin[2:],"metal"),(3,0):(BOX,"paint")}
    if ambiguous:
        loose[4,0] = loose[1,0]
    out,info = {},{}
    recover(out,loose,BOX,controls or {},{},nodes,matrices,doc,b"",{},info)
    return out,info


def nose(*, weld=False, duplicate=False):
    # One indexed body primitive with a hood behind the apron, plus its
    # differently textured seam and unrelated bumper trim in a second one.
    skin = np.array([(x,1+y*.3,.95-y*.055)
                     for y in range(5) for x in np.linspace(-.75,.75,6)])
    faces = [k+d for k in range(24) if k%6<5 for d in (0,1,7,7,6,0)]
    outer = np.array([[-.85,2.45,.16],[.85,2.45,.16],[.95,-1.,.52]])
    if weld:
        outer[0] = skin[-1]
    liner = np.vstack((skin[:3],outer))
    primitive = dict(faces=faces+[30,31,32])
    mesh = dict(_source_primitives=[3,8],
                primitives=[primitive,dict(faces=[0,1,2,3,4,5])])
    doc = dict(nodes=[dict(mesh=0),dict(mesh=0)],meshes=[mesh])
    loose = {(0,3):(np.vstack((skin,outer)),"metallic_paint"),(0,8):(liner,"interior")}
    if duplicate:
        loose[1,3] = loose[0,3]
    screen = np.array([[-.64,.3,1.4],[.64,1,.99]])
    existing = dict(windscreen={(2,0):(2,screen)},door_left={},door_right={})
    subsets = {}
    with patch("lid_recovery.primitive_streams",side_effect=lambda d,b,p:(p["faces"],)):
        recover(existing,loose,BOX,{},{},{},None,doc,b"",subsets,{})
    return existing,subsets


class LidRecovery(unittest.TestCase):
    def test_front_luggage_and_rear_engine_are_bound_by_physical_end(self):
        for direction,role in ((1,"hood"),(-1,"trunk")):
            out,info = marker(direction)
            self.assertEqual(list(out),[role])
            self.assertEqual(set(out[role]),{(1,0),(2,0)})
            self.assertEqual({i for i,_ in out[role].values()},{0})
            self.assertIn("hinge",info[role])

    def test_ambiguous_origins_different_pivots_and_manual_choices_are_preserved(self):
        self.assertFalse(marker(ambiguous=True)[0])
        self.assertFalse(marker(shift=.05)[0])
        for options in ({"mode":"manual"},{"parts":{"hood":""}},{"pivots":{"hood":[0,0,0]}}):
            self.assertFalse(marker(controls=options)[0])

    def test_exported_names_require_complete_component_tokens(self):
        for name in ("LiftGate", "deck_lid", "luggage_cover", "frunk_hinge"):
            self.assertEqual(exported(name),"trunk")
        for name in ("EngineLid", "engine_cover"):
            self.assertEqual(exported(name),"hood")
        for name in ("engine_cover_logo", "LiftGate_handle", "chassis#hood"):
            self.assertIsNone(exported(name))

    def test_front_skin_and_shared_liner_keep_source_indices(self):
        out,subsets = nose()
        self.assertEqual(set(out["hood"]),{(0,3),(0,8)})
        self.assertEqual(subsets["hood",(0,3)].tolist(),list(range(30)))
        self.assertEqual(subsets["hood",(0,8)].tolist(),[0,1,2])

    def test_welded_fenders_and_ambiguous_covers_do_not_move(self):
        for out,subsets in (nose(weld=True),nose(duplicate=True)):
            self.assertNotIn("hood",out)
            self.assertFalse(subsets)

    def test_lamp_spanning_hatch_and_fender_retains_two_separate_owners(self):
        cover = np.array([[.25,-2.4,.51],[.5,-2.32,.67],[.25,-2.36,.63]])
        outer = cover+[.20,0.,0.]
        chip = np.array([[.32,-2.37,.54],[.39,-2.35,.62],[.32,-2.36,.63]])
        edge = chip.copy()
        edge[:,0] = [.46,.49,.48]  # coincident with both covers
        mixed = np.vstack((chip,edge,chip+[.25,0.,0.]))
        doc = dict(nodes=[dict(mesh=0)]*4,meshes=[dict(primitives=[{}])])
        loose = {(0,0):(cover,"glass"),(1,0):(chip,"light")}
        moving = {key:(0,xyz) for key,(xyz,_) in loose.items()}
        other = {2:{(2,0):(outer,"glass")},3:{(3,0):(mixed,"light")}}
        def islands(doc,data,key,xyz,weld):
            return np.arange(len(xyz)).reshape(-1,3)
        with patch("lid_recovery._islands",side_effect=islands):
            parts = dict(_lamp_inserts(moving,loose,other,doc,b"",np.ptp(BOX,axis=0)))
            self.assertEqual(list(parts),[(3,0)])
            self.assertEqual(parts[3,0].tolist(),[0,1,2])
            del moving[1,0]
            self.assertFalse(list(_lamp_inserts(moving,loose,other,doc,b"",np.ptp(BOX,axis=0))))

    def test_coincident_shoulder_needs_an_opposed_liner_and_a_fixed_floor(self):
        # The fender touches the hood but has its own indices. A narrow
        # paint insert shares two edge points, an unrelated patch only one.
        skin = np.array([(x,1+y*.3,.95-y*.055)
                         for y in range(5) for x in np.linspace(-.75,.75,6)])
        faces = [k+d for k in range(24) if k%6<5 for d in (0,1,7,7,6,0)]
        outer = np.vstack((skin,skin[-1],[-.96,2.4,.15],[.9,1.,.35],
                           skin[8:10],[.01,1.35,.86],skin[11],[.6,1.34,.88],[.5,1.4,.88]))
        # A separate vent cap sits on the paint, two similar pieces under
        # it belong to the recess and must not follow the opening.
        cap = np.array([[-.03,1.06,.939],[.03,1.06,.939],[.01,1.09,.9335]])
        outer = np.vstack((outer,cap,cap-[0.,0.,.03],cap-[0.,0.,.012]))
        outer_faces = faces + list(range(30,48))
        lining = skin.copy()
        lining[:,0] += 1.e-7
        floor = skin.copy()
        floor[:6,2] -= .04
        sheet = np.vstack((lining,floor))
        inside = np.array(faces).reshape(-1,3)[:,::-1].ravel().tolist()

        def run(back=inside, points=sheet, scale=1., duplicate=False):
            index = back + [i+30 for i in faces]
            meshes = [dict(primitives=[dict(faces=values)]) for values in (outer_faces,index)]
            doc = dict(nodes=[dict(mesh=0),dict(mesh=1),dict(mesh=1)],meshes=meshes)
            loose = {(0,0):(scale*outer,"paint"),(1,0):(scale*points,"interior")}
            if duplicate:
                loose[2,0] = loose[1,0]
            screen = scale*np.array([[-.64,.3,1.4],[.64,1,.99]])
            existing = dict(windscreen={(3,0):(3,screen)},door_left={},door_right={})
            subsets = {}
            with patch("lid_recovery.primitive_streams",side_effect=lambda d,b,p:(p["faces"],)):
                recover(existing,loose,BOX*scale,{},{},{},None,doc,b"",subsets,{})
            return existing,subsets

        for scale in (.2,1.,50.):
            out,subsets = run(scale=scale)
            self.assertEqual(set(out["hood"]),{(0,0),(1,0)})
            self.assertEqual(sorted(subsets["hood",(0,0)]),list(range(30))+[33,34,35,39,40,41])
            self.assertEqual(subsets["hood",(1,0)].tolist(),list(range(30)))
        for out,subsets in (run(back=faces),run(points=np.vstack((lining,skin))),
                            run(points=sheet+[.001,0.,0.]),run(duplicate=True)):
            self.assertNotIn("hood",out)
            self.assertFalse(subsets)
