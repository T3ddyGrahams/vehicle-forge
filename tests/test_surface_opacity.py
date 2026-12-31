"""An opacity atlas must not make joined trim disappear or replace real glass."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from articulation import Rig
from automotive import plan
from surface_opacity import split_trim
from vehicle_lighting import partition


class OpacityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        alpha = np.array([[255,255,0,0],[255,255,0,0]], np.uint8)
        tex = Image.new("RGB",(4,2),(30,14,7))
        tex.putalpha(Image.fromarray(alpha))
        tex.save(self.root/"atlas.png")
        self.material = dict(name="Interior",alphaMode="BLEND",normalTexture=dict(index=1),
                             pbrMetallicRoughness=dict(baseColorTexture=dict(index=0),
                                                       roughnessFactor=.77,metallicFactor=.27))
        self.prim = dict(material=0,attributes={})
        self.doc = dict(nodes=[{"mesh":0}],meshes=[dict(primitives=[self.prim],_source_primitives=[3])],
                        materials=[self.material])
        self.owners = dict.fromkeys(range(6),"card")
        self.owners.update(dict.fromkeys(range(6,9),"window_rf"))
        self.rig = Rig(joints={"door_right":"card"},fixed_glass={(0,3):self.owners})
        self.pts = [(x+offset,y,0) for offset in (0,2,4) for x,y in [(0,0),(1,0),(1,1)]]
        self.uv = {"TEXCOORD_0":[(.1,.2)]*3+[(.8,.2)]*3+[(.1,.2)]*3}
        self.slots = {}

    def split(self, *, steering=(), **config):
        self.appearance = dict(materials=[deepcopy(self.material)],automotive=plan(self.doc),
                               textures=[{"source":0,"sampler":0},{"source":0}],
                               samplers=[getattr(self,"sampler",{})],images=[{"path":"atlas.png"}])
        with patch("surface_opacity.primitive_streams",return_value=(
                self.pts,None,None,self.uv,list(range(9)))):
            return split_trim(self.doc,b"",self.appearance,self.root,self.rig,self.slots,config,steering=steering)

    def test_only_opaque_door_triangles_get_a_new_material(self):
        original = deepcopy(self.doc)
        found, = self.split()
        self.assertEqual(self.doc,original)
        self.assertEqual(found["primitive"],3)
        self.assertEqual(found["opaqueArea"],1.)
        self.assertEqual(self.slots,{(0,0):{0:1,1:1,2:1}})
        self.assertEqual(partition(list(range(9)),self.slots[0,0],0),{0:list(range(3,9)),1:[0,1,2]})
        glass,trim = self.appearance["automotive"]
        self.assertEqual(glass["role"],"glass")
        self.assertEqual(trim["role"],"interior")
        self.assertEqual(trim["opaquePanelSource"],0)
        self.assertEqual(self.appearance["materials"][1],dict(self.material,alphaMode="OPAQUE"))
        for k in ("metallic","roughness","linear","textures","specular"):
            self.assertEqual(trim[k],glass[k])

    def test_steering_hub_on_shared_interior_texture_respects_islands(self):
        from grip_regions import Owners
        selected = Owners({(0,3)})
        selected.regions[0,3] = frozenset(range(3))
        self.rig = Rig()
        record, = self.split(steering=selected)
        self.assertEqual(record["joint"],"steeringwheel")
        self.assertEqual(self.slots[0,0],dict.fromkeys(range(3),1))

    def test_shared_dashboard_split_at_uv_seam_preserves_real_pane(self):
        # The second and third triangles meet at a seam, but sample
        # transparent and solid areas of the same blended texture.
        self.pts[6] = self.pts[3]
        self.assertEqual(len(self.split()),1)
        self.assertNotIn(6,self.slots[0,0])  # assigned to a regulator
        for i in range(3,9):
            del self.owners[i]
        self.slots.clear()
        corrections = self.split()
        self.assertEqual({q["joint"] for q in corrections},{"card","chassis"})
        self.assertEqual(set(self.slots[0,0]),{0,1,2,6,7,8})
        self.assertEqual(sum(r["triangles"] for r in corrections),2)
        self.rig.static_vertices[0,3] = {6,7,8}
        self.slots.clear()
        self.assertEqual(len(self.split()),1)
        self.assertNotIn(6,self.slots[0,0])

    def test_existing_lamp_and_window_assignments_win(self):
        self.slots[0,0] = dict.fromkeys(range(3),5)
        self.assertEqual(self.split(),[])
        self.assertEqual(self.slots[0,0],dict.fromkeys(range(3),5))
        self.slots.clear()
        self.rig = Rig(panes={(0,3):"window_rf"})
        self.assertEqual(self.split(),[])

    def test_follow_uv_transform_and_sampler_for_whole_panel(self):
        self.rig = Rig(joints={"door_right":"card"},selected={(0,3):"door_right"})
        ref = dict(extensions={"KHR_texture_transform":{"texCoord":1,"offset":[1,0]}})
        self.material["normalTexture"].update(ref)
        self.material["pbrMetallicRoughness"]["baseColorTexture"].update(ref)
        self.uv["TEXCOORD_1"] = [(.8,.3)]*9
        self.assertEqual(self.split(),[])  # repeat
        self.sampler = dict(wrapS=33071)
        self.assertEqual(self.split(),[])  # clamp
        self.sampler = dict(wrapS=33648)
        self.assertEqual(len(self.split()),3)  # mirror
        self.assertEqual(self.slots[0,0],dict.fromkeys(range(9),1))
        self.assertEqual(len(self.appearance["materials"]),2)

    def test_preserve_manual_glass_gta_masks_and_transmission(self):
        self.assertEqual(self.split(import_mode="manual"),[])
        self.assertEqual(self.split(material_overrides={"Interior":"glass"}),[])
        for name,value in (("_glassCoverage",dict(index=1)),("_gtaSurface",{}),
                           ("extensions",{"KHR_materials_transmission":{"transmissionFactor":.1}})):
            self.material[name] = value
            self.assertEqual(self.split(),[])
            del self.material[name]
        self.material["pbrMetallicRoughness"]["baseColorFactor"] = [1.,1.,1.,.4]
        self.assertEqual(self.split(),[])

    def test_quantised_atlas_coverage_is_distinct_from_a_tinted_window(self):
        for value in (253,254):
            with self.subTest(value=value):
                img = Image.new("RGBA",(4,2),(41,42,45,value))
                img.save(self.root/"atlas.png")
                self.slots.clear()
                records = self.split()
                self.assertEqual(len(records), 2 if value==254 else 0)
                for record in records:
                    self.assertAlmostEqual(record["meanAlpha"],value/255,6)
                    self.assertEqual(record["joint"],"card")
                self.assertFalse(any(i in self.slots.get((0,0),{}) for i in range(6,9)))

    def test_preserve_partial_alpha_vertices_and_holes(self):
        self.prim["attributes"]["COLOR_0"] = 0
        with patch("surface_opacity.vertex_colours",return_value=[bytes([255,255,255,120])]*9):
            self.assertEqual(self.split(),[])
        self.prim["attributes"].clear()
        # The centroid is opaque but one side crosses the transparent zone.
        self.uv["TEXCOORD_0"][1] = (.95,.2)
        self.assertEqual(self.split(),[])
        self.assertEqual(self.slots,{})
