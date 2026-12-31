import os
from pathlib import Path
import struct
import unittest

import numpy as np

import articulation as art
from deformation_lattice import Lattice
from donor_profiles import PINS
from physics_pose import _array, _box_cage, _physical_parts, sync
from reference_data import extract
from reference_fragment import ReferenceFragment
from vehicle_glass import fit_record, read_windows, verify_glass_fit


class Motion(unittest.TestCase):
    def test_exact_owner_and_nested_trim(self):
        for name, role in (("Kit.Rear-Left-Door", "door_left_rear"),
                           ("FrontLeftDoor", "door_left"), ("DoorRight", "door_right"),
                           ("RearRightWindow", "window_rr"), ("DoorLR", "door_left_rear"),
                           ("door_pside_r__vf_23", "door_right_rear"),
                           ("Front Bumper Inner", "front_bumper"),
                           ("Tailgate", "trunk"), ("Body_Trunk_Door_Inner", "trunk"),
                           ("door_dside_f_handle", "door_left"), ("window_lr", "window_lr")):
            self.assertEqual(art.role_name(name), role)
        for name in ("red", "door", "glass", "roof_fabric", "hood_ornament", "doorlight_rf"):
            self.assertIsNone(art.role_name(name))

    def test_tree_preserves_inner_card_and_does_not_render_collision_helpers(self):
        nodes = [
            {"name": "Body", "children": [1, 5]},
            {"name": "front_left_door", "children": [2, 3]},
            {"name": "card", "mesh": 0},
            {"name": "window_lf", "children": [4]},
            {"name": "seal", "mesh": 1},
            {"name": "contact", "mesh": 2}]
        doc = {"nodes": nodes, "scenes": [{"nodes": [0]}]}
        cfg = {"orientation": [0, 0, 0, 1]}
        def parse(options):
            return art._source_nodes(doc, cfg, np.eye(4).tolist(), options)[:2]
        body, helpers = parse({"colliders": {"door_left": "contact"}})
        self.assertEqual(body[2], (("door_left", 1), ("door_left", 1)))
        self.assertEqual(body[4], (("window_lf", 3), ("door_left", 1)))
        self.assertEqual(helpers, {5: "door_left"})
        self.assertNotIn(5, body)
        self.assertNotIn(2, parse({"parts": {"door_left": ""}})[0])
        self.assertEqual(parse({"mode": "manual"})[0], {})
        manual = parse({"mode": "manual", "parts": {"hood": "Body"}})[0]
        self.assertEqual(manual[2][0], ("hood", 0))
        with self.assertRaisesRegex(ValueError, "both"):
            parse({"parts": {"hood": "Body"}, "colliders": {"hood": "Body"}})
        with self.assertRaisesRegex(ValueError, "present"):
            parse({"parts": {"hood": "Removed"}})
        nodes[2]["name"] = "Body"
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            parse({"parts": {"hood": "Body"}})

    def test_source_pivot_and_ambiguous_side(self):
        box = np.array([[-.9, -.6, 0], [-.6, .6, .65]])
        origin = np.array([-.65, .5, .45])
        native = np.array([-.7, .8, .45])
        pose, reason = art._hinge("door_left", box, origin, native)
        np.testing.assert_array_equal(pose, origin)
        self.assertIsNone(art._hinge("door_right", box, origin, native)[0])
        self.assertEqual(art._hinge("door_left", box, np.zeros(3), native)[0][1], .6)
        with self.assertRaises(ValueError):
            art._manual("hood", np.array([0., 2., 2.]), box)
        for option in ({"mode": "guess"}, {"parts": {"steering": "guide"}},
                       {"pivots": {"hood": [0, 1, float("nan")]}},
                       {"colliders": {"trunk": ""}}, {"parts": []}, {"extra": True}):
            with self.assertRaises(ValueError):
                art.options({"articulation": option})

    def test_bounds_and_ownership_from_source_bone(self):
        mat = np.eye(4)
        mat[:3, 3] = [-.52, -.1, .6]
        node = {"extras": {"sourceJoint": 5, "bindMatrix": mat[:3].tolist()}}
        contact = {"boneTag": 5, "type": "Geometry", "minimum": [-.1, -.45, -.2],
                   "maximum": [.1, .45, .2]}
        got = art._source_hull(node, np.eye(4), [contact])
        np.testing.assert_allclose(got.mean(0), mat[:3, 3])
        self.assertIsNone(art._source_hull(node, np.eye(4), [contact, contact]))
        self.assertIsNone(art._source_hull(node, np.eye(4), [dict(contact, boneTag=4)]))
        with self.assertRaisesRegex(ValueError, "overlap"):
            art._collision_target("hood", got, None, {"hood": got+5}, got)
        self.assertIn("Source", art._collision_target("hood", got, got, {}, got)[1])

    def test_end_contact_uses_outer_skin_and_preserves_explicit_guide(self):
        for sign, role in [(1, "front_bumper"), (-1, "rear_bumper")]:
            raw = np.array([[-.8, 1.65, -.3], [.85, 1.95, .25]]) * [1, sign, 1]
            skin = np.array([[-.95, 1.55, -.35], [.95, 2.3, .28]]) * [1, sign, 1]
            hull, visual = art._bounds(raw), art._bounds(skin)
            got, reason = art._collision_target(role, visual, hull, {}, visual)
            expected = hull.copy()
            expected[int(sign > 0), 1] = 2.3 * sign
            np.testing.assert_array_equal(got, expected)
            self.assertIn("outer skin", reason)
            guide, _ = art._collision_target(role, visual, hull, {role: hull}, visual)
            np.testing.assert_array_equal(guide, art._bounds(raw))

    def test_front_luggage_and_rear_engine_keep_complete_motion_trees(self):
        visible = np.array([[-1., 2., 0.], [1., 7., 1.]])
        front = {(1, 0): (1, np.array([[-.8, 5., .4], [.8, 6.9, .8]])),
                 (2, 0): (1, np.array([[0., 4.45, .2], [0., 5., .7]]))}
        rear = {(3, 0): (3, np.array([[-.7, 2., .55], [.7, 3.8, .9]]))}
        for parts in (dict(trunk=front), dict(hood=rear), dict(trunk=front, hood=rear)):
            art._locate_lids(parts, visible, {}, {})
            for role, record in parts.items():
                self.assertIs(record, front if role == "hood" else rear)
        for settings, assigned in (({"parts": {"hood": ""}}, {}), ({"mode": "manual"}, {}),
                                   ({"pivots": {"trunk": [0,5,0]}}, {}), ({}, {(1,0): "trunk"})):
            parts = dict(trunk=front)
            art._locate_lids(parts, visible, settings, assigned)
            self.assertIs(parts["trunk"], front)
        for second in (front, {(4, 0): (4, visible)}):
            parts = dict(trunk=front, hood=second)
            art._locate_lids(parts, visible, {}, {})
            self.assertIs(parts["trunk"], front)
            self.assertIs(parts["hood"], second)

    def test_bumper_excludes_body_sized_descendant(self):
        body = np.array([[-1., -2., 0.], [1., 2., 1.]])
        parts = {(1, 0): (1, np.array([[-1., 1.65, 0.], [1., 2., .45]])),
                 (2, 1): (1, body)}
        warnings = []
        self.assertEqual(set(art._panel_subset(parts, "front_bumper", body, False, warnings)), {(1, 0)})
        self.assertTrue(warnings)
        self.assertEqual(len(art._panel_subset(parts, "front_bumper", body, True, warnings)), 2)

    def test_both_pane_sides_and_rear_preserve_map_bytes(self):
        for sign in (-1, 1):
            original = np.eye(4, dtype="<f4")
            original[0, 0] = sign
            original[3, 3] = -47.
            record = original.tobytes()+b"CWGV...."+struct.pack("<HH", 44, 13)+bytes(range(90))
            xyz = np.array([[.4, -1.6, .2], [1., -1.6, .2], [.4, -1.3, .64], [1., -1.3, .64]])
            fitted = fit_record(record, xyz)
            self.assertEqual(fitted[64:], record[64:])
            matrix = np.frombuffer(fitted, "<f4", 16).reshape(4, 4)
            np.testing.assert_array_equal(original[:, 3], matrix[:, 3])
            self.assertEqual(np.sign(matrix[0, 0]), sign)
            verify_glass_fit(fitted, xyz)
            with self.assertRaisesRegex(ValueError, "pane"):
                verify_glass_fit(fitted, xyz+.03)
            with self.assertRaises(ValueError):
                fit_record(record, np.zeros((3, 3)))

    def test_recover_lattice_orientation_on_a_tall_gate(self):
        order = np.arange(8)[:, None]
        points = ((order >> [1, 2, 0]) & 1)*np.array([.8, -.6, .16])
        target = np.array([[-.75, -2., .2], [.75, -1.4, 1.32]])
        result = _box_cage(points, np.arange(8)[None, :], target)
        np.testing.assert_allclose(result.min(0), target[0])
        np.testing.assert_allclose(result.max(0), target[1])
        self.assertGreater(result[0, 1], result[4, 1])
        self.assertIsNone(_box_cage(points, np.repeat(np.arange(8)[None, :], 2, axis=0), target))


