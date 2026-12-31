"""Source glass groups can contain fixed inserts as well as roll-up sheets."""
import unittest

import numpy as np
from pane_parts import pane_islands, bind_fixed


def rect(x,y,z,length,height):
    return [(x,y,z),(x,y+length,z),(x,y+length,z+height),(x,y,z+height)]


def meshes(*sheets):
    return (np.vstack(sheets),[4*i+k for i in range(len(sheets)) for k in (0,1,2,2,3,0)])


class GlassParts(unittest.TestCase):
    def test_partition_sedan_and_hatch_motion_use_the_fitted_panel(self):
        from pane_parts import rear_support, native_support
        box = np.array([[-1,-2,0],[1,2,1.4]])
        glass = np.array([[-.65,-1.7,.98],[.65,-1.48,1.33]])
        parts = {"windscreen_r":{(3,0):(3,glass)}}
        self.assertEqual(rear_support(parts,{},box),"body")
        parts["trunk"] = {(7,0):(7,np.array([[-.74,-2,.2],[.74,-1.45,.99]]))}
        self.assertEqual(rear_support(parts,{},box),"body")
        nodes = {3:(("windscreen_r",3),("hood",7))}
        self.assertEqual(rear_support(parts,nodes,box),"trunk")
        parts["trunk"][7,0][1][1,2] = 1.36
        self.assertEqual(rear_support(parts,{},box),"trunk")
        links = {"trunk":("bonnet_mesh","bonnet"),"hood":("boot","boot")}
        groups = {"windscreen_r":{"parent":"mover"},"mover":{"parent":"bonnet"}}
        self.assertEqual(native_support("windscreen_r",groups,links),"trunk")
        groups["mover"]["parent"] = "windscreen_r"
        self.assertIsNone(native_support("windscreen_r",groups,links))
        groups["mover"]["parent"] = "chassis"
        self.assertEqual(native_support("windscreen_r",groups,links),"body")

    def test_quarter_panel_mirror_and_two_joined_skins(self):
        main=rect(-.8,0,.4,1,.6)
        inner=rect(-.79,.02,.4,.96,.58)
        mirror=rect(-1.04,.8,.42,.18,.1)
        quarter=rect(-.8,-.25,.44,.28,.41)
        island=meshes(main,mirror,inner,quarter)
        for factor in (.33,1.,19.):
            p,indices=island
            result=pane_islands({(1,2):(p*factor,indices)})
            self.assertEqual(result,{(1,2):{**dict.fromkeys(range(4,8),"outboard"),
                                           **dict.fromkeys(range(12,16),"fixed")}})
        # Disconnected inner skins in another material still move together.
        self.assertFalse(pane_islands({1:meshes(main),2:meshes(inner)}))
        self.assertFalse(pane_islands({1:meshes(main,rect(-.8,.85,.4,.15,.23))}))

    def test_symmetric_end_sheets_do_not_choose_a_moving_side_by_order(self):
        one,two=rect(.8,0,0,.5,.5),rect(.8,.52,0,.5,.5)
        for a,b in ((one,two),(two,one)):
            self.assertFalse(pane_islands({"pane":meshes(a,b)}))

    def test_middle_window_requires_visible_pair_and_position_behind_rear_panes(self):
        from pane_parts import rear_quarters, auxiliary_side
        self.assertEqual(auxiliary_side("main-window_lm"),"l")
        self.assertEqual(auxiliary_side("window_rm1__vf_7"),"r")
        self.assertIsNone(auxiliary_side("window_rm_seal"))
        def part(i,x,y):
            return {(i,0):(i,np.asarray(rect(x,y,.6,.7,.4),float))}
        owned = {"window_lr":part(3,-.8,-1.),"window_rr":part(4,.8,-1.)}
        extra = {"l":part(5,-.8,-1.7),"r":part(6,.8,-1.7)}
        ok = rear_quarters(extra,owned,{}, {})
        self.assertEqual(set(ok),{"window_quarter_lr","window_quarter_rr"})
        self.assertIs(ok["window_quarter_lr"],extra["l"])
        self.assertFalse(rear_quarters(extra,owned,{"parts":{"window_quarter_rr":None}},{}))
        self.assertFalse(rear_quarters(extra,owned,{"mode":"manual"},{}))
        self.assertFalse(rear_quarters(extra,owned,{}, {(7,0):"window_quarter_rr"}))
        for x,y in ((0,-1.7),(-.8,-.4),(.8,-1.7),(-.8,-2.)):
            self.assertFalse(rear_quarters(dict(extra,l=part(5,x,y)),owned,{}, {}))
        self.assertFalse(rear_quarters({"l":extra["l"]},owned,{}, {}))

    def test_fixed_glass_moves_with_door_and_only_a_related_mirror(self):
        bones=[dict(name=n,index=i,parent=p) for i,(n,p) in enumerate((
            ("chassis",None),("door_dside_f",0),("window_lf_mover",1),("mirror_l",1)))]
        table={b["name"]:b for b in bones}
        def go():
            return bind_fixed("window_lf_mover",table,bones,range(4),{42:{0:"outboard",1:"fixed"}})
        self.assertEqual(go(),{42:{0:"mirror_l",1:"door_dside_f"}})
        table["mirror_l"]["parent"]=0
        self.assertEqual(go(),{42:{0:"door_dside_f",1:"door_dside_f"}})
