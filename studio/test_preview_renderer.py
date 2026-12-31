"""Source preview checks that run without a display or native game resources."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

import main
from preview_renderer import Preview, coords, decode
from viewport import scene


class PreviewTests(unittest.TestCase):
    def test_reflection_and_ink_bindings_are_material_local(self):
        from types import SimpleNamespace
        from preview_renderer import STRIDE, appearance, paint_response
        from material_edits import apply
        from automotive import plan
        doc = dict(materials=[dict(name="body paint", extras=dict(liveries=[
            dict(index=0,texCoord=1,name="print")]))], textures=[dict(source=0)], images=[{}])
        edit = dict(paintFinish="metallic",reflectionFactor=.47,fresnelFactor=.6,
                    clearcoatRoughnessFactor=.23,clearcoatFactor=.75)
        applied = apply(doc,dict(material_edits={"0":edit}),preview=True)
        row, = plan(applied)
        self.assertEqual(paint_response(row,applied["materials"][0]),(.47,.6,1.,.23))
        self.assertEqual(appearance(row,edit)[-1],.75)
        view = SimpleNamespace(doc=applied, blob=b"",rows=[row], warn=self.fail)
        stream = np.zeros((2,STRIDE),"f")
        with patch("preview_renderer.coords",return_value=np.array([[.2,.3],[.4,.5]])):
            refs = Preview.fill(None,view,stream,{},np.eye(3),0)
        self.assertEqual(refs[0]["texCoord"],1)
        self.assertEqual(refs[5],dict(index=0,texCoord=1))
        np.testing.assert_allclose(stream[:,10:12],stream[:,24:26])
        self.assertEqual(paint_response({"role":"rubber"},{}),(1.,1.,0.,.16))

    def test_budget_counts_active_prints_and_shared_inputs_once(self):
        from types import SimpleNamespace
        from preview_renderer import texture_limit
        from source_livery import PrintImage
        view = SimpleNamespace(doc=dict(images=[{} for _ in range(25)],
                                         textures=[dict(source=i) for i in range(25)]))
        view.doc["images"][5] = PrintImage(0, {"index":8}, None, [1]*4)
        def draws(ids):
            return [(None, i, None, None, [{"index":i}], None) for i in ids]
        self.assertEqual(texture_limit(view, draws([0,5]*30), 4096), 4096)
        bound = texture_limit(view, draws(range(6)), 4096)
        self.assertLess(bound, 4096)
        self.assertLessEqual(bound**2 * 6 * 6, 512<<20)

    def test_partial_steering_correction_only_rotates_grip_tangents(self):
        from types import SimpleNamespace
        from preview_renderer import STRIDE
        view=SimpleNamespace(doc={"materials":[{"normalTexture":{"index":0}}]},
                             blob=b"",rows=[{}],warn=self.fail)
        stream=np.zeros((2,STRIDE),"f")
        linear=np.array([[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]])
        with patch("preview_renderer.coords",return_value=np.zeros((2,2))), \
                patch("preview_renderer.attribute",return_value=np.array([[1.,0.,0.,-1.]]*2)):
            Preview.fill(None,view,stream,{"TANGENT":3},np.eye(3),0,([1],linear))
        np.testing.assert_array_equal(stream[:,18:22],[[1.,0.,0.,-1.],[0.,1.,0.,-1.]])

    def test_normalized_interleaved_secondary_uv_and_transform(self):
        blob = bytes([0,255,42,42,255,0,42,42])
        doc = {"accessors":[dict(bufferView=0, type="VEC2", componentType=5121,
                                 count=2, normalized=True)],
               "bufferViews":[dict(buffer=0,byteLength=8,byteStride=4)]}
        ref = dict(extensions={"KHR_texture_transform":dict(texCoord=1,scale=[2,1],
                                                            rotation=np.pi/2,offset=[.5,.25])})
        uv = coords(doc,blob,{"TEXCOORD_1":0},ref,2)
        np.testing.assert_allclose(uv,[[-.5,.25],[.5,2.25]],atol=1.e-6)
        with self.assertRaisesRegex(ValueError,"missing TEXCOORD_1"):
            coords(doc,blob,{"TEXCOORD_0":0},ref,2)
        with self.assertRaisesRegex(ValueError,"invalid vertex stream"):
            coords(doc,blob,{"TEXCOORD_1":0},ref,3)

    def test_image_origin_alpha_and_containment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.new("RGBA",(1,2))
            image.putdata([(255,0,0,17),(0,255,0,255)])
            image.save(root/"my color.png")
            pixels = decode(root/"x.gltf",{},b"",{"uri":"my%20color.png"},256)
            self.assertEqual(pixels.getpixel((0,0)),(255,0,0,17))
            with self.assertRaises(ValueError):
                decode(root/"x.gltf",{},b"",{"uri":"%2e%2e/file.png"},256)

    def test_mirrored_instances_keep_primitive_assignments(self):
        doc,blob = main.read_geometry_source(main.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.glb")
        doc["nodes"] = [{"mesh":0},{"mesh":0,"scale":[-1,1,1]}]
        doc["scenes"] = [{"nodes":[0,1]}]
        doc["scene"] = 0
        parts,_ = scene(doc,blob,{},0)
        self.assertEqual(len(parts.source),len(parts))
        half = len(parts)//2
        for a,b in zip(parts[:half],parts[half:]):
            self.assertEqual(a[:2],b[:2])
            np.testing.assert_array_equal(a[-1].reshape(-1,3)[:,[0,2,1]],b[-1].reshape(-1,3))

    def test_fitted_tiers_keep_disconnected_trim_and_node_keys(self):
        from vehicle_scene import IDENTITY
        # Both separate faces share grid cells but have no edge between them.
        points=np.array([[0,0,0],[1,0,0],[0,1,0],
                         [0,0,.001],[1,0,.001],[0,1,.001]],dtype="<f4")
        doc=dict(meshes=[dict(primitives=[dict(attributes={"POSITION":0})])],
                 accessors=[dict(count=6,bufferView=0,type="VEC3",componentType=5126)],
                 bufferViews=[dict(buffer=0,byteLength=points.nbytes)])
        with patch("viewport.reference_data.reference",return_value=(None,dict(wheel_mounts=[]))), \
             patch("viewport.scene_instances",return_value=[(0,IDENTITY,None,4)]) as instances:
            for tier in (1,2,3):
                keys=[]
                parts,_=scene(doc,points.tobytes(),{"wheel_source":"native"},tier,keys=keys)
                self.assertEqual(keys,[(4,0)])
                np.testing.assert_array_equal(parts[0][-1],np.arange(6))
                self.assertTrue(instances.call_args.kwargs["with_node"])

    def test_fitted_wheel_uses_original_selector_after_guide_filter(self):
        from vehicle_scene import IDENTITY
        from wheel_assembly import WheelPlan
        points=np.array([[0,0,0],[.001,0,0],[0,.001,0]],dtype="<f4")
        prim=dict(attributes={"POSITION":0})
        doc=dict(meshes=[dict(primitives=[prim,prim],_source_primitives=[1,3])],
                 accessors=[dict(count=3,bufferView=0,type="VEC3",componentType=5126)],
                 bufferViews=[dict(buffer=0,byteLength=points.nbytes)])
        corners=("lf","rf","lr","rr")
        ref=dict(wheel_mounts=[dict(bone="wheel_"+c,centre=[0,0,0]) for c in corners],
                 drawable=dict(skeleton=[dict(name=part+c) for c in corners for part in ("wheel_","hub_")]))
        assembly=WheelPlan(("rims","tyres"),{(5,3):"wheel"},
                           diagnostics={"rr":{"primitives":[{"node":5,"primitive":3}]}})
        with patch("viewport.reference_data.reference",return_value=(None,ref)), \
             patch("viewport.scene_instances",return_value=[(0,IDENTITY,"rr",5)]), \
             patch("wheel_assembly.plan",return_value=assembly):
            keys=[]
            parts,_=scene(doc,points.tobytes(),{"wheel_source":"imported"},3,keys=keys)
            self.assertEqual(keys,[(5,1)])  # compact editor index, original wheel ID 3
            np.testing.assert_array_equal(parts[0][-1],[0,1,2])

    def test_invalidate_only_affected_texture_variants(self):
        renderer = Preview.__new__(Preview)
        renderer.textures = {"linear":1,"srgb":2,"other":3}
        renderer.external = {"changed":{"linear","srgb"}}
        renderer.sizes = {"linear":10,"srgb":10,"other":20}
        renderer.bytes = 40
        with patch("preview_renderer.g.glDeleteTextures") as release:
            renderer.invalidate(["changed"])
        self.assertEqual(release.call_count,2)
        self.assertEqual(renderer.textures,{"other":3})
        self.assertEqual(renderer.bytes,20)
