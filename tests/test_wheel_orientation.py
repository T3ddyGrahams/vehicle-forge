"""Regression coverage for native rim sockets and imported wheel instances."""
import struct
import unittest

import numpy as np

from complex_drawable import parts
from native_preflight import verify_pose
from surface_frame import tangents
from vehicle_fit import orient_right_wheels


CORNERS = ("lf", "rf", "lr", "rr")


class WheelOrientation(unittest.TestCase):
    def test_native_socket_correction_is_idempotent(self):
        names = ["chassis", *("wheel_" + c for c in CORNERS)]
        count = len(names)
        bones, inverse, local, strings = 256, 656, 976, 1296
        buf = bytearray(1600)

        def link(field, offset):
            struct.pack_into("<Q", buf, field, 0x50000000 + offset)

        link(24, 64)
        link(88, 128)
        for field, offset in ((40, bones), (48, inverse), (56, local)):
            link(128 + field, offset)
        struct.pack_into("<H", buf, 236, count)
        parents = [65535, 0, 0, 0, 0]
        for i, name in enumerate(names):
            at = bones + i * 80
            struct.pack_into("<4f", buf, at, 0, 0, 0, 1)
            struct.pack_into("<3f", buf, at + 32, 1, 1, 1)
            link(at + 48, strings + 40 * i)
            buf[strings + 40 * i:strings + 40 * i + len(name)] = name.encode()
            struct.pack_into("<H", buf, at + 70, parents[i])
            pose = np.eye(4, dtype="<f4")
            pose[3,:3] = (0, 0, 0) if not i else (i, i + 1, i + 2)
            buf[local + i*64:local + (i+1)*64] = pose.tobytes()
            buf[inverse + i*64:inverse + (i+1)*64] = np.linalg.inv(pose).tobytes()

        original = bytes(buf)
        from vehicle_fit import fit_leaf_scales
        factors = {name: .2 if i < 2 else .17 for i,name in enumerate(names[1:])}
        fitted = fit_leaf_scales(original, factors)
        for i,name in enumerate(names[1:], 1):
            def matrix(buf, start):
                return np.frombuffer(buf, "<f4", 16, start+i*64).reshape(4,4)
            before, after = matrix(original,local), matrix(fitted,local)
            np.testing.assert_array_equal(before[3], after[3])
            self.assertAlmostEqual(np.linalg.norm(after[0,:3]), factors[name])
            # A separate attachment follows the scaled socket, but a model-space
            # wheel with its inverse bind must still roll at its authored radius.
            turn = np.eye(4)
            turn[1:3,1:3] = [[0,1],[-1,0]]
            np.testing.assert_allclose(matrix(original,inverse) @ turn @ before,
                                       matrix(fitted,inverse) @ turn @ after, atol=1e-6)
        corrected = orient_right_wheels(original)
        self.assertEqual(corrected, orient_right_wheels(corrected))
        for i, corner in enumerate(CORNERS, 1):
            at = bones + i*80
            self.assertEqual(original[at:at+32], corrected[at:at+32])
            self.assertEqual(struct.unpack_from("<3f", corrected, at+32),
                             (-1, 1, -1) if corner in ("rf", "rr") else (1, 1, 1))
            for offset in (local, inverse):
                matrix = np.frombuffer(corrected, "<f4", 16, offset + i*64).reshape(4,4)
                self.assertAlmostEqual(np.linalg.det(matrix[:3,:3]), 1)
            self.assertEqual(original[local+i*64+48:local+i*64+64],
                             corrected[local+i*64+48:local+i*64+64])
        def pose(offset):
            return np.frombuffer(corrected, "<f4", count*16, offset).reshape(count,4,4)[:,:,:3]
        verify_pose(parents, pose(local), pose(inverse))

    def test_parent_reflection_shared_mesh_and_independent_wheels(self):
        # Left and front-right share a single asymmetric face. The right front
        # is reflected by its parent; the rear right is independently authored.
        blob = bytearray()
        doc = dict(nodes=[], meshes=[], materials=[{},{}], bufferViews=[], accessors=[])

        def accessor(values, shape):
            data = np.asarray(values, dtype="<f4").tobytes()
            i = len(doc["accessors"])
            doc["bufferViews"].append(dict(buffer=0, byteOffset=len(blob), byteLength=len(data)))
            doc["accessors"].append(dict(bufferView=i, componentType=5126,
                                         count=len(values), type=shape))
            blob.extend(data)
            return i

        def mesh(vertices, normal, material):
            attrs = dict(POSITION=accessor(vertices,"VEC3"),
                         NORMAL=accessor([normal]*3,"VEC3"),
                         TEXCOORD_0=accessor([(0,0),(1,0),(0,1)],"VEC2"))
            doc["meshes"].append(dict(primitives=[dict(attributes=attrs, material=material)]))

        mesh([(.1,0,0),(.1,.4,0),(.1,0,.4)], (1,0,0), 0)
        mesh([(.2,0,0),(.2,.6,0),(.2,0,.6)], (1,0,0), 1)
        mesh([(-.2,0,0),(-.2,0,.6),(-.2,.6,0)], (-1,0,0), 1)
        entries = [(1,-2,0),(-1,-2,0),(1,2,1),(-1,2,2)]
        cfg = dict(wheels={}, orientation=[0,0,0,1], wheel_source="imported")
        ref = dict(wheel_mounts=[], drawable=dict(skeleton=[]))
        roots = []
        for i, (corner,(x,z,source)) in enumerate(zip(CORNERS,entries)):
            cfg["wheels"][corner] = dict(node=corner, point=[0,0,0])
            ref["wheel_mounts"].append(dict(bone="wheel_"+corner, centre=[x,-z,0]))
            ref["drawable"]["skeleton"].append(dict(name="wheel_"+corner,index=i))
            child = len(doc["nodes"])
            doc["nodes"].append(dict(name=corner,mesh=source))
            roots.append(len(doc["nodes"]))
            doc["nodes"].append(dict(children=[child], translation=[x,0,z],
                                     scale=[-1,1,1] if corner=="rf" else [1,1,1]))
        doc["scenes"] = [dict(nodes=roots)]
        for grid in (0,.025,.08):
            batches = list(parts(doc,blob,cfg,ref,grid))
            self.assertEqual(len(batches),4)
            self.assertEqual([batch[4:] for batch in batches], [(0,0),(1,0),(2,1),(3,1)])
            for i,(pts,ns,uv,ix,_,_) in enumerate(batches):
                normal = np.cross(np.subtract(pts[ix[1]],pts[ix[0]]),
                                  np.subtract(pts[ix[2]],pts[ix[0]]))
                self.assertGreater(np.dot(normal,ns[ix[0]]),0)
                self.assertEqual(np.sign(ns[0][0]), 1 if i in (0,2) else -1)
                self.assertEqual(np.sign(pts[0][0]), np.sign(ns[0][0]))
                for frame in tangents(pts,ns,uv["TEXCOORD_0"],ix):
                    self.assertAlmostEqual(np.dot(frame[:3],ns[0]),0)
                    self.assertEqual(frame[3], -1 if i==1 else 1)
        # Fit a shorter wheelbase without making the circular wheels oval.
        for mount in ref["wheel_mounts"]:
            mount["centre"][1] *= .75
        for pts,_,_,_,i,_ in parts(doc,blob,cfg,ref,0):
            self.assertAlmostEqual(np.ptp(np.array(pts)[:,1]), np.ptp(np.array(pts)[:,2]))
            self.assertAlmostEqual(pts[0][1], ref["wheel_mounts"][i]["centre"][1])
        cfg["wheel_source"] = "native"
        self.assertEqual(list(parts(doc,blob,cfg,ref,0)),[])

    def test_front_right_cannot_truncate_or_keep_template_owner(self):
        from native_preflight import check_wheel_owner
        from native_palette import section_masks, validate_section_masks, MASK_STRIDE
        joints = [223, 258]
        masks = section_masks(joints, 295, 0x31, root_joints=joints)
        self.assertEqual(masks[MASK_STRIDE], 1)
        self.assertEqual(masks[MASK_STRIDE+32], 4)
        with self.assertRaises(ValueError):
            validate_section_masks(section_masks(joints,295,0x31),joints,295,0x31,root_joints=joints)
        correct = np.array([0x8102], dtype="<u8")
        check_wheel_owner(258,2,57,correct)
        with self.assertRaises(ValueError):
            check_wheel_owner(258,1,62,correct)
        for bad in [0x8002,0x5987454f6e7900b0]:
            with self.assertRaises(ValueError):
                check_wheel_owner(258,2,57,np.array([0x8102,bad],dtype="<u8"))

    def test_local_wheel_sections_across_native_tiers(self):
        import os
        from pathlib import Path
        from unittest.mock import patch
        from complex_drawable import DrawableWriter
        from donor_deformation import rigid_samples
        from native_preflight import inspect_fragment
        from reference_data import extract
        from reference_fragment import ReferenceFragment
        from resource_packer import ResourcePacker
        from vehicle_glass import is_glass
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not directory:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR to run native wheel readback")
        def reference(name):
            path = Path(directory) / name
            return path, extract(path)
        for suffix in ("_hi","_mid",""):
            path, ref = reference("phoenix"+suffix+".zft")
            fragment = ReferenceFragment(path)
            writer = DrawableWriter(fragment, 0)
            slot = next(i for i in range(100) if not is_glass(fragment.v, fragment.group, i))
            bones = {b["name"]: b for b in ref["drawable"]["skeleton"]}
            items = []
            for key in ("wheel_","caliper_"):
                for corner in CORNERS:
                    b = bones[key+corner]
                    x,y,z = b["pivot"]
                    pts = [(x,y,z),(x,y+.2,z),(x,y,z+.2)]
                    items.append((pts,[(1,0,0)]*3,{"TEXCOORD_0":[(0,0),(1,0),(0,1)]},
                                  [0,1,2],b["index"],slot))
            with patch("reference_data.reference",side_effect=reference), patch("complex_drawable.parts",return_value=items):
                writer.replace({},b"",{"wheel_source":"imported"},ref,0)
            for lod in range(4):
                if not struct.unpack_from("<Q",fragment.v,fragment.draw+80+8*lod)[0]:
                    continue
                for item,(ids,pts,values) in zip(items,rigid_samples(fragment,lod),strict=True):
                    self.assertTrue((ids==item[4]).all())
                    self.assertTrue(((values & 0xffff)==(0x8000 | item[4])).all())
                    np.testing.assert_allclose(pts,item[0],atol=1e-4)
            raw = ResourcePacker.stored_vehicle_fragment(fragment.v,fragment.p)
            inspect_fragment(raw,wheel_source="imported",components={"rims","calipers"})
            inspect_fragment(raw,meshlet_revision=0)  # Legacy package, correct GPU data.
            # Flip only the shader's independent joint stride flag. The
            # declaration, ownership records and section masks remain valid.
            model = fragment.ptr(fragment.ptr(fragment.ptr(fragment.draw+80)))
            geom = fragment.ptr(fragment.ptr(model+8)+8)
            ib = fragment.ptr(fragment.ptr(geom+64))
            offset = struct.unpack_from("<Q",fragment.v,ib+24)[0]-0x60000000
            fragment.p[offset+2] ^= 2
            broken = ResourcePacker.stored_vehicle_fragment(fragment.v,fragment.p)
            with self.assertRaisesRegex(ValueError,"Meshlet joint stride"):
                inspect_fragment(broken,meshlet_revision=1)
            with self.assertRaisesRegex(ValueError,"Compile & Install"):
                inspect_fragment(broken,meshlet_revision=0)
