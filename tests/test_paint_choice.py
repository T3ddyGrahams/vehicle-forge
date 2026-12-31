"""Source paint policy, material response and evidence-based missing trim."""
from copy import deepcopy
import struct
import unittest

from automotive import plan
from glb_geometry import GeometryDocument
from gta5_convert import variations
from gta5_paint import paint_variations, resolve_paint, source_choice
from gta5_surface import native_surface, window_trim_swatches
from material_edits import apply
from test_gta5_paint import scene


class SourcePaint(unittest.TestCase):
    def test_explicit_choice_and_full_original_order(self):
        xml = b"""<root><variationData><Item><modelName>sample</modelName><colors>
        <Item><indices>0 12</indices></Item>
        <Item><indices>36 98</indices><isDefault value="true"/></Item>
        <Item><indices>0 12</indices></Item></colors></Item></variationData></root>"""
        choices = variations({"carvariations.meta": xml}, "sample.yft", "sample")
        doc = scene([1], 1, 2)
        doc["extras"]["colorVariations"] = choices
        resolve_paint(doc, importing=True)
        self.assertEqual(doc["extras"]["paintChoice"], dict(variation=1, reason="declared"))
        self.assertEqual([r["sourcePaint"]["index"] for r in plan(doc)], [36, 98])
        rows = paint_variations(doc)
        self.assertEqual(list(rows), [1, 2, 3])
        self.assertEqual(rows[1], rows[3])
        choices[-1]["isDefault"] = True
        self.assertEqual(source_choice(choices, {0, 1}), (0, "preview"))

    def test_coverage_not_brightness_and_no_mixed_rows(self):
        self.assertEqual(source_choice([dict(indices=[1, 4]), dict(indices=[1, 8])], {0}), (0, "unique"))
        self.assertEqual(source_choice([dict(indices=[0]), dict(indices=[134])], {0}), (0, "preview"))
        doc = scene([36], 1, 2)
        resolve_paint(doc, importing=True)
        self.assertEqual(doc["extras"]["paintChoice"], dict(variation=1, reason="preview"))
        self.assertEqual([r["sourcePaint"]["index"] for r in plan(doc)], [134, 134])
        self.assertEqual(paint_variations(doc)[1].keys(), {"0"})
        old = scene([36], 1, 2)
        resolve_paint(old)
        self.assertEqual(plan(old)[0]["sourcePaint"]["index"], 36)
        self.assertNotIn("sourcePaint", plan(old)[1])

    def test_non_destructive_appearance_and_user_priority(self):
        doc = scene([0], 1, 1)
        for m in doc["materials"]:
            e = m["extras"]
            e.update(sourceShader="vehicle_paint1", samplers=dict(specsampler="unavailable"))
            e["vectors"].update(specularIntensityMult=dict(x=".37"), specularFresnel=dict(x=".64"))
        resolve_paint(doc, importing=True)
        raw = deepcopy(doc)
        local = [.23, .79, .43, 1.]
        cfg = dict(paint_channels=paint_variations(doc)[2],
                   material_edits={"1": dict(baseColorFactor=local)})
        for preview in (True, False):
            applied = apply(doc, cfg, preview=preview)
            self.assertEqual([r["linear"] for r in plan(applied)], [[1.]*4, local])
            response = applied["materials"][0]["_gtaSurface"]
            self.assertEqual(response["missingSpecular"], "unavailable")
            self.assertEqual(native_surface(response, .26), (dict(fresnel=(.64,)), (.37, .26)))
        self.assertEqual(doc, raw)
        self.assertEqual(apply(doc, dict(material_edits={"1":dict(metallicFactor=.91)}))[
            "materials"][1]["pbrMetallicRoughness"]["metallicFactor"], .91)
        m = doc["materials"][0]
        m["extras"]["vectors"]["specularIntensityMult"]["x"] = "0"
        self.assertEqual(apply(doc, {})["materials"][0]["_gtaSurface"]["intensity"], 0)
        m["extras"]["specularTexture"] = dict(index=0)
        self.assertNotIn("_gtaSurface", apply(doc, {})["materials"][0])
        doc["asset"]["generator"] = "independent"
        self.assertIs(apply(doc, {}), doc)


class WindowTrim(unittest.TestCase):
    def test_seam_required_and_no_unrelated_override(self):
        def trim(name):
            return dict(extras=dict(sourceShader="vehicle_mesh",
                vectors=dict(matDiffuseColor=dict(x=2,y=5,z=5)),
                samplers=dict(diffusesampler=name),
                samplerBindings=dict(diffusesampler=dict(status="missing"))))
        pane = dict(alphaMode="BLEND", extras=dict(sourceShader="vehicle_vehglass"))
        mats = [trim("unknown"), trim("rgba#336699ff"), pane, trim("other")]
        prims = [dict(material=i, attributes=dict(POSITION=0)) for i in range(3)]
        data = b"".join(struct.pack("<fff", i, i%3, 0.) for i in range(16))
        doc = GeometryDocument(asset=dict(generator="Vehicle Forge"), extras=dict(sourceModel="sample"),
            materials=mats, meshes=[dict(primitives=prims)],
            accessors=[dict(type="VEC3",componentType=5126,count=16,bufferView=0)],
            bufferViews=[dict(buffer=0,byteLength=len(data))])
        doc._trim_swatches = window_trim_swatches(doc, data)
        self.assertEqual(set(doc._trim_swatches), {0})
        applied = apply(doc, {})
        self.assertEqual(plan(applied)[0]["linear"], plan(applied)[1]["linear"])
        self.assertTrue(applied["materials"][0]["_trimApproximation"])
        self.assertNotIn("pbrMetallicRoughness", mats[0])
        from gta5_surface import apply_missing_swatches
        cfg = {"material_edits": {str(i): {"textures":{"baseColorTexture":0}} for i in [0,1]}}
        restored = apply_missing_swatches(applied, cfg)
        self.assertNotIn("baseColorFactor", restored["materials"][1]["pbrMetallicRoughness"])
        self.assertNotIn("baseColorFactor", apply_missing_swatches(doc, cfg)["materials"][0].get("pbrMetallicRoughness",{}))
        mats[3] = trim("rgba#998877ff")
        prims.append(dict(material=3, attributes=dict(POSITION=0)))
        self.assertFalse(window_trim_swatches(doc, data))
        prims.pop()
        prims.pop()
        self.assertFalse(window_trim_swatches(doc, data))
