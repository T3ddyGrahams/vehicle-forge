"""Fitted estimates preserve the shader silhouettes before an explicit detail comparison."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from glb_geometry import GeometryDocument
from light_assignments import fingerprint
from vehicle_scene import IDENTITY
from viewport import estimated_detail, scene


def model(*materials):
    points = np.array([[0,0,0], [1,0,0], [0,1,0],
                       [0,0,.01], [1,0,.01], [0,1,.01]], dtype="<f4")
    prims = [dict(material=i, attributes=dict(POSITION=0)) for i in range(len(materials))]
    doc = GeometryDocument(materials=list(materials), nodes=[dict(mesh=0)], scenes=[dict(nodes=[0])],
                           meshes=[dict(primitives=prims, _source_primitives=list(range(4,4+len(prims))))],
                           accessors=[dict(count=6, bufferView=0, type="VEC3", componentType=5126)],
                           bufferViews=[dict(buffer=0, byteLength=points.nbytes)])
    return doc, points.tobytes()


class GlassPreview(unittest.TestCase):
    def test_fitted_paint_uses_the_compiler_seam_protection(self):
        from panel_lod import PanelDetail
        doc,blob=model(dict(name="paint",pbrMetallicRoughness=dict(
            metallicFactor=.25,roughnessFactor=.28)))
        cfg=dict(wheel_source="native",wheels={},orientation=[0,0,0,1])
        with patch("viewport.scene_instances",return_value=[(0,IDENTITY,None,0)]), \
             patch.object(PanelDetail,"reduce_surface",wraps=PanelDetail.reduce_surface) as reduce:
            for tier in (1,2,3):
                parts,_=scene(doc,blob,cfg,tier,reference=dict(wheel_mounts=[]))
                self.assertEqual(list(parts[0][-1]),list(range(6)))
            self.assertEqual(reduce.call_count,2)

    def test_only_opaque_body_uses_the_general_reducer(self):
        doc, blob = model(dict(alphaMode="BLEND"), dict(alphaMode="MASK"),
                          dict(extensions=dict(KHR_materials_transmission=dict(transmissionFactor=.4))),
                          dict(name="Tint"), dict(emissiveFactor=[1.,0.,0.]), dict(name="Trim"))
        cfg = {"wheel_source":"native", "wheels":{}, "orientation":[0,0,0,1], "material_overrides":{"Tint":"glass"}}
        with patch("viewport.scene_instances",return_value=[(0,IDENTITY,None,0)]), \
             patch("viewport.reduce_indices",return_value=([0,1,2],[])) as reduce, \
             patch("vehicle_lighting.detect") as detect:
            for tier in (2,3):
                parts,_ = scene(doc,blob,cfg,tier,reference=dict(wheel_mounts=[]))
                self.assertEqual([len(part[-1]) for part in parts], [6,6,6,6,6,3])
            self.assertEqual(reduce.call_count,2)
            detect.assert_not_called()

    def test_twin_island_preserves_filtered_selector_and_reuses_geometry_analysis(self):
        doc, blob = model(dict(name="Light",emissiveFactor=[1.,1.,1.]), dict(name="Trim"))
        doc["meshes"][0]["primitives"][0]["extras"] = dict(gta5LightChannel=5)
        cfg = {"wheel_source":"native", "wheels":{}, "orientation":[0,0,0,1]}
        with patch("viewport.scene_instances", return_value=[(0,IDENTITY,None,0)]), \
             patch("vehicle_lighting.detect",return_value={}) as detect, \
             patch("signal_pairs.recover",return_value=("0:1:0",{},[0,1,2])), \
             patch("viewport.reduce_indices",return_value=([0,1,2],[])) as reduce:
            opts = dict(reference=dict(wheel_mounts=[]))
            for tier in (1,2,3):
                scene(doc,blob,cfg,tier,**opts)
            self.assertEqual(detect.call_count,1)
            self.assertEqual(reduce.call_args.kwargs["protected"],{0,1,2})
            # A measured comparison already contains source indices. It
            # takes priority even when a cached estimate exists.
            level = SimpleNamespace(indices={(0,5):np.array([3,4,5], dtype="u4")})
            measured = SimpleNamespace(levels=[level]*3, steering=set())
            parts,_ = scene(doc,blob,cfg,3,comparison=measured,**opts)
            np.testing.assert_array_equal(parts[0][-1], [3,4,5])
            self.assertEqual(reduce.call_count,2)
            for rotation in ([0.,1.,0.,0.], [0.,0.,0.,1.]):
                cfg["orientation"] = rotation
                estimated_detail(doc,blob,cfg)
            self.assertEqual(detect.call_count,3)
            self.assertFalse(hasattr(deepcopy(doc), "_preview_lights"))

    def test_manual_light_uses_original_fingerprint_and_respects_undo_redo_and_ignore(self):
        original, blob = model(dict(name="Trim"))
        doc = deepcopy(original)
        doc["materials"][0]["name"] = "Changed"
        manual = dict(role="brake",color=[1.,0.,0.],strength=2.,mask="Solid")
        state = dict(version=1,source=fingerprint(original,blob),changes={"0:0:0":manual})
        for edit, expected in ((state, {(0,0):{0,1,2}}), (None, {}), (state, {(0,0):{0,1,2}}),
                               (dict(state,changes={"0:0:0":{"role":"ignore"}}), {})):
            self.assertEqual(estimated_detail(doc,blob,dict(lighting=edit),original)[1], expected)
