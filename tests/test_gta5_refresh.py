"""An import refresh must preserve identity, paint and indexed user edits."""
import unittest
from copy import deepcopy
from unittest.mock import patch
from pathlib import Path
from gta5_refresh import refreshed_copy


class Refresh(unittest.TestCase):
    def setUp(self):
        self.previous = dict(source="old.glb", model="selected", template="existing",
            config=dict(material_edits={"0": {"textures": {"normalTexture": 0, "specularTexture": None},
                                               "roughness": .21}}, paint_channels={"0": [.1, .2, .3]}),
            gta5=dict(resources={"model.yft": "1"*64}, edition="Legacy",
                      sourceModel="source", colorVariations=[dict(indices=[0, 1])]))
        self.fresh = deepcopy(self.previous)
        self.fresh["config"] = {}
        self.doc = {"materials": [dict(extras=dict(sourceShaderIndex=0, sourceShader="vehicle_mesh",
            resolvedPaint={"channel": 0}, samplerBindings={"bump": {"texture": "a"}}),
            pbrMetallicRoughness={"baseColorFactor": [0., 0., 0., 1.]})],
            "textures": [{"source": 0}, {"source": 1}]}
        self.after = deepcopy(self.doc)
        self.after["textures"].reverse()
        self.after["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] = [1., 1., 1., 1.]

    def refresh(self):
        with patch("glb_geometry.read_glb", side_effect=[(self.doc, None), (self.after, None)]), \
                patch("gta5_refresh._digest", side_effect=lambda doc, _, i: doc["textures"][i]["source"]):
            return refreshed_copy(self.previous, self.fresh, Path("new.glb"))

    def test_move_index_only_if_proven(self):
        old = deepcopy(self.previous)
        result = self.refresh()
        self.assertEqual(self.previous, old)
        self.assertEqual(result["source"], "new.glb")
        self.assertEqual(result["model"], "selected")
        self.assertEqual(result["template"], "existing")
        self.assertEqual(result["config"]["paint_channels"], old["config"]["paint_channels"])
        self.assertEqual(result["config"]["material_edits"]["0"], {
            "textures": {"normalTexture": 1, "specularTexture": None}, "roughness": .21})

    def test_previous_baked_colour_without_manual_edit(self):
        del self.previous["config"]["paint_channels"]
        self.assertEqual(self.refresh()["config"]["paint_channels"], {"0": [0,0,0]})

    def test_selected_livery_follows_only_the_same_source_image(self):
        cfg = self.previous["config"]
        cfg["livery"] = 1
        self.doc["materials"][0]["extras"]["liveries"] = [
            dict(name="A", index=0, texCoord=1), dict(name="B", index=1, texCoord=1)]
        layers = [dict(name="B", index=0, texCoord=1), dict(name="A", index=1, texCoord=1)]
        self.after["materials"][0]["extras"]["liveries"] = layers
        self.assertEqual(self.refresh()["config"]["livery"], 2)
        self.assertEqual(cfg["livery"], 1)
        layers[1]["index"] = 0
        with self.assertRaisesRegex(ValueError, "livery"):
            self.refresh()
        cfg["livery"] = 0
        self.assertEqual(self.refresh()["config"]["livery"], 0)

    def test_source_paint_split_keeps_material_copies_and_texture_edits(self):
        for doc, key in [(self.doc, "hash_0ad3a268"), (self.after, "diffusesampler2")]:
            doc["materials"][0]["name"] = "Paint"
            doc["materials"][0]["extras"]["samplers"] = {key: "design"}
            doc.update(nodes=[dict(name="chassis", mesh=0)], accessors=[dict(count=4), dict(count=6)],
                       meshes=[dict(primitives=[dict(material=0, attributes={"POSITION": 0}, indices=1)])])
        cfg = self.previous["config"]
        cfg["material_copies"] = [dict(source=0, name="Personal", primitives=[[0, 0]])]
        cfg["material_edits"]["1"] = dict(roughnessFactor=.5)
        cfg["body_paint"] = {"1": dict(name="Personal", channel="primary")}
        self.after["extras"] = dict(liveryLinks=dict(baseMaterials=1, baseMeshes=1, baseCounts=[1]))
        self.after["materials"].append(dict(name="UV0", extras={"gta5UVBase": 0}))
        self.after["accessors"][1]["count"] = 3
        self.after["meshes"][0]["primitives"].append(
            dict(material=1, attributes={"POSITION": 0}, indices=1, extras=dict(gta5UVSplit=0)))
        result = self.refresh()["config"]
        self.assertEqual(result["material_edits"]["1"], result["material_edits"]["0"])
        self.assertEqual(result["material_edits"]["1"]["textures"]["normalTexture"], 1)
        for i, copy in enumerate(result["material_copies"]):
            self.assertEqual(copy["source"], i)
            self.assertEqual(copy["primitives"], [[0, i]])
            self.assertEqual(result["body_paint"][str(i+2)]["name"], copy["name"])
            self.assertEqual(result["material_edits"][str(i+2)], {"roughnessFactor": .5})
        self.assertEqual(len(result["material_copies"]), 2)
        self.after["accessors"][1]["count"] = 6
        with self.assertRaisesRegex(ValueError, "layout"):
            self.refresh()

    def test_require_verified_source_identity_and_palette(self):
        for key, value in (("edition","Enhanced"), ("resources", {"model.yft":"2"*64}),
                           ("sourceModel","another"), ("colorVariations", [])):
            with self.subTest(key=key), patch.dict(self.fresh["gta5"], {key:value}), self.assertRaises(ValueError):
                self.refresh()

    def test_refuse_ambiguous_edits(self):
        self.after["textures"].append({"source": 0})
        with self.assertRaisesRegex(ValueError, "unique"):
            self.refresh()

    def test_refuse_loss_of_existing_textures_or_reassigned_surfaces(self):
        for key, value in (("samplerBindings",{}), ("sourceShaderIndex",1), ("resolvedPaint",{})):
            with self.subTest(key=key), patch.dict(self.after["materials"][0]["extras"], {key:value}), \
                    self.assertRaises(ValueError):
                self.refresh()
