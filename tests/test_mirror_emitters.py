"""Synthetic mirror repeaters. No car names, installation, reference game or donor assets."""
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from articulation import Rig, _source_nodes
from automotive import plan
from complex_drawable import parts
from gta5_records import Resource, streams
from lamp_preview import detect as preview, editable_lamps, source_key, surface_roles
from light_assignments import analyze_emitters, fingerprint
from scene_output import SceneOutput
from signal_lamps import requirements, surfaces
from test_open_vehicle import Record
from vehicle_lighting import bindings, joint_name
from vehicle_scene import IDENTITY


LEFT, RIGHT = "3:0:0", "6:0:0"
AMBER = (255, 158, 16, 255)
WHITE = (255, 255, 255, 255)
QUAD = ((0, 0), (1, 0), (1, 1), (0, 1))


def stream(edition, channel, normal):
    # Read a real vertex declaration in each layout before the common GLB step.
    r = Record()
    vb, ib, layout, start = 128, 256, 384, 1024
    r.ref(24, vb)
    r.ref(56, ib)
    stride = 36
    if edition == "Enhanced":
        r.put(vb+8, "IH", 4, stride)
        r.ref(vb+24, start)
        r.ref(vb+56, layout)
        for semantic, offset, fmt in ((0, 0, 6), (4, 12, 6), (24, 24, 28), (28, 28, 16)):
            r.put(layout+260+semantic, "B", fmt)
            r.put(layout+4*semantic, "I", offset)
        r.put(ib+8, "IH", 6, 2)
        r.ref(ib+24, 2048)
        version = 171
    elif edition == "Legacy":
        r.put(vb+8, "H", stride)
        r.put(vb+24, "I", 4)
        r.ref(vb+32, start)
        r.ref(vb+48, layout)
        r.put(layout, "I4xQ", 1 | 1<<3 | 1<<4 | 1<<6, 6 | 6<<12 | 9<<16 | 5<<24)
        r.put(ib+8, "I", 6)
        r.ref(ib+16, 2048)
        version = 162
    else:
        raise ValueError(edition)
    for i, (y, z) in enumerate(QUAD):
        r.put(start+stride*i, "6f4B2f", 0., .018*y, .14*z, *normal,
              255, 255, 255, channel, .12+.21*z, .2+.6*y)
    r.put(2048, "6H", 0, 1, 2, 0, 2, 3)
    return streams(Resource(r.resource(version), (162, 171)), 0)


