"""Independent paint layers on synthetic Legacy and Enhanced vehicle records."""
from io import BytesIO
from pathlib import Path
import copy
import tempfile
import unittest
from unittest.mock import patch
import zlib

import numpy as np
from PIL import Image

from glb_geometry import read_geometry_source, validate_links
from gta5_convert import convert, models, sampler_key
from gta5_livery import select_links
from gta5_livery_source import attach, attachment_matrix, dictionary_layers, split_unmapped
from native_materials import parameter_hash
from scene_output import SceneOutput
from test_open_vehicle import Record, triangle


def fragment(enhanced, ink=None, uv=True, *, shader="vehicle_paint4", name="layer"):
    # The body uses an unassigned sampler, while the two swappable kits
    # deliberately use identical embedded keys with different colours.
    a = Record()
    a.data[:] = zlib.decompress(triangle(enhanced)[16:], wbits=-15)
    a.ref(5100+40,5200)
    a.put(5200,"16s",name.encode())
    if enhanced:
        a.put(928,"I",parameter_hash(shader))
        a.put(1000,"BB2xB",1,1,1)
        a.put(1008,"II",parameter_hash("DiffuseTex2"),0)
        a.ref(928+16,5000)
        a.ref(5000,5100)
    else:
        a.put(936,"I",parameter_hash(shader))
        a.put(1000,"B",0)
        a.ref(1008,5100)
        a.put(1016,"I",parameter_hash("DiffuseSampler2"))
    if ink is not None:
        a.ref(768+8,5300)
        a.vector(5300+48,5400,5100)
        if enhanced:
            a.put(5100+24,"HH3xB",2,2,28)
            a.ref(5100+56,5600)
        else:
            a.put(5100+80,"HH4xI",2,2,32)
            a.ref(5100+112,5600)
        a.put(5600,"4B",ink,100,30,127)
    if uv:
        a.put(1800 if not enhanced else 1804,"H",36)
        if enhanced:
            for i in range(3):
                a.put(2048+260+28+i,"B",16)
                a.put(2048+4*(28+i),"I",12+8*i)
        else:
            a.put(2048,"I4xQ",1 | 7 << 6,6 | 0x555 << 24)
        for i, xyz in enumerate(((0,0,0),(1,0,0),(0,1,0))):
            a.put(3072+36*i,"9f",*xyz,.1,.2,*xyz[:2],.6,.7)
    return a.resource(171 if enhanced else 162)


KEY = "car/stream/test.yft"


def pack(enhanced, **kwargs):
    return {KEY:fragment(enhanced,name="empty",**kwargs),
            "car/stream/a.yft":fragment(enhanced,15,shader="vehicle_paint3"),
            "car/stream/b.yft":fragment(enhanced,215,shader="vehicle_paint3"),
            "other/stream/a.yft":fragment(enhanced,200),
            "car/data/carvariations.meta":b"""<C><variationData><Item>
            <modelName>test</modelName><kits><Item>race_kit</Item></kits><colors><Item>
            <indices>0 1 2</indices><liveries><Item value="false"/><Item value="true"/></liveries>
            </Item></colors></Item></variationData></C>""",
            "car/data/carcols.meta":b"""<C><Kits><Item><kitName>race_kit</kitName>
            <visibleMods><Item><type>VMT_LIVERY_MOD</type><modelName>a</modelName></Item>
            <Item><type>VMT_LIVERY_MOD</type><modelName>b</modelName></Item>
            </visibleMods></Item></Kits></C>"""}


