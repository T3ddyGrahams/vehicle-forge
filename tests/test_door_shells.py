"""An unlabelled rigid assembly requires several independent geometric signals."""
from collections import defaultdict
import unittest
from unittest.mock import patch

import numpy as np

from door_shells import recover


def body(doors=4):
    # Independent connected sheets on either side of the centre line.
    vertices = {}
    doc = {"nodes":[], "meshes":[]}
    def add(layers, material):
        i = len(doc["nodes"])
        doc["nodes"].append({"mesh":i})
        faces,points = [],[]
        for side,lo,hi in layers:
            x,y,z = lo
            u,v,w = hi
            corners = np.array([(x,y,z),(u,v,z),(u,v,w),(x,y,w)],float)
            corners[:,0] *= side
            for index in (0,1,2,2,3,0)*2:
                faces.append(len(points))
                points.append(corners[index])
        doc["meshes"].append({"primitives":[{"faces":faces}]})
        vertices[i,0] = np.asarray(points),material
    pairs = [(side,(.78,-.31,.2),(.94,.82,1.)) for side in (-1,1)]
    if doors==4:
        pairs += [(side,(.74,-1.34,.2),(.93,-.26,1.)) for side in (-1,1)]
    for sheet in pairs:
        add([sheet],"paint")
    add(pairs,"interior")
    add([(s,(.6,a[1]+.05,.99),(.8,b[1]-.06,1.45)) for s,a,b in pairs],"glass")
    return doc,vertices


def plan(doc,vertices,scale=1.,controls=None,explicit=None,existing=None):
    out = defaultdict(dict,existing or {})
    subsets = {}
    box = np.array([[-1,-2.3,0],[1,2.3,1.6]])*scale
    streams = lambda doc,data,p:(p["faces"],)
    with patch("door_shells.primitive_streams",side_effect=streams):
        recover(out,{k:(xyz*scale,m) for k,(xyz,m) in vertices.items()},box,controls or {},
                explicit or {},doc,b"",subsets)
    return out,subsets