def fixture(*, edition=None, colour=AMBER, front=False, channels=(0, 0), normal=(1, 0, 0), shared=False):
    g = SceneOutput()
    doc = g.doc
    doc["scenes"][0]["nodes"] = [0]
    doc["nodes"] = [dict(mesh=0, children=[1, 4])]
    body = g.accessor([(-1., 0., -2.), (1., 0., 2.), (0., 1.6, 0.)], "VEC3")
    doc["meshes"].append(dict(primitives=[dict(attributes=dict(POSITION=body), material=0)]))
    atlas = Image.new("RGBA", (64, 32), (41, 12, 245, 255))
    atlas.paste(colour, (0, 0, 32, 32))
    buf = BytesIO()
    atlas.save(buf, "PNG")
    doc["images"].append(dict(bufferView=g.view(buf.getvalue()), mimeType="image/png"))
    doc["textures"].append(dict(source=0))
    mat = dict(emissiveFactor=[1., 1., 1.], emissiveTexture=dict(index=0))
    if edition:
        doc["extras"] = dict(sourceModel="fixture", sourceLightingVersion=1)
        mat["extras"] = dict(sourceShader="vehicle_lightsemissive")
    else:
        doc["asset"]["generator"] = "independent glTF"
    doc["materials"] = [dict(name="shell"), mat]
    for i, name in enumerate(("door_dside_f", "door_pside_f")):
        sign = 2*i - 1
        if edition:
            data, ix = stream(edition, channels[i], normal)
        else:
            data = dict(Position=[(0., .018*y, .14*z) for y, z in QUAD],
                        Normal=[normal]*4, TexCoord0=[(.12+.21*z, .2+.6*y) for y, z in QUAD])
            ix = [0, 1, 2, 0, 2, 3]
        if shared:
            # One primitive also carries the real front indicator on its own island.
            extra = dict(Position=[(-.3, -.35, -1.4), (-.2, -.35, -1.4), (-.3, -.3, -1.4)],
                         Normal=[(0., 0., -1.)]*3, Colour0=[(255, 255, 255, 5+i)]*3,
                         TexCoord0=[(.1, .2), (.3, .2), (.1, .6)])
            data = {k: np.vstack([v, extra[k]]) for k, v in data.items()}
            ix = np.vstack([ix, [4, 5, 6]])
        attrs = dict(POSITION=g.accessor(data["Position"], "VEC3"),
                     NORMAL=g.accessor(data["Normal"], "VEC3"),
                     TEXCOORD_0=g.accessor(data["TexCoord0"], "VEC2"))
        attrs["TEXCOORD_1"] = g.accessor(np.asarray(data["TexCoord0"])+[.5, 0.], "VEC2")
        if edition:
            attrs["_GTA5_COLOUR0"] = g.accessor(data["Colour0"], "VEC4")
        prim = dict(attributes=attrs, material=1, indices=g.accessor(ix, "SCALAR", True))
        doc["meshes"].append(dict(primitives=[prim]))
        k = len(doc["nodes"])
        # Both authored normals point along +X. Only the hierarchy sends the left one outward.
        doc["nodes"].extend([dict(name=name, children=[k+1], scale=[sign, 1., 1.]),
                             dict(children=[k+2], translation=[.98, 1., -.48]),
                             dict(mesh=i+1)])
    if front:
        doc["materials"].append(dict(mat, name="indicator"))
        for sign in (-1, 1):
            points = [(.7*sign, .5, -1.9), (.8*sign, .5, -1.9), (.8*sign, .6, -1.9)]
            attrs = dict(POSITION=g.accessor(points, "VEC3"),
                         TEXCOORD_0=g.accessor([(.1, .2), (.3, .2), (.3, .8)], "VEC2"))
            doc["nodes"][0]["children"].append(len(doc["nodes"]))
            doc["nodes"].append(dict(mesh=len(doc["meshes"])))
            doc["meshes"].append(dict(primitives=[dict(attributes=attrs, material=2)]))
    return doc, g.blob, dict(orientation=[0, 0, 0, 1], wheels={}), plan(doc)


def inferred(data):
    return {key: lamp for key, lamp in data["all_emitters"].items() if lamp.get("mirrorIndicator")}


def scan(asset):
    return analyze_emitters(None, *asset)


def host(asset):
    doc, data, cfg, rows = asset
    return SimpleNamespace(doc=doc, data=data, p=dict(config=cfg, source="fixture.glb"),
                           view=SimpleNamespace(rows=rows))


