"""Source indices, complete glass islands and movement ownership stay separate."""
from collections import Counter
import unittest

import numpy as np

from cabin_panes import recover


FRONT = (-.04,.16)
REAR = (-.215,-.06)
QUARTER = (-.345,-.232)
VENT = (.17,.22)
FACE = (0,1,2,2,3,0)


def pair(limits, inset=0):
    lo,hi = limits
    return [np.array([(.38,lo,.60),(.38,hi,.60),(.305,hi,.90),(.305,lo,.90)])
            * (s,1,1) - (s*inset,0,0) for s in (-1,1)]


def roof(level=.95):
    return np.array([(-.27,-.23,level),(.27,-.23,level),(.27,.12,level),(-.27,.12,level)])


class Scene:
    """One indexed glTF primitive can cover several independent panes."""
    def __init__(self, *, doors=4, screens=True, scale=1):
        self.roles, self.subsets, self.glass = {}, {}, {}
        self.doc = dict(nodes=[], meshes=[], accessors=[], bufferViews=[], materials=[
            dict(alphaMode="BLEND",pbrMetallicRoughness={"baseColorFactor":[1,1,1,.4]})])
        self.rows = [{"role":"glass"}]
        self.data = bytearray()
        self.size = np.array([2.,4.6,1.5])*scale
        self.visible = self.fit([[-.5,-.5,0],[.5,.5,1]])
        if screens:
            for i,role in enumerate(("windscreen","windscreen_r")):
                self.roles[role] = {(-10-i,0):(-10-i,self.fit(roof(.87)))}
        for s,side in ((-1,"left"),(1,"right")):
            for suffix,lo,hi in [("",-.05,.19),("_rear",-.26,-.035)][:doors//2]:
                i = -len(self.roles)-1
                corners = self.fit([[s*.315,lo,.12],[s*.46,hi,.82]])
                self.roles["door_"+side+suffix] = {(i,0):(i,corners)}

    def fit(self,points):
        return np.asarray(points)*self.size + (1.,-2.,.5)

    def accessor(self,values,kind,component):
        views = self.doc["bufferViews"]
        views.append(dict(buffer=0,byteOffset=len(self.data),byteLength=values.nbytes))
        self.data.extend(values.tobytes())
        i = len(views)-1
        self.doc["accessors"].append(dict(bufferView=i,type=kind,componentType=component,count=len(values)))
        return i

    def add(self,*sections, name="", faces=FACE, tags=None):
        i = len(self.doc["nodes"])
        key = (i,17)
        self.doc["nodes"].append(dict(name=name,mesh=i))
        points = self.fit(np.vstack(sections))
        self.glass[key] = points
        # The independent fitted arrays accompany genuine GLB-space buffer views.
        coords = np.array(points[:,[0,2,1]]*(1,1,-1),"<f4")
        elements = np.concatenate([np.asarray(faces)+j*len(section)
                                   for j,section in enumerate(sections)]).astype("<u4")
        part = dict(material=0,attributes={"POSITION":self.accessor(coords,"VEC3",5126)},
                    indices=self.accessor(elements,"SCALAR",5125),extras=tags or {})
        self.doc["meshes"].append(dict(primitives=[part],_source_primitives=[17]))
        return key

    def recover(self,controls=None,explicit=None,nodes=None):
        return recover(self.roles,self.glass,self.visible,controls or {},explicit or {},
                       nodes or {},self.doc,self.data,self.subsets,materials=self.rows)


class CabinPanes(unittest.TestCase):
    def test_shared_original_primitive_and_scale(self):
        for factor in (.001,1,100):
            source = Scene(scale=factor)
            key = source.add(*pair(FRONT),*pair(REAR),*pair(QUARTER),*pair(VENT),roof())
            names = ("window_lf","window_rf","window_lr","window_rr","window_quarter_lr",
                     "window_quarter_rr","side_left","side_right","roof")
            original = set(source.roles)
            extra = source.recover()
            self.assertEqual(extra,{key:{v:names[v//4] for v in range(36)}})
            self.assertEqual(set(source.roles)-original,set(names[:6]))
            for i,role in enumerate(names[:6]):
                ids = source.subsets[role,key]
                self.assertEqual(list(ids),list(range(i*4,i*4+4)))
                np.testing.assert_array_equal(source.roles[role][key][1],source.glass[key][ids])

    def test_no_door_pair_only_surface_evidence(self):
        source = Scene(doors=0)
        key = source.add(*pair(FRONT),*pair(REAR),*pair(QUARTER),roof())
        self.assertEqual(Counter(source.recover()[key].values()),dict(
            window_lf=4,window_rf=4,window_lr=4,window_rr=4,
            window_quarter_lr=4,window_quarter_rr=4,roof=4))
        self.assertEqual(set(source.roles),{"windscreen","windscreen_r"})
        self.assertFalse(source.subsets)

    def test_no_regulator_for_coupe_or_fixed_insert(self):
        source = Scene(doors=2)
        key = source.add(*pair(FRONT),*pair(REAR))
        self.assertEqual(source.recover()[key][8],"window_lr")
        self.assertNotIn("window_lr",source.roles)
        source = Scene()
        key = source.add(*pair(FRONT),*pair(REAR),*pair((-.255,-.225)))
        self.assertEqual(source.recover()[key][16],"side_left")
        self.assertNotIn("window_quarter_lr",source.roles)

    def test_existing_subset_and_unreferenced_surfaces_do_not_move(self):
        source = Scene()
        key = source.add(roof(),*pair(FRONT),roof(.32))
        saved = source.glass[key][:4]
        source.roles["windscreen"] = {key:(0,saved)}
        old = source.subsets["windscreen",key] = np.arange(4)
        self.assertEqual(set(source.recover()[key]),set(range(4,12)))
        self.assertIs(source.roles["windscreen"][key][1],saved)
        self.assertIs(source.subsets["windscreen",key],old)
        self.assertFalse(source.recover())

    def test_any_previous_vertex_blocks_its_welded_island(self):
        source = Scene()
        points = roof()[list(FACE)]
        key = source.add(points,faces=range(6))
        self.assertEqual(len(source.recover()[key]),6)
        source.subsets["windscreen",key] = np.array([0])
        self.assertFalse(source.recover())

    def test_unequal_skin_indexing_is_allowed_only_with_equal_coverage(self):
        source = Scene()
        left,right = pair(FRONT)
        a = source.add(left,faces=FACE+FACE[::-1])
        b = source.add(right)
        self.assertFalse(source.recover())
        c = source.add(pair(FRONT,.001)[1])
        self.assertEqual(set(source.recover()),{a,b,c})
        self.assertEqual(set(source.roles["window_rf"]),{b,c})
        self.assertFalse(source.subsets)

    def test_complete_primitives_keep_interleaved_source_vertex_order(self):
        source = Scene()
        faces = tuple(2*i+layer for layer in (0,1) for i in FACE)
        keys = []
        for outer,inner in zip(pair(FRONT),pair(FRONT,.001)):
            both = np.stack((outer,inner),axis=1).reshape(-1,3)
            keys.append(source.add(both,faces=faces))
        self.assertEqual(set(source.recover()),set(keys))
        self.assertFalse(source.subsets)
        for key,role in zip(keys,("window_lf","window_rf")):
            self.assertIs(source.roles[role][key][1],source.glass[key])

    def test_no_crossed_or_partial_door_support(self):
        for wrong in ("single","opposite","short"):
            source = Scene()
            key = source.add(*pair(FRONT))
            if wrong=="single":
                del source.roles["door_left"]
            elif wrong=="opposite":
                source.roles["door_left"] = source.roles["door_right"]
            else:
                next(iter(source.roles["door_left"].values()))[1][1,1] -= .5
            self.assertIn(key,source.recover())
            self.assertNotIn("window_lf",source.roles)

    def test_missing_opposite_or_ambiguous_pairs_are_not_guessed(self):
        for panels in ([pair(FRONT)[0]],pair(FRONT)+pair((-.02,.13)),
                       [pair(FRONT)[0],pair((-.09,.21))[1]]):
            source = Scene()
            source.add(*panels)
            self.assertFalse(source.recover())
        source = Scene()
        shapes = pair(FRONT)
        shapes[1][2,1] -= .06   # Same bounds and face count, different outline.
        source.add(*shapes)
        self.assertFalse(source.recover())

    def test_manual_parts_owners_and_prior_role_stay_untouched(self):
        source = Scene()
        key = source.add(*pair(FRONT))
        for controls in ({"mode":"manual"},{"parts":{"door_left":""}},
                         {"pivots":{"window_rf":[0,0,0]}},{"colliders":{"window_lf":"node"}}):
            self.assertFalse(source.recover(controls))
        self.assertFalse(source.recover(explicit={key:"trunk"}))
        self.assertFalse(source.recover(explicit={(4,9):"window_lf"}))
        self.assertFalse(source.recover(nodes={0:(("trunk",0),None)}))
        source.roles["window_rf"] = source.roles["windscreen"]
        self.assertFalse(source.recover())
        self.assertNotIn("window_lf",source.roles)

    def test_both_rear_door_edges_must_confirm_a_body_quarter(self):
        source = Scene()
        key = source.add(*pair(FRONT),*pair(REAR),*pair(QUARTER))
        next(iter(source.roles["door_left_rear"].values()))[1][0,1] -= .45
        self.assertEqual(set(source.recover()[key]),set(range(16)))
        self.assertNotIn("window_quarter_lr",source.roles)

    def test_tagged_and_anonymous_fixed_roof(self):
        source = Scene(doors=0,screens=False)
        key = source.add(roof(),name="panoramic_glass")
        self.assertEqual(set(source.recover()[key].values()),{"roof"})
        self.assertFalse(source.roles)
        self.assertFalse(source.recover(nodes={0:(("trunk",0),None)}))
        source.doc["nodes"][0]["name"] = ""
        self.assertFalse(source.recover())
        source = Scene()
        key = source.add(roof(),roof(.94))
        self.assertEqual(len(source.recover()[key]),8)
        self.assertNotIn("roof",source.roles)

    def test_mapped_decor_emitters_and_lens_materials_are_rejected(self):
        for name in ("headliner","mirror","light","lamp","doorcard","interior","trim","badge","decal","lens"):
            source = Scene()
            source.add(roof(),*pair(FRONT),name=name)
            self.assertFalse(source.recover())
        for options in ({"emissiveFactor":[0,.2,0]},{"emissiveTexture":{"index":0}},
                        {"alphaMode":"MASK"},{"alphaMode":"OPAQUE"},
                        {"extras":{"sourceShader":"vehicle_lights"}},
                        {"pbrMetallicRoughness":{"baseColorTexture":{"index":1}}}):
            source = Scene()
            source.add(roof(),*pair(FRONT))
            source.doc["materials"][0].update(options)
            self.assertFalse(source.recover())
        source = Scene()
        source.add(roof(),tags={"gta5LightChannel":4})
        self.assertFalse(source.recover())
        for row in ({"role":"interior"},{"role":"glass","emission":[1,1,1]}):
            source = Scene()
            source.rows = [row]
            source.add(roof())
            self.assertFalse(source.recover())

    def test_supported_transmission_and_source_glass(self):
        for props in ({"extensions":{"KHR_materials_transmission":{"transmissionFactor":.5}}},
                      {"extras":{"sourceShader":"vehicle_vehglass_inner"}}):
            source = Scene()
            source.doc["materials"] = [props]
            key = source.add(roof())
            self.assertEqual(source.recover()[key][0],"roof")

    def test_low_sheets_cross_body_pieces_and_open_surrounds_are_rejected(self):
        source = Scene()
        source.add(roof(.77),roof()+(0,.29,0))
        outer = roof()
        inner = outer.copy()
        inner[:,:2] *= .7
        ring = [(i,(i+1)%4,i+4,i+4,(i+1)%4,(i+1)%4+4) for i in range(4)]
        source.add(np.vstack([outer,inner]),faces=np.ravel(ring))
        across = np.vstack(pair(FRONT))
        source.add(across,faces=(*FACE,4,5,6,6,7,4,0,4,7))
        self.assertFalse(source.recover())