class DoorShells(unittest.TestCase):
    def test_two_and_four_door_pairs_split_shared_trim_and_panes(self):
        for count in (2,4):
            doc,meshes = body(count)
            for factor in (.001,1,100):
                resolved,ids = plan(doc,meshes,factor)
                self.assertEqual(len(resolved),2*count)
                for role in ("door_left","door_right","window_lf","window_rf"):
                    self.assertIn(role,resolved)
                self.assertEqual("door_right_rear" in resolved,count==4)
                for key in ((count,0),(count+1,0)):
                    groups = [v for (role,k),v in ids.items() if k==key]
                    self.assertEqual(len(groups),count)
                    self.assertEqual(sorted(np.concatenate(groups)),list(range(12*count)))
                    for group in groups:
                        self.assertEqual(len(group),12)
                        self.assertEqual(len(set(group//12)),1)

    def test_no_guess_without_panes_inner_faces_known_bilateral_seams_and_clear_controls(self):
        for missing in range(6):
            doc,meshes = body()
            del meshes[missing,0]
            self.assertFalse(plan(doc,meshes)[0])
        doc,meshes = body()
        for controls in ({"mode":"manual"},{"parts":{"door_left":"explicit"}}):
            self.assertFalse(plan(doc,meshes,controls=controls)[0])
        self.assertFalse(plan(doc,meshes,explicit={(2,0):"door_right"})[0])
        self.assertEqual(set(plan(doc,meshes,existing={"door_left":{}})[0]),{"door_left"})
        meshes[1,0][0][:,1] += .22
        self.assertFalse(plan(doc,meshes)[0])

    def test_cross_body_strip_and_fused_quarter_never_follow_a_door(self):
        doc,meshes = body()
        # A separate connected crossbar spans both sides of the cabin.
        doc["nodes"].append({"mesh":6})
        doc["meshes"].append({"primitives":[{"faces":[0,1,2]}]})
        meshes[6,0] = np.array([[-.9,.06,.58],[.9,.11,.5],[.9,.12,.8]]),"interior"
        out,sub = plan(doc,meshes)
        self.assertEqual(len(out),8)
        self.assertFalse(any((6,0) in p for p in out.values()))
        self.assertFalse(any(k==(6,0) for _,k in sub))


class IndexedDoorSeams(unittest.TestCase):
    def assembly(self, *, shared=True, partial=False, middle=False, skip=None):
        # Both left and right doors and the rocker are in a single paint
        # primitive. Touching edges share positions but not source indices.
        paint,glass = [],[]
        faces,windows = [],[]
        def extend(dst, ix, points):
            start = len(dst)
            dst.extend(points)
            ix.extend(start+j for j in (0,1,2,2,3,0))
        for side in (-1,1):
            for j,(lo,hi) in enumerate(((-.3,.85),(-1.45,-.3))):
                skin = [(side*.86,lo,.2),(side*.91,hi,.2),(side*.93,hi,1.),(side*.89,lo,1.)]
                extend(paint,faces,skin)
                if skip!=(side,j):
                    lining = list(reversed(skin))
                    if not shared:
                        lining = [(x*.99,y,z) for x,y,z in lining]
                    if partial:
                        lining = [(x,y,z) for x,y,z in skin]
                        lining[0] = (side*.84,lo,.2)
                        lining[3] = (side*.84,lo,1.)
                    extend(paint,faces,lining)
                if middle and j:
                    # Shared source indices indicate a *continuous* panel.
                    end = len(paint)
                    faces.extend((end-8,end-6,end-15))
                extend(glass,windows,[(side*.77,lo+.07,.99),(side*.78,hi-.07,.99),
                                      (side*.62,hi-.12,1.45),(side*.61,lo+.09,1.45)])
        extend(paint,faces,[(-.86,-1.5,.1),(.86,-1.5,.1),(.86,.95,.1),(-.86,.95,.1)])
        doc = {"nodes":[{"mesh":0},{"mesh":1}],"meshes":[
            {"primitives":[{"faces":f}]} for f in (faces,windows)]}
        return doc,{(0,0):(np.array(paint),"paint"),(1,0):(np.array(glass),"glass")}

    def test_distinct_index_shells_share_pillar_positions_without_welding_doors(self):
        for factor in (.01,1.,100.):
            doc,verts = self.assembly()
            resolved,selected = plan(doc,verts,scale=factor)
            self.assertEqual(len(resolved),8)
            for i,per_part in ((0,8),(1,4)):
                groups = [v for (role,k),v in selected.items() if k==(i,0)]
                self.assertEqual(len(groups),4)
                self.assertTrue(all(len(v)==per_part for v in groups))
                np.testing.assert_array_equal(np.sort(np.concatenate(groups)),np.arange(4*per_part))

    def test_blended_liner_tracks_the_door_without_capturing_transmissive_glass(self):
        doc,verts = self.assembly()
        doc["materials"] = [dict(alphaMode="BLEND",pbrMetallicRoughness={
            "baseColorTexture":{"index":0}})]
        # A textured lining directly below the passenger window. Same
        # shader role as the window, different support, no named hints.
        points = np.array([(.67,-.23,.33),(.76,.68,.33),(.76,.68,1.01),(.67,-.23,1.01)])
        doc["nodes"].append({"mesh":2})
        doc["meshes"].append({"primitives":[{"faces":[0,1,2,2,3,0],"material":0}]})
        verts[2,0] = points,"glass"
        resolved,_ = plan(doc,verts)
        self.assertIn((2,0),resolved["door_right"])
        self.assertNotIn((2,0),resolved["window_rf"])
        doc["materials"][0]["extensions"] = {"KHR_materials_transmission":{"transmissionFactor":.5}}
        self.assertNotIn((2,0),plan(doc,verts)[0]["door_right"])
        del doc["materials"][0]["extensions"]
        doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] = [1.,1.,1.,.25]
        self.assertNotIn((2,0),plan(doc,verts)[0]["door_right"])

    def test_continuous_mesh_partial_seams_and_incomplete_pairs_are_not_movable(self):
        for options in (dict(shared=False),dict(partial=True),dict(middle=True),dict(skip=(1,1))):
            self.assertFalse(plan(*self.assembly(**options))[0], options)
        doc,verts = self.assembly()
        del verts[1,0]
        self.assertFalse(plan(doc,verts)[0])


class AnonymousCovers(unittest.TestCase):
    def assembly(self,scale=1.):
        doc,mesh = body()
        panes = {}
        def add(kind, a,b,extra=None):
            index = len(doc["nodes"])
            doc["nodes"].append({"mesh":index})
            def sheet(a,b):
                x,y,z = a
                u,v,w = b
                corners = np.array([(x,y,z),(u,y,z),(u,v,w),(x,v,w)],float)
                return corners[list((0,1,2,2,3,0)*2)]
            points = sheet(a,b)
            if extra:
                points = np.vstack((points,sheet(*extra)))
            doc["meshes"].append({"primitives":[{"faces":list(range(len(points)))}]})
            key = index,0
            mesh[key] = (points,kind)
            return key
        for role, lo,hi in (
            ("windscreen",(-.73,.40,.96),(.73,1.08,1.43)),
            ("windscreen_r",(-.65,-2.05,1.02),(.65,-1.62,1.43))):
            key = add("glass",lo,hi)
            panes[role] = {key:(key[0],mesh[key][0]*scale)}
        add("paint",(-.78,.97,.78),(.78,2.1,1.04))
        add("clearcoat",(-.65,-2.14,.66),(.65,-1.87,1.04))
        add("paint",(-.65,-1.83,1.38),(.65,-1.49,1.52))
        add("interior",(-.64,-2.13,.66),(.64,-1.86,1.04),
            ((-.95,-1.1,.4),(.95,1.2,.9)))
        add("chrome",(-.08,-2.15,.84),(.08,-2.11,.98))
        add("paint",(-.86,-2.21,.2),(.86,-1.87,.74))
        add("paint",(-.55,-1.3,1.47),(.55,.02,1.52))
        return doc,mesh,panes

    def test_islands_and_glass_support_agree_at_every_scale(self):
        from pane_parts import rear_support
        for scale in (.01,1.,100.):
            doc,mesh,panes = self.assembly(scale)
            out,sub = plan(doc,mesh,scale,existing=panes)
            self.assertEqual(set(out["hood"]),{(8,0)})
            self.assertEqual(set(out["trunk"]),{(9,0),(10,0),(11,0),(12,0)})
            self.assertEqual(sorted(sub["trunk",(11,0)]),list(range(12)))
            self.assertEqual(rear_support(out,{},np.array([[-1,-2.3,0],[1,2.3,1.6]])*scale),"trunk")
            self.assertEqual(set(out["windscreen_r"]),{(7,0)})

    def test_decline_an_ambiguous_screen_or_uncorroborated_frame(self):
        for i in (9,10,11):
            doc,mesh,panes = self.assembly()
            del mesh[i,0]
            self.assertNotIn("trunk",plan(doc,mesh,existing=panes)[0])
        doc,mesh,panes = self.assembly()
        panes["windscreen_r"][7,0][1][:,1] += .72
        mesh[8,0][0][:,1] -= .76
        out,_ = plan(doc,mesh,existing=panes)
        self.assertNotIn("hood",out)
        self.assertNotIn("trunk",out)
        self.assertIn("door_right_rear",out)

    def test_preserve_authored_panels(self):
        doc,mesh,panes = self.assembly()
        panes.update(hood={(1,5):(1,np.ones((3,3)))},trunk={(5,3):(5,np.ones((3,3)))})
        out,_ = plan(doc,mesh,existing=panes)
        self.assertEqual(set(out["hood"]),{(1,5)})
        self.assertEqual(set(out["trunk"]),{(5,3)})