class MirrorEmitters(unittest.TestCase):
    def test_outward_unnamed_door_pair_is_not_a_new_channel(self):
        for edition in ("Legacy", "Enhanced", None):
            with self.subTest(edition=edition):
                asset = fixture(edition=edition)
                doc, blob, cfg, rows = asset
                original = deepcopy(doc), bytes(blob), deepcopy(cfg), deepcopy(rows)
                data = scan(asset)
                pair = inferred(data)
                self.assertEqual(set(pair), {LEFT, RIGHT})
                for key, side, sign in ((LEFT, "left", -1), (RIGHT, "right", 1)):
                    lamp = pair[key]
                    self.assertEqual((lamp["role"], lamp["side"], lamp["confidence"]), ("side", side, "high"))
                    self.assertEqual(lamp["label"], "")
                    self.assertIsNone(lamp.get("sourceChannel"))
                    self.assertNotIn("projectionAssembly", lamp)
                    self.assertEqual(set(data["regions"][key]), set(range(4)))
                    np.testing.assert_allclose(lamp["position"], [.98*sign, 1.009, -.41])
                panels = {"door_left": {(3, 0)}, "door_right": {(6, 0)}}
                wanted = requirements(doc, cfg, rows, data, panels)
                self.assertCountEqual([(e["part"], e["name"]) for e in wanted],
                                      [("door_left", "indicator_lm"), ("door_right", "indicator_rm")])
                self.assertEqual((doc, bytes(blob), cfg, rows), original)

    def test_named_mirror_turn_signals_use_the_same_geometry_proof(self):
        for edition in (None, "Legacy", "Enhanced"):
            asset = fixture(edition=edition, colour=(222,222,222,255))
            doc=asset[0]
            for i in (2,5):
                doc["nodes"][i]["name"]="Mirror Turn Signal"
            self.assertEqual(set(inferred(scan(asset))), {LEFT,RIGHT})
            doc["nodes"][2]["name"]="Puddle Turn Signal"
            self.assertFalse(inferred(scan(asset)))
            doc["nodes"][2]["name"]="Mirror Turn Signal"
            doc["nodes"][2]["translation"][0]=.4
            self.assertFalse(inferred(scan(asset)))

    def test_islands_on_a_common_primitive_keep_their_own_source_evidence(self):
        for edition in ("Legacy", "Enhanced"):
            with self.subTest(edition=edition):
                data = scan(fixture(edition=edition, shared=True))
                self.assertEqual(set(inferred(data)), {LEFT, RIGHT})
                for k, channel in zip((LEFT, RIGHT), (5, 6)):
                    other = k[:-1]+"4"
                    self.assertEqual(set(data["regions"][k]), set(range(4)))
                    self.assertEqual(set(data["regions"][other]), {4, 5, 6})
                    self.assertEqual(data["all_emitters"][other]["sourceChannel"], channel)
                    self.assertEqual(data["all_emitters"][other]["role"], "indicator")
                    self.assertNotIn("mirrorIndicator", data["all_emitters"][other])

    def test_matched_door_contacts_retain_both_ribbons_and_their_uvs_at_all_lods(self):
        doc, blob, cfg, rows = asset = fixture(edition="Enhanced")
        data = scan(asset)
        layout = (("chassis", None), ("door_dside_f", 0), ("door_pside_f", 0),
                  ("indicator_lm", 1), ("indicator_rm", 2))
        bones = [dict(name=name, index=i, parent=parent, pivot=[0., 0., 0.])
                 for i, (name, parent) in enumerate(layout)]
        rig = Rig(selected={(3, 0): "door_left", (6, 0): "door_right"},
                  joints=dict(door_left="door_dside_f", door_right="door_pside_f"))
        anchors = bindings(data["lamps"], rows, bones, data["regions"])
        slots = {}
        app = dict(automotive=list(rows), materials=list(doc["materials"]))
        owners, decisions = surfaces(doc, cfg, app, data["all_emitters"], data["regions"], anchors,
                                     data["rear"], data["manual"], slots, bones, rig)
        for key in (LEFT, RIGHT):
            self.assertEqual(decisions[key]["mode"], "switch")
            self.assertIsNone(decisions[key]["channel"])
            slot = decisions[key]["slot"]
            self.assertEqual(app["materials"][slot]["emissiveTexture"], dict(index=0))
        ref = dict(drawable=dict(skeleton=bones), wheel_mounts=[])
        matrices = _source_nodes(doc, cfg, IDENTITY, {})[2]
        instances = [(node, matrices[node], None) for node in (3, 6)]
        with patch("complex_drawable.scene_instances", return_value=instances):
            for grid in (0., .025, .08):
                with self.subTest(grid=grid):
                    sections = list(parts(doc, blob, dict(cfg, wheel_source="native"), ref, grid,
                                          owners, slots, rig=rig))
                    self.assertCountEqual([row[4] for row in sections], [3, 4])
                    for row in sections:
                        self.assertEqual(len(row[3]), 6)
                        self.assertEqual(set(row[3]), set(range(4)))
                        self.assertEqual(row[-1], decisions[LEFT if row[4] == 3 else RIGHT]["slot"])
                        expected = sorted((.12+.21*z, .2+.6*y) for y, z in QUAD)
                        np.testing.assert_allclose(sorted(row[2]["TEXCOORD_0"]), expected)

    def test_only_the_emissive_uv_region_counts_after_transform(self):
        asset = fixture()
        doc = asset[0]
        ref = doc["materials"][1]["emissiveTexture"]
        # UV0 hits amber. UV1 hits saturated purple. Neither colour covers the entire atlas.
        ref["texCoord"] = 1
        self.assertFalse(inferred(scan(asset)))
        ref["extensions"] = dict(KHR_texture_transform=dict(offset=[-.5, 0.]))
        self.assertEqual(set(inferred(scan(asset))), {LEFT, RIGHT})

    def test_neutral_strip_requires_two_front_indicators_using_the_same_atlas(self):
        self.assertFalse(inferred(scan(fixture(colour=WHITE))))
        asset = fixture(front=True, colour=WHITE)
        doc = asset[0]
        data = scan(asset)
        self.assertEqual(set(inferred(data)), {LEFT, RIGHT})
        self.assertCountEqual([joint_name(v) for v in data["lamps"].values()],
                              ["indicator_lf", "indicator_rf", "indicator_lm", "indicator_rm"])
        doc["textures"].append(dict(source=0))
        doc["materials"][2]["emissiveTexture"] = dict(index=1)
        self.assertFalse(inferred(scan(asset)))
        doc["materials"][2]["emissiveTexture"] = dict(index=0)
        doc["nodes"][0]["children"].pop()
        self.assertFalse(inferred(scan(asset)))

    def test_dark_transparent_or_creative_colours_remain_authored(self):
        for colour in ((0, 0, 0, 255), (251, 172, 20, 0), (242, 22, 111, 255),
                       (12, 210, 230, 255), (255, 0, 0, 255)):
            with self.subTest(colour=colour):
                self.assertFalse(inferred(scan(fixture(colour=colour, front=True))))
        asset = fixture()
        mat = asset[0]["materials"][1]
        mat["emissiveFactor"] = [0., .6, 1.]
        self.assertFalse(inferred(scan(asset)))
        mat["emissiveFactor"] = [1., 1., 1.]
        mat["extensions"] = dict(KHR_materials_emissive_strength=dict(emissiveStrength=0))
        self.assertFalse(inferred(scan(asset)))

    def test_courtesy_cabin_and_warning_lights_do_not_become_repeaters(self):
        for label in ("Courtesy", "Approach", "Puddle", "Interior", "CabinLamp", "Dome Light",
                      "Glovebox", "Floor lamp", "Blind Spot", "Marker", "Parking", "Welcome"):
            with self.subTest(ancestor=label):
                asset = fixture()
                asset[0]["nodes"][2]["name"] = label
                self.assertFalse(inferred(scan(asset)))
        asset = fixture()
        for i in (2, 5):
            asset[0]["nodes"][i]["translation"][0] = .57
        self.assertFalse(inferred(scan(asset)))

    def test_normals_in_door_space_must_face_out_or_forward(self):
        self.assertEqual(set(inferred(scan(fixture(normal=(0, 0, -1))))), {LEFT, RIGHT})
        for normal in ((-1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, 1)):
            with self.subTest(normal=normal):
                self.assertFalse(inferred(scan(fixture(normal=normal))))
        asset = fixture()
        del asset[0]["meshes"][1]["primitives"][0]["attributes"]["NORMAL"]
        self.assertFalse(inferred(scan(asset)))

    def test_incomplete_duplicate_and_wrongly_owned_pairs_stay_out(self):
        for changed in ("single", "duplicate", "asymmetry", "wrong", "rear", "unowned", "punctual"):
            with self.subTest(changed=changed):
                asset = fixture()
                nodes = asset[0]["nodes"]
                if changed == "single":
                    nodes[0]["children"].pop()
                elif changed == "duplicate":
                    nodes[2]["children"].append(len(nodes))
                    nodes.append(dict(mesh=1))
                elif changed == "asymmetry":
                    nodes[5]["translation"][1] -= .16
                elif changed == "wrong":
                    nodes[1]["name"] = "door_pside_f"
                elif changed == "rear":
                    nodes[1]["name"] = "door_dside_r"
                elif changed == "unowned":
                    del nodes[4]["name"]
                else:
                    nodes[6]["extensions"] = dict(KHR_lights_punctual=dict(light=0))
                self.assertFalse(inferred(scan(asset)))

    def test_switch_bytes_win_even_on_otherwise_identical_amber_strips(self):
        for edition in ("Legacy", "Enhanced"):
            for channels in ((5, 6), (3, 0), (0, 14), (0, 97)):
                with self.subTest(edition=edition, channels=channels):
                    data = scan(fixture(edition=edition, channels=channels))
                    self.assertFalse(inferred(data))
                    for key, value in zip((LEFT, RIGHT), channels):
                        if value in (3, 5, 6, 14):
                            self.assertEqual(data["all_emitters"][key]["sourceChannel"], value)

    def test_material_and_manual_overrides_are_authoritative(self):
        for change in ("material", "authored", "manual", "attribute"):
            with self.subTest(change=change):
                asset = fixture(edition="Enhanced")
                doc, _, cfg, rows = asset
                if change == "material":
                    doc["materials"][1]["name"] = rows[1]["name"] = "surface-1"
                    cfg["material_overrides"] = {rows[1]["name"]: "gloss"}
                elif change == "authored":
                    rows[1]["authoredEmission"] = True
                elif change == "attribute":
                    attrs = doc["meshes"][2]["primitives"][0]["attributes"]
                    attrs["COLOR_0"] = attrs["_GTA5_COLOUR0"]
                else:
                    cfg["import_mode"] = "manual"
                self.assertFalse(inferred(scan(asset)))
        asset = fixture()
        doc, blob, cfg, _ = asset
        changes = {LEFT: dict(role="ignore")}
        cfg["lighting"] = dict(version=1, source=fingerprint(doc, blob), changes=changes)
        self.assertNotIn(LEFT, scan(asset)["all_emitters"])
        changes[LEFT] = dict(role="brake", color=[1, 0, 0], mask="Solid", strength=4.)
        edited = scan(asset)["all_emitters"][LEFT]
        self.assertEqual(edited["role"], "brake")
        self.assertTrue(edited["manual"])
        self.assertNotIn("mirrorIndicator", edited)


