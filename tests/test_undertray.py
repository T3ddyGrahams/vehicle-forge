"""An open moving lid may reveal a one-sided imported chassis skin."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from complex_drawable import parts
from panel_lod import PanelDetail
from undertray import expose, verified_backs
from vehicle_scene import IDENTITY


def source():
    points = [(x, y, .1) for y in range(-2, 3) for x in (-1, 1)]
    faces = [k for i in range(0, 8, 2) for k in (i, i+2, i+1, i+1, i+2, i+3)]
    uv = [(i / 10, .5) for i in range(len(points))]
    return points, [(0., 0., -1.)] * len(points), {"TEXCOORD_0": uv}, faces, 17, 0


def moving(role="hood"):
    y = (1, 2) if role == "hood" else (-2, -1)
    return SimpleNamespace(
        selected={}, hidden=set(), panes={}, fixed_glass={}, static_vertices={},
        targets={"chassis": [[-1,-2,0],[1,2,1.5]], "lid": [[-1,y[0],.6],[1,y[1],1]]},
        details={role: dict(anchor="lid", joint="hinge", primitives=3)},
        joints={role:"hinge"})


class TestUndertray(unittest.TestCase):
    def test_active_lid_qualifies_whole_shell_with_reversed_winding_and_normals(self):
        item = source()
        for role in ("hood", "trunk"):
            pts, ns, st, ix, joint, slot = expose(item, moving(role), 65535)
            self.assertEqual((joint, slot), item[-2:])
            self.assertEqual(ix[:24], item[3])
            self.assertEqual(len(ix), 48)
            self.assertEqual(len(pts), 20)
            for i in range(0, 24, 3):
                a, b, c = ix[24+i:27+i]
                self.assertEqual([pts[a],pts[c],pts[b]],
                                 [item[0][j] for j in ix[i:i+3]])
            for i in range(10, len(pts)):
                old = item[0].index(pts[i])
                self.assertEqual(ns[i], (0., 0., 1.))
                self.assertEqual(st["TEXCOORD_0"][i], item[2]["TEXCOORD_0"][old])
            self.assertEqual(expose((pts, ns, st, ix, joint, slot), moving(role), 65535)[3], ix)

    def test_coarse_sheet_crosses_lid_without_any_centroid_inside(self):
        points, normals, uv, _, joint, slot = source()
        item = points, normals, uv, [0,8,1,1,8,9], joint, slot
        rig = moving()
        self.assertEqual(len(expose(item, rig, 65535)[3]), 12)
        rig.targets["lid"] = [[-1,1.8,.6],[1,2.8,1]]
        self.assertIs(expose(item, rig, 65535), item)

    def test_steep_and_vertical_flanks_keep_trace_and_source_edges(self):
        points, normals, _, faces, joint, slot = source()
        points += [(-1,2,.6),(1,2,.6),(-1,1.995,.8)]
        normals += [(0.,1.,0.)] * 3
        faces += [8,10,9,9,10,11,10,12,11]
        streams = {"_origin":[(1,2,0)]*len(points)}
        pts, ns, st, ix, *_ = expose((points,normals,streams,faces,joint,slot), moving(), 65535)
        self.assertEqual(len(ix), len(faces)*2)
        self.assertEqual(set(pts), set(points))
        self.assertEqual(verified_backs(pts,ns,ix,st["_undertrayBack"]),len(faces)//3)
        ns[-1] = (1.,0.,0.)
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            verified_backs(pts,ns,ix,st["_undertrayBack"])

    def test_vertical_wall_back_already_present_across_split_vertices_and_diagonals(self):
        for reverse in ([12,13,14,13,15,14], [12,13,15,12,15,14]):
            points, normals, _, faces, joint, slot = source()
            points += [(-1,2,.6),(1,2,.6)]
            points += points[8:12]
            normals += [(0.,1.,0.)] * 2 + [(0.,-1.,0.)] * 4
            faces += [8,10,9,9,10,11] + reverse
            pts, _, _, ix, *_ = expose((points,normals,{},faces,joint,slot), moving(), 65535)
            self.assertEqual(len(ix), len(faces) + 24)
            self.assertTrue(all(pts[i][2] == .1 for i in ix[len(faces):]))

    def test_no_lid_closed_floor_upper_sheet_trim_and_index_limit(self):
        item = source()
        rig = moving()
        self.assertIs(expose(item, rig, 29), item)
        for points, faces in (
            (item[0], item[3] + item[3][::-1]),
            (item[0], item[3][::-1]),
            ([(x,y,1.) for x,y,z in item[0]], item[3]),
            ([(x*.2,y,z) for x,y,z in item[0]], item[3]),
            (item[0], item[3][:6] + item[3][-6:]),
        ):
            case = (points, *item[1:3], faces, *item[-2:])
            self.assertIs(expose(case, rig, 65535), case)
        rig.joints.clear()
        self.assertIs(expose(item, rig, 65535), item)

    def test_section_reuses_trace_and_skips_paint_glass_emission_and_manual_culling(self):
        pts, ns, uv, ix, joint, _ = source()
        ref = dict(drawable=dict(skeleton=[dict(index=joint,name="chassis")]))
        doc = dict(nodes=[dict(mesh=0)], meshes=[dict(primitives=[dict(material=0)])])
        cfg = {"wheel_source":"native"}
        with patch("complex_drawable.scene_instances",return_value=[(0,IDENTITY,None)]), \
             patch("complex_drawable.primitive_streams",return_value=(
                 pts,[(x,z,-y) for x,y,z in ns],None,uv,ix)):
            for role, material, count in (("matte",{},48), ("paint",{},24),
                    ("matte",dict(alphaMode="BLEND"),24), ("matte",dict(doubleSided=False),24),
                    ("glass",{},24), ("light",{},24)):
                doc["materials"] = [material]
                detail = PanelDetail.from_appearance(dict(automotive=[
                    dict(shader="412da645",role=role)],materials=[material]),None)
                item, = parts(doc,b"",cfg,ref,0,trace=True,steering=set(),rig=moving(),detail=detail)
                self.assertEqual(len(item[3]),count)
                self.assertEqual(item[2]["_origin"],[(0,0,0)]*len(item[0]))
