"""Light deformation must follow the whole panel without resizing its collider."""
from itertools import product
from types import SimpleNamespace
import unittest

import numpy as np

from articulation import Rig
from deformation_lattice import Lattice, NONE, RIGID
from scene_output import SceneOutput


class PanelSupport(unittest.TestCase):
    def setUp(self):
        points = np.array(list(product((-1.,1.), repeat=3)))
        # A paired, fully interior panel. Deliberately use an unnamed,
        # mirrored carrier and an independent body.
        self.native = points
        panel = points * [-.2,.15,.1]
        blocks = np.full((3,11), NONE, dtype="<u2")
        for i in range(3):
            blocks[i,2:8] = (8,8*i,1,i,int(i>0),0)
        blocks[1,10],blocks[2,10] = 2,1
        g=Lattice(blocks, np.vstack([points,panel,panel]), np.arange(24).reshape(3,8))
        g.bones = np.full((5,24),NONE,dtype="<u2")
        g.bones[2:4,2:5] = ((2,NONE,2),(1,NONE,1))
        self.grid = g
        self.world = np.tile(np.eye(4),(5,1,1))
        self.world[3,3,:3] = [.03,-.33,0.]
        self.rig = Rig(joints={"trunk":"skin"}, selected={(0,3):"trunk"},
                       targets={"carrier":np.stack([panel.min(0),panel.max(0)])})
        self.damage = SimpleNamespace(grid=g,regions={0:0,1:1,2:2,3:1,4:2})
        self.ref = dict(drawable=dict(skeleton=[
            dict(index=i,name=name) for i,name in enumerate(("chassis","carrier","optic","latch","skin"))]))
        self.cfg = dict(orientation=[0.,0.,0.,1.],wheels={},wheel_source="native")
        self.signal={"piece":dict(joint="optic",mode="switch")}
        self.mapping={(0,2):dict.fromkeys((0,1,2),"optic")}
        scene=SceneOutput()
        self.doc=scene.doc
        self.doc["nodes"]=[dict(mesh=0)]
        self.doc["scenes"][0]["nodes"]=[0]
        self.ref["wheel_mounts"]=[]
        for i,name in enumerate(("lf","lr","rf","rr"),1):
            v = [-1 if name[0]=="l" else 1,0.,-2 if name[1]=="f" else 2]
            self.cfg["wheels"][name]=dict(node=name,point=[0.,0.,0.])
            self.doc["nodes"].append(dict(name=name,translation=v))
            self.doc["scenes"][0]["nodes"].append(i)
            self.ref["wheel_mounts"].append(dict(bone="wheel_"+name,centre=[v[0],-v[2],v[1]]))

        def prim(xyz):
            return dict(attributes=dict(POSITION=scene.accessor(xyz,"VEC3")),
                        indices=scene.accessor([0,1,2],"SCALAR",indices=True))
        # Unused vertices and static chassis triangles cannot expand a cell.
        optic=prim([[.1,.03,.13],[.15,.04,.22],[.1,0.,.20],[5.,.04,0.]])
        skin=prim([[-.22,.13,.14],[.05,.08,.08],[.1,-.03,.14]])
        unrelated=prim([[.05,0.,2.],[.08,.04,2.],[0.,.02,2.]])
        self.doc["meshes"]=[dict(_source_primitives=[2,3,7],primitives=[optic,skin,unrelated])]
        self.blob=scene.blob

    def fit(self):
        import lamp_support
        support=lamp_support.plan(self.doc,self.blob,self.cfg,self.ref,self.rig,self.damage,
                                  self.mapping,self.signal,set())
        return lamp_support.apply(self.grid,self.world,support)

    def test_solve_both_regions_even_when_lamp_anchor_was_correct(self):
        before=self.grid.points.copy()
        hull=self.rig.targets["carrier"].copy()
        fitted,report=self.fit()
        self.assertEqual(fitted.changed,{1,2})
        np.testing.assert_array_equal(before,self.grid.points)
        np.testing.assert_array_equal(hull,self.rig.targets["carrier"])
        np.testing.assert_array_equal(fitted.points[:8],before[:8])
        np.testing.assert_array_equal(fitted.points[8:16],fitted.points[16:])
        np.testing.assert_allclose(fitted.points[8:].min(0),[-.22,-.33,-.1],atol=1.e-6)
        np.testing.assert_allclose(fitted.points[8:].max(0),[.2,.15,.13],atol=1.e-6)
        self.assertGreater(fitted.points[8,0],fitted.points[12,0])
        for r in (1,2):
            samples=np.vstack([before[8:16],self.world[3,3,:3],[.15,-.22,.04],[-.22,-.14,.13]])
            np.testing.assert_allclose(fitted.decode(fitted.project(r,samples)),samples,atol=1.e-5)
        self.assertGreater(report["optic"]["outsideBefore"],0)
        self.assertEqual(report["optic"]["outsideAfter"],0)
        self.assertEqual(self.grid.changed,set())

    def test_mesh_subset_uses_the_same_rules_as_the_writer(self):
        self.rig.static_vertices[0,3]={0,1,2}
        fitted,report=self.fit()
        # The static piece no longer defines the panel's left edge.
        self.assertAlmostEqual(float(fitted.points[8:,0].min()),-.2,places=6)
        # The writer resolves a fixed frame before a fully static override.
        self.rig.fixed_glass[0,3]=dict.fromkeys((0,1,2),"skin")
        self.rig.selected.clear()
        fitted,_=self.fit()
        self.assertAlmostEqual(float(fitted.points[8:,0].min()),-.2,places=6)
        self.rig.static_vertices.clear()
        fitted,_=self.fit()
        self.assertAlmostEqual(float(fitted.points[8:,0].min()),-.22,places=6)
        self.assertEqual(report["optic"]["outsideAfter"],0)

    def test_no_room_in_parent_retains_original(self):
        self.world[3,3,1]=-2.
        fitted,report=self.fit()
        self.assertIs(fitted,self.grid)
        self.assertGreater(report["optic"]["outsideAfter"],0)

    def test_never_resize_a_solver_or_a_nested_or_unpaired_carrier(self):
        for block,field,value in ((1,8,2),(2,8,1),(1,7,2),(2,7,1),(2,10,NONE),(1,6,0)):
            with self.subTest(block=block,field=field):
                old=self.grid.blocks[block,field]
                self.grid.blocks[block,field]=value
                self.assertIs(self.fit()[0],self.grid)
                self.grid.blocks[block,field]=old

    def test_no_switched_evidence_or_no_fit_leaves_cells_intact(self):
        self.signal["piece"]["mode"]="static"
        self.assertIs(self.fit()[0],self.grid)
        self.signal["piece"]["mode"]="switch"
        self.damage.regions[2]=RIGID|2
        self.assertIs(self.fit()[0],self.grid)
        self.damage.regions[2]=2
        self.rig.targets.clear()
        self.assertIs(self.fit()[0],self.grid)