class DirectMotion(unittest.TestCase):
    def setUp(self):
        names = [("chassis", 0), ("wheel_lf", 1.2), ("wheel_lr", -1.2), ("boot", -1.9),
                 ("bonnet", .9), ("bonnet_mesh", 1.4), ("door_dside_r", -.45)]
        self.bones = [dict(name=n,index=i,parent=4 if i==5 else 0,pivot=[0,y,0])
                      for i,(n,y) in enumerate(names)]
        self.groups = {n:dict(parent="chassis",children=[i]) for i,(n,_) in enumerate(names)
                       if i in (3,4,6)}

    def test_owned_direct_and_indirect_panels(self):
        links = art.panel_links(self.bones,self.groups,owners={3,5,6})
        self.assertEqual(links,dict(hood=("bonnet_mesh","bonnet"),trunk=("boot","boot"),
                                   door_left_rear=("door_dside_r","door_dside_r")))
        single = art.panel_links(self.bones,self.groups,owners={5})
        self.assertEqual(single,dict(hood=("bonnet_mesh","bonnet")))
        self.groups["boot"]["children"].append(9)
        self.groups["door_dside_r"]["parent"]="interior"
        self.assertEqual(art.panel_links(self.bones,self.groups),single)

    def test_single_lid_uses_axles(self):
        del self.groups["bonnet"]
        del self.groups["door_dside_r"]
        self.bones[3]["pivot"][1] = 1.3
        self.assertEqual(art.panel_links(self.bones,self.groups),{"hood":("boot","boot")})
        from copy import deepcopy
        original = deepcopy(self.bones)
        self.bones[3]["pivot"][1] = 0
        self.assertFalse(art.panel_links(self.bones,self.groups))
        fitted = art.verify_links(self.bones,self.groups,{"hood":"boot"},bind=original)
        self.assertEqual(fitted["boot"]["pivot"][1],0)
        with self.assertRaises(ValueError):
            art.verify_links(self.bones,self.groups,{"trunk":"boot"},bind=original)


@unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"), "local native vehicle references")
class NativeMotion(unittest.TestCase):
    def test_native_capabilities_and_contacts(self):
        folder = Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        for donor in PINS:
            path = folder / (donor+".zft")
            if not path.exists():
                continue
            with self.subTest(donor=donor):
                f = ReferenceFragment(path)
                bones = extract(path)["drawable"]["skeleton"]
                grid = Lattice.read(f)
                root, envelope, frames, shapes, groups = _physical_parts(f, bones)
                links = art.panel_links(bones, groups)
                self.assertEqual(bool("door_left_rear" in links), bool("door_dside_r" in groups))
                self.assertTrue({"door_left", "door_right", "hood", "trunk"}.issubset(links))
                table = art.verify_links(bones, groups, {key: link[0] for key, link in links.items()})
                self.assertGreater(table[links["hood"][1]]["pivot"][1], table[links["trunk"][1]]["pivot"][1])
                hwgv = read_windows(f.v)
                windows = art.window_links(f, bones)
                self.assertEqual(set(hwgv), set(windows))
                self.assertIn("windscreen_r", windows.values())
                self.assertEqual(len(set(windows.values())), len(windows))
                body = envelope.copy()
                body[:, 1] *= .94
                rig = art.Rig(targets={"chassis": body})
                art._fit_ends(f, rig, table, links, body, {})
                rig.apply(f, bones)
                before = bytes(f.v)
                updated, report = sync(f, bones, grid, targets=rig.targets)
                self.assertGreater(report["translatedSpringSets"], 0)
                self.assertIn("chassis_dummy", report["hullsFitted"])
                # Only rigid translations of spring sets, leave masses and constraints intact.
                for i in updated.changed:
                    block = grid.blocks[i]
                    if block[8] == 65535:
                        continue
                    rec = f.ptr(f.ptr(0xa0)+0xf0)+int(block[8])*360
                    count = struct.unpack_from("<H", f.v, rec+8)[0]
                    old = np.frombuffer(before, "<f4", count*4, f.ptr(rec)).reshape(-1,4)
                    new = _array(f, f.ptr(rec), old.shape)
                    joint = bones[block[6]]
                    dist = updated.points[block[3]] - grid.points[block[3]]
                    np.testing.assert_array_equal(new[:, 3], old[:, 3])
                    np.testing.assert_allclose(new[:, :3], old[:, :3]+dist, atol=1.e-6, rtol=0)
                    self.assertTrue(joint["name"].startswith("bumper"))


if __name__ == "__main__":
    unittest.main()
