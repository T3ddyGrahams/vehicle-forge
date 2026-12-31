"""One source badge stream can span a moving cover and the surrounding apron."""
import unittest
from unittest.mock import patch

import numpy as np

from lid_recovery import recover


BOX = np.array([[-1.,-2.5,0.],[1.,2.5,1.5]])
KEY = (2,7)


def quad(x=-.8, right=.8, y=1., back=2., z=.8):
    return np.array([[x,y,z],[right,y,z],[right,back,z],[x,back,z]])


def badge(z=.803):
    return quad(-.05,.05,1.45,1.55,z)


def run(prints, *, front=None, rear=None, shared=None, stationary=None, controls=None,
        explicit=None, occupied=False, material=None, scale=1., reverse=False):
    """Use noncontiguous source indices, distinct root nodes and fitted points."""
    ink = dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))
    ink.update(material if material is not None else dict(extras=dict(sourceShader="vehicle_badges")))
    doc = dict(nodes=[dict(mesh=i) for i in range(4)],meshes=[None]*4,materials=[{},ink])
    parts,subsets,loose = {},{},{}

    def add(key,quads):
        i,j = key
        triangles = np.array([[0,1,2],[0,2,3]])
        if key==KEY and reverse:
            triangles = triangles[:,::-1]
        indices = np.concatenate([triangles+4*k for k in range(len(quads))]).ravel()
        doc["meshes"][i] = dict(_source_primitives=[j],
                                primitives=[dict(faces=indices,material=int(key==KEY))])
        return np.vstack(quads)*scale

    for role,key,quads,root in (("hood",(0,5),front,8),("trunk",(1,0),rear,9)):
        if quads is None:
            continue
        extra = shared if role=="hood" and shared is not None else []
        xyz = add(key,quads+extra)
        if extra:
            loose[key] = xyz,"paint"
            subsets[role,key] = np.arange(len(quads)*4)
        parts[role] = {key:(root,xyz[:len(quads)*4])}
    if stationary is not None:
        loose[3,0] = add((3,0),stationary),"metallic_paint"
    texture = add(KEY,prints)
    loose[KEY] = texture,"matte"
    if occupied:
        parts["front_bumper"] = {KEY:(2,texture)}
    with patch("lid_recovery.primitive_streams",side_effect=lambda d,b,p:(p["faces"],)):
        recover(parts,loose,BOX*scale,controls or {},explicit or {},{},None,doc,b"",subsets,{})
    return parts,subsets


class LidOverlays(unittest.TestCase):
    def test_two_lids_and_fender_share_an_atlas_without_sharing_owners(self):
        for scale in (.2,1.,50.):
            front = badge()
            rear = front-[0.,3.,0.]
            wing = front+[.9,0.,0.]
            out,groups = run([front,wing,rear],front=[quad()],rear=[quad(y=-2.,back=-1.)],
                             shared=[quad(.8,1.)],scale=scale)
            for role,root,offset,points in (("hood",8,0,front),("trunk",9,8,rear)):
                self.assertEqual(groups[role,KEY].tolist(),list(range(offset,offset+4)))
                self.assertEqual(out[role][KEY][0],root)
                np.testing.assert_array_equal(out[role][KEY][1],points*scale)
            self.assertEqual(groups["hood",(0,5)].tolist(),[0,1,2,3])

    def test_complete_upward_or_outward_faces_keep_the_hinge(self):
        for end,role in ((1,"hood"),(-1,"trunk")):
            def upright(points):
                return np.column_stack((points[:,1]-1.5,end*(points[:,2]+1.),end*points[:,0]+.7))
            out,groups = run([upright(badge())],**{"front" if end==1 else "rear":[upright(quad())]})
            self.assertIn(KEY,out[role])
            self.assertNotIn((role,KEY),groups)

    def test_small_hole_and_equal_area_double_cover_are_not_accepted(self):
        # All four corners hit. Even matching total area cannot prove support.
        gap = [quad(-.8,-.012),quad(.012,.8)]
        for skin in (gap,gap+[quad(.026,.05)]):
            out,_ = run([badge()],front=skin)
            self.assertNotIn(KEY,out["hood"])

    def test_recess_is_not_a_second_skin_but_a_coincident_strip_is(self):
        marker = badge()
        for z,owned in ((.77,True),(.8,False),(.802,False)):
            strip = quad(.021,.022,z=z)
            for keyword in ("shared","stationary"):
                out,_ = run([marker],front=[quad()],**{keyword:[strip]})
                self.assertEqual(KEY in out["hood"],owned)

    def test_partially_supported_joined_print_stays_whole_on_fixed_body(self):
        # Deliberately duplicate seam vertices as a UV exporter does.
        prints = [quad(.73,.79,1.45,1.55,.803),quad(.79,.86,1.45,1.55,.803)]
        out,groups = run(prints,front=[quad()],shared=[quad(.8,1.)])
        self.assertNotIn(KEY,out["hood"])
        self.assertNotIn(("hood",KEY),groups)

    def test_no_upside_down_inset_floating_or_opaque_parts(self):
        for plate,opts in ((badge(),dict(reverse=True)),(badge(.798),{}),
                           (badge(.84),{}),(badge(),dict(material={})),
                           (quad(-.3,.3,1.2,1.8,.803),{})):
            out,_ = run([plate],front=[quad()],**opts)
            self.assertNotIn(KEY,out["hood"])
        for mat in (dict(alphaMode="MASK"),dict(alphaMode="BLEND"),
                    dict(extras=dict(sourceShader="vehicle_decal"))):
            out,_ = run([badge()],front=[quad()],material=mat)
            self.assertIn(KEY,out["hood"])

    def test_user_choices_and_preexisting_owners_are_preserved(self):
        for options in (dict(controls={"mode":"manual"}),dict(controls={"parts":{"hood":""}}),
                        dict(controls={"pivots":{"hood":[0.,1.,.8]}}),
                        dict(controls={"colliders":{"hood":"guide"}}),
                        dict(explicit={KEY:"front_bumper"}),dict(explicit={(0,5):"hood"}),
                        dict(occupied=True)):
            out,groups = run([badge()],front=[quad()],**options)
            self.assertNotIn(KEY,out["hood"])
            self.assertFalse(groups)
            if options.get("occupied"):
                self.assertIn(KEY,out["front_bumper"])