class StudioRepeaters(unittest.TestCase):
    def test_editor_and_compiler_use_the_same_islands_and_roles(self):
        asset = fixture(front=True, colour=WHITE)
        h = host(asset)
        native = scan(asset)
        data, _, automatic = preview(h, h.view.rows, None)
        h.lighting = SimpleNamespace(token=source_key(h), automatic=automatic)
        self.assertEqual(data["regions"], native["regions"])
        self.assertEqual(editable_lamps(h), native["lamps"])
        self.assertEqual(set(inferred(data)), {LEFT, RIGHT})
        lamps, regions, white, led, rear, _, _ = automatic
        surfaces = surface_roles(h.doc, h.view.rows, h.p["config"], lamps, regions, rear, white, led)
        self.assertEqual({key: ids for key, role, ids, _ in surfaces if role == "side"},
                         {key: native["regions"][key] for key in (LEFT, RIGHT)})

    def test_cached_editor_rechecks_manual_import_and_panel_ownership(self):
        for change in (dict(import_mode="manual"), dict(articulation=dict(mode="manual"))):
            with self.subTest(change=change):
                asset = fixture()
                h = host(asset)
                _, _, automatic = preview(h, h.view.rows, None)
                h.lighting = SimpleNamespace(token=source_key(h), automatic=automatic)
                self.assertEqual(set(editable_lamps(h)), {LEFT, RIGHT})
                h.p["config"].update(change)
                self.assertEqual(scan(asset)["lamps"], {})
                self.assertEqual(editable_lamps(h), {})
