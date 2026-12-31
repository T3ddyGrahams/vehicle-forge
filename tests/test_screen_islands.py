"""Identify individual intact panes even when exported under one glass material."""
import unittest
from unittest.mock import patch

import numpy as np

from pane_parts import cabin_ends
from vehicle_lighting import partition


def sheet(y, slope=.8):
    return np.array([[-.76,y,.83],[.76,y,.83],[.61,y-slope,1.3],[-.61,y-slope,1.3]])


def triangles(n):
    return [4*i+j for i in range(n) for j in (0,1,2,2,3,0)]


class ScreenIslands(unittest.TestCase):
    def setUp(self):
        self.body = np.array([[-1,-2.3,.12],[1,2.3,1.45]])
        self.front = sheet(1.17)
        self.rear = sheet(-2,-.68)
        self.lamp = sheet(-2,-.23)*[.19,1,.6]+[.65,0,0]

    def match(self, *sections, centre=None, scale=1, controls=None, resolved=None, nodes=None, explicit=None):
        data = {(n,91):np.vstack(xyz) for n,xyz in enumerate(sections)}
        doc = {"nodes":[{"mesh":i} for i in range(len(data))],
               "meshes":[{"_source_primitives":[91],"primitives":[{"i":i}]} for i in range(len(data))]}
        centre = np.zeros(3) if centre is None else np.asarray(centre)
        owners, chosen = dict(resolved or {}),{}
        def geometry(doc,buffer,prim):
            return (triangles(len(sections[prim["i"]])),)
        with patch("pane_parts.primitive_streams",side_effect=geometry):
            cabin_ends(owners,{k:scale*v+centre for k,v in data.items()},self.body*scale+centre,
                       controls or {},explicit or {},nodes or {},doc,None,chosen)
        return owners,chosen

    def test_connected_faces_only_across_units_origins_and_triangle_order(self):
        key=(0,91)
        for size in (.01,1.,100.):
            for forward in (True,False):
                a,b=(self.front,self.rear) if forward else (self.rear,self.front)
                owners, selected = self.match([a,self.lamp,b],scale=size,centre=[.1,-.38,.2])
                self.assertEqual(set(owners),{"windscreen","windscreen_r"})
                assignments={i:role for (role,k),indices in selected.items() for i in indices}
                self.assertEqual(len(assignments),8)
                groups=partition(triangles(3),assignments,"chassis")
                self.assertEqual(groups["chassis"],triangles(3)[6:12])
                self.assertEqual(groups["windscreen"],triangles(3)[:6] if forward else triangles(3)[12:])
                self.assertEqual(len(owners["windscreen_r"][key][1]),4)

    def test_matching_glass_skins_on_two_materials_and_an_unrelated_layer(self):
        owners,selected=self.match([self.front,self.rear],[self.front-[0,.01,0]])
        self.assertEqual(set(owners["windscreen"]),{(0,91),(1,91)})
        self.assertEqual(len(selected),2)
        owners,selected=self.match([self.front,self.rear],[self.front+[0,.44,0]])
        self.assertEqual(set(owners),{"windscreen_r"})
        self.assertEqual(len(selected),1)

    def test_incomplete_pairs_roofs_lights_and_inverted_inserts(self):
        roof=self.front*[1.,1.,.04]+[0,0,1.22]
        bar=sheet(1.2)*[1.1,1,.6]
        left=self.front*[.24,1,1]-[.65,0,0]
        right=self.front*[.24,1,1]+[.65,0,0]
        wrong=sheet(.32,-.67)
        self.assertFalse(self.match([roof,bar,left,right,wrong])[0])
        self.assertFalse(self.match([self.front-[.4,0,0]])[0])

    def test_preserve_manual_assignment_hierarchy_and_explicit_disable(self):
        for options in (dict(controls={"mode":"manual"}),dict(nodes={0:"door_left"}),
                        dict(resolved={"door_left":{(0,91):None}})):
            self.assertNotIn("windscreen",self.match([self.front],**options)[0])
        for options in (dict(controls={"parts":{"windscreen":""}}),
                        dict(controls={"pivots":{"windscreen":[0,1,.9]}}),
                        dict(explicit={(7,1):"windscreen"})):
            self.assertEqual(list(self.match([self.front,self.rear],**options)[0]),["windscreen_r"])