class LiverySource(unittest.TestCase):
    def read(self, files):
        with tempfile.TemporaryDirectory() as tmp, patch("gta5_convert.shared_files",return_value=[]):
            path = Path(tmp)/"source.glb"
            convert(files, KEY, path)
            return read_geometry_source(path)

    def test_isolated_embedded_kits_uvs_and_eligible_order(self):
        for enhanced in (False, True):
            with self.subTest(enhanced=enhanced):
                files = pack(enhanced)
                self.assertEqual([k for k,_ in models(files) if k.startswith("car/")], [KEY])
                doc, data = self.read(files)
                validate_links(doc)
                self.assertEqual(doc["extras"]["defaultLivery"],2)
                self.assertEqual(doc["extras"]["sourceLiveryVersion"],1)
                self.assertEqual(len(doc["meshes"]),1)
                p, = doc["meshes"][0]["primitives"]
                self.assertEqual(set(p["attributes"]), {"POSITION", "TEXCOORD_0", "TEXCOORD_1", "TEXCOORD_2"})
                opts = doc["materials"][0]["extras"]["liveries"]
                self.assertEqual([(o["name"],o["texCoord"]) for o in opts],[("a",1),("b",1)])
                for row, ink in zip(opts,(15,215),strict=True):
                    i = doc["textures"][row["index"]]["source"]
                    view = doc["bufferViews"][doc["images"][i]["bufferView"]]
                    offset = view["byteOffset"]
                    with Image.open(BytesIO(data[offset:offset+view["byteLength"]])) as image:
                        self.assertEqual(image.getpixel((0,0)),(ink,100,30,127))
                        self.assertEqual(image.getpixel((1,1)),(0,0,0,0))

    def test_multiple_conflicting_kits_preserve_plain_vehicle(self):
        files = pack(False)
        marker = "car/data/carcols.meta"
        kit = files[marker].split(b"<Kits>")[1].split(b"</Kits>")[0]
        files[marker] = (b"<C><Kits>" + kit + kit.replace(b">a<",b">conflict<")
                         + kit + b"</Kits></C>")
        doc, _ = self.read(files)
        self.assertNotIn("defaultLivery",doc["extras"])
        self.assertIn("conflicting",doc["extras"]["liveryWarnings"][0])

    def test_hash_and_enhanced_secondary_aliases(self):
        for name in ("DiffuseSampler2","DiffuseTex2","hash_0AD3A268"):
            self.assertEqual(sampler_key(name),"diffusesampler2")
        self.assertEqual(sampler_key("hash_12345678"),"hash_12345678")

    def test_missing_kit_or_wrong_edition_keeps_original_ordinals(self):
        for item in (b"bad",fragment(True,190)):
            files = pack(False)
            files["car/stream/a.yft"] = item
            doc, _ = self.read(files)
            options = doc["materials"][0]["extras"]["liveries"]
            self.assertEqual([o["sourceOrdinal"] for o in options],[2])
            self.assertEqual(doc["extras"]["defaultLivery"],1)
            self.assertIn("incompatible",doc["extras"]["liveryWarnings"][0])

    def test_no_guess_without_shader_or_uv_or_matching_kit(self):
        for opts in (dict(shader="vehicle_mesh"),dict(uv=False),{}):
            files = pack(False, **opts)
            if not opts:
                files["car/data/carvariations.meta"] = b"<C/>"
            doc, _ = self.read(files)
            self.assertNotIn("liveries",doc["materials"][0]["extras"])
            self.assertNotIn("defaultLivery",doc["extras"])

    def test_missing_option_does_not_hide_original_geometry(self):
        doc = dict(nodes=[dict(mesh=0,name="body")], materials=[dict(extras={"gta5LinkedModel":"badge"})],
                   meshes=[dict(primitives=[dict(extras={})])],extras={"liveryLinks":True})
        link = dict(material=0, extras=dict(gta5LiveryChoices=[1,2]))
        attach(doc,{0:[link]},[dict(turnOffBones=["body"],linkedModels=["badge"]),
                              dict(turnOffBones=["body"],linkedModels=["missing"])])
        saved = copy.deepcopy(doc)
        for option, expected in ((0,[0]),(1,[1]),(2,[0,1])):
            out = select_links(dict(doc), option)
            m = out["meshes"][0]
            self.assertEqual(list(m.get("_source_primitives",range(len(m["primitives"])))), expected)
            self.assertEqual(doc,saved)

    def test_zero_uv_subset_stays_on_original_base_and_shares_vertices(self):
        out = SceneOutput()
        doc = out.doc
        doc["materials"] = [dict(name="panel",extras=dict(liveries=[dict(index=1)]))]
        tri = np.arange(6).reshape(2,3)
        p = dict(attributes={"POSITION":1},material=0,extras={},indices=out.accessor(tri,"SCALAR",True))
        doc["meshes"] = [dict(primitives=[p])]
        self.assertTrue(split_unmapped(doc,out,{id(p):(tri,np.array([False,True]))}))
        primary, base = doc["meshes"][0]["primitives"]
        self.assertIs(primary["attributes"],base["attributes"])
        self.assertNotIn("liveries",doc["materials"][base["material"]]["extras"])
        self.assertEqual(doc["materials"][base["material"]]["extras"]["gta5UVBase"],0)
        self.assertEqual(base["extras"]["gta5UVSplit"],0)
        for part in (primary, base):
            self.assertEqual(doc["accessors"][part["indices"]]["count"],3)

    def test_linked_mesh_distinguishes_local_and_bind_space(self):
        joint = np.eye(4)
        joint[1,3] = 4
        points = np.array([[0,4,0],[1,5,0]])
        np.testing.assert_array_equal(attachment_matrix(joint,points,[points],np.eye(3)),np.eye(4))
        np.testing.assert_array_equal(attachment_matrix(joint,points-[0,4,0],[points],np.eye(3)),joint)
