"""Panel LODs in an atlas with multiple native owners and one set of source IDs."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from articulation import Rig
from complex_drawable import DRAWABLE_TIERS, parts
from deformation_lattice import RIGID
from panel_lod import PanelDetail, edge_profile, protected_vertices, solid_slots
from vehicle_scene import IDENTITY


def sheet():
    y,x=np.mgrid[:23,:23]
    points=np.column_stack((x.ravel(),y.ravel(),np.zeros(x.size)))*.01
    i=(y*23+x)[:-1,:-1].ravel()
    triangles=np.vstack([np.column_stack((i,i+1,i+24)),np.column_stack((i,i+24,i+23))])
    return points,np.tile([0.,0.,1.],(len(points),1)),triangles


class PanelReductionTests(unittest.TestCase):
    def test_select_only_solid_non_emitting_slots(self):
        material=dict(alphaMode="OPAQUE")
        base=dict(shader="412da645",role="matte",emission=[0,0,0])
        candidates=[
            (base,material),(base,dict(alphaMode="BLEND")),(base,dict(alphaMode="MASK")),
            (dict(base,shader="fa9cc069"),material),(dict(base,shader="5a693bbe"),material),
            (dict(base,authoredEmission=True),material),(dict(base,opaquePanelSource=0),material),
            (base,dict(emissiveTexture=dict(index=0))),(dict(base,emission=[0,1,0]),material),
        ]
        rows,materials=zip(*candidates)
        self.assertEqual(solid_slots(dict(automotive=rows,materials=materials)),{0})

    def test_native_paint_and_windows_have_separate_budget_rules(self):
        rows=[dict(shader="412da645",role="metallic_paint"),
              dict(shader="4aa38282",role="matte",vehicleChannel="primary"),
              dict(shader="412da645",role="glass"),dict(shader="5a693bbe",role="light"),
              dict(shader="412da645",role="metal")]
        detail=PanelDetail.from_appearance(dict(automotive=rows,materials=[{} for _ in rows]),
                                           SimpleNamespace(regions={0:RIGID}))
        self.assertEqual(detail.shell,{0,1})
        self.assertEqual(detail.opaque,{0,1,4})
        pts,ns,tr=sheet()
        doc=dict(nodes=[dict(mesh=0)],materials=[{} for _ in rows],
                 meshes=[dict(primitives=[dict(material=i) for i in range(len(rows))])])
        ref=dict(wheel_mounts=[],drawable=dict(skeleton=[dict(name="chassis",index=0)]))
        stream=pts,ns,None,{},tr.ravel().tolist()
        with patch("complex_drawable.scene_instances",return_value=[(0,IDENTITY,None)]), \
                patch("complex_drawable.primitive_streams",return_value=stream):
            seen={}
            batches=list(parts(doc,b"",{"wheel_source":"native"},ref,.08,steering=set(),detail=detail,
                               index_sink=lambda n,i,ix:seen.update({i:ix})))
        self.assertEqual(len(batches),len(rows))
        for i in (0,1):
            reduced=np.array(seen[i]).reshape(-1,3)
            self.assertLess(reduced.size,tr.size)
            self.assertEqual(seen[i],seen[0])
            self.assertTrue(set(tr[tr<23]).issubset(seen[i]))
        for i in (2,3):
            np.testing.assert_array_equal(seen[i],tr.ravel())

    def test_small_separate_badges_and_spokes_keep_their_source_faces(self):
        from complex_drawable import reduce_indices
        p,n,tr=sheet()
        for grid in (.025,.08):
            for size,pivot in ((.05,None),(1.,[0.,0.,0.])):
                source=tr.ravel().tolist()
                reduced,_=reduce_indices(size*p,n,None,source,pivot,grid)
                self.assertEqual(source,reduced)

    def test_dense_hub_uses_referenced_points_and_keeps_both_rim_edges(self):
        from complex_drawable import reduce_indices
        # A dense annulus shares a buffer with a remote, unreferenced guide.
        # Both left and right hub coordinates must produce the same result.
        u,v=np.mgrid[0:15,0:360]
        r=.20+.05*u/14.
        a=np.radians(v)
        xyz=np.stack([np.zeros_like(r),r*np.cos(a),r*np.sin(a)],axis=-1).reshape(-1,3)
        ns=np.tile([1.,0.,0.],(len(xyz),1))
        i=(u*360+v)[:-1].ravel()
        j=np.where(i%360==359,i-359,i+1)
        tr=np.vstack([np.column_stack([i,i+360,j]),np.column_stack([i+360,j+360,j])])
        faces=tr.ravel().tolist()
        low=None
        for sign in (-1,1):
            pivot=np.array([.85*sign,1.3,.21])
            p=xyz+pivot
            got,_=reduce_indices(np.vstack([p,[40.,5.,90.]]),np.vstack([ns,[1.,0.,0.]]),None,faces,pivot,.08)
            self.assertLess(len(got),len(faces))
            self.assertTrue(set(range(360)).issubset(got))
            self.assertTrue(set(range(len(xyz)-360,len(xyz))).issubset(got))
            self.assertNotIn(len(xyz),got)
            if low is not None:self.assertEqual(low,got)
            low=got

    def test_cut_boundaries_extrema_tiny_islands_and_damage_cells(self):
        pts,ns,tr=sheet()
        stamps=np.array([[.09,.07,.02],[.091,.07,.02],[.09,.071,.02]])
        points=np.vstack([pts,stamps])
        normals=np.vstack([ns,ns[:3]])
        faces=np.vstack([tr,np.arange(3)+len(pts)])
        locked,_=protected_vertices(points,normals,faces,.08,(points[:,0]>.105))
        for axis in (0,1):
            self.assertTrue(locked[points[:,axis]==0].all())
            self.assertTrue(locked[points[:,axis]==.22].all())
        self.assertTrue(locked[-3:].all())
        self.assertTrue(locked[np.isclose(points[:,0],.10)|np.isclose(points[:,0],.11)].all())
        self.assertTrue((~locked).any())
        # An actual crease must be kept even if all the normals are smooth.
        pts[:,2]=np.abs(pts[:,0]-.11)
        creases,_=protected_vertices(pts,ns,tr,.08)
        self.assertTrue(creases[np.isclose(pts[:,0],.11)].all())

    def test_keep_last_safe_step_if_a_collapse_tears_the_sheet(self):
        pts,ns,tr=sheet()
        group=PanelDetail({0},SimpleNamespace(regions={0:RIGID}))
        faces=tr.ravel().tolist()
        reduced=group.reduce(pts,ns,None,faces,0,.025)
        self.assertLess(len(reduced),len(faces))
        with patch("complex_drawable.reduce_indices",return_value=(reduced[3:],reduced)):
            self.assertEqual(group.reduce(pts,ns,None,faces,0,.08),reduced)
        self.assertEqual(group.reduce(pts,ns,None,faces,4,.08),faces)

    def test_ownership_before_reduction_and_preview_after_reduction(self):
        pts,ns,tr=sheet()
        # Two coincident panels, an independent window, lamp and masked
        # insert. Merely grouping by material or proximity would lose parts.
        ref=dict(wheel_mounts=[],drawable=dict(skeleton=[
            dict(name=name,index=i) for i,name in enumerate(["chassis","door","window","signal"])]))
        doc=dict(nodes=[dict(mesh=0)],materials=[{}],meshes=[
            dict(primitives=[dict(attributes={},material=0)],_source_primitives=[3])])
        count=len(pts)
        indices=np.concatenate([tr.ravel()+i*count for i in range(5)]).tolist()
        def group(i,name):
            return dict.fromkeys(range(i*count,(i+1)*count),name)
        key=(0,3)
        damage=SimpleNamespace(regions={0:RIGID,1:RIGID|1})
        rig=Rig(joints={"front":"door"},fixed_glass={key:group(1,"door")|group(2,"window")})
        stream=(np.tile(pts,(5,1)),np.tile(ns,(5,1)),None,{"TEXCOORD_0":np.tile(pts[:,:2],(5,1))},indices)
        sizes=[]
        with patch("complex_drawable.primitive_streams",return_value=stream), \
                patch("complex_drawable.scene_instances",return_value=[(0,IDENTITY,None)]):
            for _,grid in DRAWABLE_TIERS:
                seen={}
                batches=list(parts(doc,b"",{"wheel_source":"native"},ref,grid,{key:group(3,"signal")},
                                   {key:group(4,1)},steering=set(),rig=rig,detail=PanelDetail({0},damage),
                                   index_sink=lambda n,i,ix:seen.update({(n,i):ix})))
                by_owner={(j,s):len(ix) for _,_,_,ix,j,s in batches}
                full=tr.size
                self.assertEqual(by_owner[(2,0)],full)
                self.assertEqual(by_owner[(3,0)],full)
                self.assertEqual(by_owner[(0,1)],full)
                self.assertEqual(by_owner[(0,0)],by_owner[(1,0)])
                self.assertEqual(len(seen[key]),sum(by_owner.values()))
                preview=np.asarray(seen[key]).reshape(-1,3)
                which=preview//count
                self.assertTrue(np.all(which==which[:,:1]))
                for i in range(2):
                    small=preview[which[:,0]==i]%count
                    expected=edge_profile(tr,count)[-1]
                    for a,b in zip(edge_profile(small,count)[-1],expected,strict=True):
                        np.testing.assert_array_equal(a,b)
                sizes.append(by_owner[(0,0)])
        self.assertEqual(sizes[0],tr.size)
        self.assertLess(sizes[1],sizes[0])
        self.assertLess(sizes[2],sizes[1])
