"""Only narrow surface conductors travel on their actual moving pane."""
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
from pane_parts import printed_grid, bind_printed_grids
from test_vehicle_glass import BONES, fixture, part
from vehicle_glass import planned_windows, read_windows


SHEET = np.asarray([(-1,0,0),(1,0,0),(1,1,0),(-1,1,0)],float)
FACES = [0,1,2,0,2,3]


def grid(*, depth=.006, count=6, width=.002, left=-.85):
    points,indices = [],[]
    for y in np.linspace(.15,.83,count):
        indices.extend(len(points)+i for i in FACES)
        points.extend([(left,y,depth),(.85,y,depth),(.85,y+width,depth),(left,y+width,depth)])
    return np.asarray(points), indices


class PrintedGlass(unittest.TestCase):
    def test_scale_orientation_and_non_matching_bands(self):
        points,indices = grid()
        basis = np.array([[0,0,-1],[1,0,0],[0,1,0]])
        self.assertTrue(printed_grid(points@basis*35,indices,SHEET@basis*35,FACES))
        for kw in (dict(depth=.06),dict(count=2),dict(width=.04),dict(left=-1.1)):
            with self.subTest(kw=kw):
                self.assertFalse(printed_grid(*grid(**kw),SHEET,FACES))
        # One strip over a missing piece of the glass is enough to reject
        # the assignment, even when the bounds of the opening match.
        self.assertFalse(printed_grid(points,indices,SHEET,[0,1,2,3,3,3]))

    def test_matching_local_indices_and_manual_binding(self):
        sheet,wire = (0,5),(0,9)
        doc = {"nodes":[{"mesh":0}],"meshes":[{"_source_primitives":[5,9],
               "primitives":[{"material":0},{"material":1}]}]}
        def read(_doc,_data,primitive):
            xyz,ix = grid() if primitive["material"] else (SHEET,FACES)
            return xyz,None,None,{},ix
        name = "windscreen_r"
        for explicit,role,controls,expected in (({},"accent",{},True),({wire:"trunk"},"accent",{},False),
                                  ({},"paint",{},False),({},"matte",{"mode":"manual"},False)):
            rig = Rig(panes={sheet:name},selected={wire:"trunk",(2,0):"trunk"},details={name:{}})
            with self.subTest(role=role,explicit=explicit,controls=controls), patch("pane_parts.primitive_streams",read):
                bind_printed_grids(rig,doc,None,[{},{"role":role}],{0:np.eye(4)},explicit,controls)
                self.assertEqual(wire in rig.panes,expected)
                self.assertEqual(wire in rig.selected,not expected)
                self.assertEqual(rig.pane_traces,{wire:name} if expected else {})
                self.assertEqual(rig.selected[2,0],"trunk")

    def test_only_glass_supplies_the_native_shatter_slot(self):
        f = fixture()
        name = "windscreen_r"
        for first in (True,False):
            wire = part(2,joint=BONES[name],material=0)
            wire[2]["_origin"] = [(4,9,0)]*len(wire[0])
            pane = part(2,joint=BONES[name])
            def render(items, mapping):
                return planned_windows(items,f,1,BONES,read_windows(f.v),lambda item:item,
                                       {35:name},traces=mapping)
            items = [wire,pane] if first else [pane,wire]
            output,slots = render(items,{(4,9):name})
            self.assertEqual(len(output),2)
            self.assertIs(output[slots[35]],pane)
            for stale in ({},{(4,9):"window_lf"},{(4,10):name}):
                with self.assertRaisesRegex(ValueError,"non-glass"):
                    render(items,stale)
            with self.assertRaisesRegex(ValueError,"Missing glass"):
                render([wire],{(4,9):name})
