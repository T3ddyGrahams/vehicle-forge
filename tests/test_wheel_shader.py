"""Exercise the renderer's joint lookup, independently of the vertex declaration."""
import struct
import unittest

import numpy as np
from complex_drawable import reduce_indices
from meshlet_buffer import encode_meshlets
from native_preflight import check_meshlet_joints
from wheel_lod import simplify


POINTS = [(0.,0.,0.),(0.,1.,0.),(0.,1.,1.),(0.,0.,1.)]
FACES = [0,1,2,2,3,0]


def buffers(joint, width):
    vb = bytearray(128)
    struct.pack_into("<I", vb, 32, (128//2)<<8)
    vb.extend(joint.to_bytes(width,"little")*4)
    return vb, encode_meshlets(POINTS,FACES,joint_width=width)


def shader_replay(vb, ib):
    header, faces, entries = struct.unpack_from("<III", ib)
    start = 12 + (header & 0x1ffff)*16 + faces*4
    remap = struct.unpack_from(f"<{entries}H", ib, start)
    slot = struct.unpack_from("<I", vb, 32)[0]
    result = []
    for vertex in remap:
        address = ((slot >> 7) & 0x1fffffc) + (vertex << ((header >> 17) & 31))
        packed, = struct.unpack_from("<I", vb, address & ~3)
        mask = 65535 if (header >> 17) & 4095 else 255
        result.append((packed >> ((address & 3)*8)) & mask)
    return result


class WheelShader(unittest.TestCase):
    def test_shader_stride_matches_written_width_including_small_ids_in_wide_lod(self):
        for joint,width in [(223,1),(255,1),(256,2),(258,2),(188,2),(511,2)]:
            with self.subTest(joint=joint,width=width):
                vb,ib = buffers(joint,width)
                self.assertEqual(shader_replay(vb,ib),[joint]*4)
                check_meshlet_joints(ib,vb,width,4,joint)
        with self.assertRaises(ValueError):
            encode_meshlets(POINTS,FACES,joint_width=4)

    def test_old_header_splits_one_joint_into_two_despite_valid_vertex_stream(self):
        for joint,decoded in [(258,[2,1,2,1]),(223,[223,0,223,0])]:
            vb,ib = buffers(joint,2)
            old = bytearray(ib)
            old[2] &= ~2
            self.assertEqual(struct.unpack_from("<4H",vb,128),(joint,)*4)
            self.assertEqual(shader_replay(vb,old),decoded)
            with self.assertRaisesRegex(ValueError,"Meshlet joint stride"):
                check_meshlet_joints(old,vb,2,4,joint)

    def test_real_declarations_and_high_joint_shader_fetch_in_every_available_tier(self):
        import hashlib
        import os
        from pathlib import Path
        from complex_drawable import DrawableWriter
        from donor_profiles import TIERS, PINS
        from reference_fragment import PHYSICAL, ReferenceFragment
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not directory:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR for native declaration readback")
        root = Path(directory)
        seen = set()
        for donor, pins in PINS.items():
            if not (root/(donor+".zft")).is_file():
                continue
            for suffix, pin in zip(TIERS, pins):
                path = root/(donor+suffix+".zft")
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),pin)
                f = ReferenceFragment(path)
                def read(at, fmt="H"):
                    return struct.unpack_from("<"+fmt, f.v, at)[0]
                for lod in range(4):
                    field = f.draw+80+8*lod
                    if not read(field,"Q"):
                        continue
                    level = f.ptr(field)
                    for model in range(read(level+8)):
                        mesh = f.ptr(f.ptr(level)+8*model)
                        for section in range(read(mesh+16)):
                            g = f.ptr(f.ptr(mesh+8)+8*section)
                            vb = f.ptr(g+8)
                            decl = f.ptr(vb+64)
                            width = f.v[decl+228]
                            if width not in (1,2):  # Exclude skinned and constant-joint layouts.
                                continue
                            ib = f.ptr(f.ptr(g+64))
                            header, = struct.unpack_from("<I", f.p, read(ib+24,"Q")-PHYSICAL)
                            self.assertEqual((header>>17)&4095,width-1)
                            self.assertEqual(f.v[decl+280],{1:62,2:57}[width])
                            seen.add((suffix,width))
                writer = DrawableWriter(f,0)
                for joint in (255,256,read(f.ptr(f.draw+24)+108)-1):
                    g,_ = writer.geometry(POINTS,[(1,0,0)]*4,{},FACES,joint)
                    vb = f.ptr(g+8)
                    ib = f.ptr(f.ptr(g+64))
                    start = read(vb+24,"Q")-PHYSICAL
                    offset = read(ib+24,"Q")-PHYSICAL
                    vertex = f.p[start:start+4*read(vb+8,"I")]
                    index = f.p[offset:offset+4*read(ib+8,"I")]
                    width = f.v[f.ptr(vb+64)+228]
                    self.assertEqual(width,max(writer.channels[8][1],1 if joint<=255 else 2))
                    self.assertEqual(shader_replay(vertex,index),[joint]*4)
        self.assertTrue(all((tier,2) in seen for tier in TIERS))
        self.assertIn(("_hi",1),seen)

    def test_reject_out_of_range_remap_and_misaligned_stream(self):
        vb,ib = buffers(258,2)
        bad = bytearray(ib)
        struct.pack_into("<H",bad,12+16+2*4,4)
        with self.assertRaisesRegex(ValueError,"invalid vertex"):
            check_meshlet_joints(bad,vb,2,4,258)
        vb[130] = 0
        with self.assertRaisesRegex(ValueError,"different joint"):
            check_meshlet_joints(ib,vb,2,4,258)

    def test_mirrored_hub_space_and_detached_inner_face(self):
        # Distinct surfaces inside one grid cell must not be welded.
        pts = np.array(POINTS + [(.01,y,z) for x,y,z in POINTS])
        tris = FACES + [i+4 for i in FACES]
        for pivot in [(.747,1.368,.062),(-.747,1.368,.062)]:
            self.assertEqual(simplify(pts+pivot,[(1,0,0)]*8,None,tris,pivot,.08),tris)

    def test_body_lods_preserve_exact_closed_shell_even_after_cluster_loss(self):
        # The centre of the first edge is closer to its non-extreme corner.
        # One other, internal edge may still collapse. The last unused point
        # must not participate in calculating any of the six contact limits.
        pts = np.array([(0,0,0),(.01,0,0),(.02,.01,0),(.01,.5,0),
                        (1,0,0),(1,.5,0),(.5,.24,0),(.51,.25,0), (5,8,2)])
        src = [0,1,2, 0,2,3, 2,1,4, 2,4,6, 2,6,3, 3,6,7, 3,7,5, 6,4,7, 7,4,5]
        for axis in range(3):
            for sign in (-1, 1):
                points = np.roll(pts * sign, axis, axis=1)
                normals = np.roll([(0,0,1)] * len(pts), axis, axis=1)
                result = src
                for step in (.08, .16):
                    result = simplify(points, normals, None, result, None, step)
                    self.assertLess(len(result), len(src))
                    self.assertNotIn(8, result)
                    for limit in (np.min, np.max):
                        np.testing.assert_array_equal(limit(points[src], 0), limit(points[result], 0))
                    a,b,c = points[np.array(result).reshape(-1,3)].transpose(1,0,2)
                    self.assertTrue((np.cross(b-a,c-a) @ normals[0] > 0).all())

    def test_body_lod_retains_collapsed_panel_signal_and_ignores_repeated_indices(self):
        pts = [(0,0,0),(.01,0,0),(0,.01,0),(0,1,0),(1,0,0),(4,4,4)]
        faces = [0,1,2]
        self.assertEqual(simplify(pts, [(0,0,1)]*6, None, faces, None, .08, keep_small=False), [])
        result = simplify(pts, [(0,0,1)]*6, None, faces+[5,5,5,1,4,3], None, .08)
        self.assertNotIn(5, result)
        self.assertIn(4, result)

    def test_lod_keeps_tiny_trim_in_the_same_primitive_as_a_large_surface(self):
        points = POINTS + [(0,.2,.2),(0,.201,.2),(0,.2,.201)]
        indices = FACES + [4,5,6]
        uv = [(y,z) for _,y,z in points]
        for pivot in (None, (0,0,0)):
            for grid in (.025, .08):
                with self.subTest(pivot=pivot, grid=grid):
                    reduced, _ = reduce_indices(points, [(1,0,0)]*7, uv, indices, pivot, grid)
                    self.assertEqual(reduced, indices)

    def test_lod_does_not_flatten_a_nonzero_uv_triangle(self):
        pts = [(0,.015625,0),(0,.03125,0),(0,0,1),(0,0,-1)]
        uv = [(.5,0),(1,0),(.5,1),(.5,-1)]
        indices = [0,1,2,1,2,3]
        for pivot in ((0,0,0), None):
            self.assertEqual(simplify(pts,[(1,0,0)]*4,uv,indices,pivot,.08),indices)

    def test_collapse_never_reverses_spoke_or_uv_winding(self):
        # Dropping vertex 1 would put the third corner across the opposite edge.
        pts = [(0,-.02,0),(0,.02,0),(0,0,1),(0,0,-1)]
        uv = [(0,0),(1,0),(.5,1),(.5,-1)]
        indices = [0,1,2,1,2,3]
        ns = [(1,0,0)]*4
        self.assertEqual(simplify(pts,ns,None,indices,(0,0,0),.08),indices)
        pts[0]=(0,.01,0)
        self.assertEqual(simplify(pts,ns,uv,indices,(0,0,0),.08),indices)
        self.assertEqual(simplify(pts,ns,None,indices,(0,0,0),.08),[0,2,3])
