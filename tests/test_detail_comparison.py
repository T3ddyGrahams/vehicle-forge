"""An opt-in comparison uses the exporter's indices without producing a package."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from activity import CancelledError
from articulation import Rig
from complex_drawable import DRAWABLE_TIERS, parts
from detail_comparison import Comparison, inspect, measure, signature, triangles
from glb_geometry import read_geometry_source
from viewport import scene, matching_orbit
from workspace import Workspace


EXAMPLE = Path(__file__).resolve().parents[1]/"tests/fixtures/panel_vehicle"


class DetailComparisonTests(unittest.TestCase):
    def setUp(self):
        self.p = json.loads((EXAMPLE/"panel_vehicle.vehicle").read_bytes())
        self.cfg = self.p["config"]
        self.doc,self.data = read_geometry_source(EXAMPLE/"panel_vehicle.glb")
        nodes = self.doc["nodes"]
        self.ref = dict(drawable=dict(skeleton=[dict(index=0,name="chassis")]),wheel_mounts=[])
        for name,position in self.cfg["wheels"].items():
            node=next(n for n in nodes if n["name"]==position["node"])
            x,y,z = node["translation"]
            self.ref["wheel_mounts"].append(dict(bone="wheel_"+name,centre=[x,-z,y]))
        self.cfg["wheel_source"]="native"
        hidden={i for i,n in enumerate(nodes) if n.get("name")=="Hood"}
        self.plan = SimpleNamespace(steering=set(),surfaces={},slots={},rig=Rig(hidden=hidden),assembly=None,detail=None)

    def test_orbit_preserves_vehicle_side_without_changing_the_fit(self):
        for rotation in ((0.,1.,0.,0.),(.5,.5,.5,.5),(0.,0.,0.,1.)):
            start=(-32,16)
            y,p=matching_orbit(*start,rotation,fitted=True)
            np.testing.assert_allclose(matching_orbit(y,p,rotation,fitted=False),start,atol=1e-5)
        for elevation in (16,90):
            y,p=matching_orbit(-32,elevation,(0.,1.,0.,0.),fitted=True)
            np.testing.assert_allclose((y,p),(148,elevation))

    def test_exact_membership_and_winding_in_viewport(self):
        levels = tuple(measure(self.plan,self.doc,self.data,self.cfg,self.ref,grid,lambda:False)
                       for _,grid in DRAWABLE_TIERS)
        source = triangles(self.doc)
        c = Comparison(self.doc,signature(self.p),source,levels,set(),source-levels[0].triangles)
        self.assertGreater(c.hidden,0)
        self.assertIn(f"{source:,}",c.summary())
        self.assertEqual(c.changes(1),[])
        for tier,lv in enumerate(levels,1):
            keys=[]
            with patch("viewport.reduce_indices",side_effect=AssertionError):
                shown,_=scene(self.doc,self.data,self.cfg,tier,keys=keys,reference=self.ref,comparison=c)
            self.assertEqual(lv.triangles,sum(len(row[-1])//3 for row in shown))
            self.assertFalse(any(n in self.plan.rig.hidden for n,_ in keys))
            for (n,j),row in zip(keys,shown,strict=True):
                mesh=self.doc["meshes"][self.doc["nodes"][n]["mesh"]]
                origin=mesh.get("_source_primitives",range(len(mesh["primitives"])))[j]
                np.testing.assert_array_equal(row[-1],lv.indices[n,origin])
            encoded=list(parts(self.doc,self.data,self.cfg,self.ref,DRAWABLE_TIERS[tier-1][1],
                               rig=self.plan.rig,steering=set()))
            self.assertEqual(sum(len(s[3]) for s in encoded),lv.triangles*3)
            self.assertEqual(len(encoded),lv.sections)
            self.assertLessEqual(lv.biggest,65535)

    def test_stale_fit_cannot_reuse_old_triangles(self):
        c = Comparison(self.doc,signature(self.p),0,(),set(),0)
        ui=SimpleNamespace(material_editor=SimpleNamespace(original=self.doc),p=self.p,detail_comparison=c)
        self.assertIs(Workspace.current_comparison(ui),c)
        self.cfg["wheel_source"]="imported"
        self.assertIsNone(Workspace.current_comparison(ui))
        self.assertIsNone(ui.detail_comparison)
        ui.detail_comparison=c
        self.cfg["wheel_source"]="native"
        ui.material_editor.original=self.doc.copy()
        self.assertIsNone(Workspace.current_comparison(ui))

    def test_compare_reposes_each_reduced_tier_from_stock_before_measuring(self):
        from tempfile import TemporaryDirectory
        import detail_comparison as dc
        self.p["source"]=str(EXAMPLE/"panel_vehicle.glb")
        self.plan.damage=SimpleNamespace(grid="stock")
        self.plan.detail=SimpleNamespace(shell={0})
        seen=[]
        def regrid(plan,fragment,bones,stock):
            self.assertEqual(stock,"stock")
            plan.damage.grid=fragment
        def step(plan,*args):
            seen.append(plan.damage.grid)
            return SimpleNamespace(triangles=1)
        with TemporaryDirectory() as tmp, patch("workspace_paths.root",return_value=Path(tmp)), \
                patch.object(dc,"prepare",side_effect=lambda *a,**kw:self.plan), \
                patch.object(dc,"reference",side_effect=lambda n:(n,self.ref)), \
                patch.object(dc,"measure",side_effect=step), \
                patch.object(dc,"pose",side_effect=lambda *a,**kw: SimpleNamespace(fragment=a[5],lamps={})), \
                patch.object(dc,"fit_grid",side_effect=regrid):
            # Real material analysis normally populates this alongside the plan.
            with patch("material_sources.store_materials",return_value={"automotive":[]}):
                inspect(self.p,self.doc,self.data)
        self.assertEqual(seen,["stock",self.p["template"]+"_mid.zft",self.p["template"]+".zft"])

    def test_cancellation_and_failure_clean_up_only_private_materials(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp, patch("workspace_paths.root",return_value=Path(tmp)):
            self.p["source"]=str(EXAMPLE/"panel_vehicle.glb")
            jobs=Path(tmp)/"Jobs"
            jobs.mkdir()
            sentinel=jobs/"other"
            sentinel.write_bytes(b"untouched")
            with patch("detail_comparison.prepare",side_effect=ValueError("not available")):
                with self.assertRaisesRegex(ValueError,"not available"):
                    inspect(self.p,self.doc,self.data)
            with self.assertRaises(CancelledError):
                inspect(self.p,self.doc,self.data,cancelled=lambda:True)
            self.assertEqual(list(jobs.iterdir()),[sentinel])
            self.assertEqual(sentinel.read_bytes(),b"untouched")
