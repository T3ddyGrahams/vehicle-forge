"""Synthetic CodeWalker manifests and shader groups. No game files required."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from glb_geometry import read_geometry_source
from gta5_convert import resources, source_samplers, TextureLookup, write_glb, xml
from native_materials import solid_png


class TextureResolutionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def manifest(self, files, sources=None):
        (self.directory/"textures.json").write_text(json.dumps(files))
        if sources is not None:
            (self.directory/"textureSources.json").write_text(json.dumps(sources))
        return TextureLookup(self.directory)

    def test_exact_name_precedes_hash_and_ambiguous_hash_is_never_guessed(self):
        # Both names have the same 32-bit JenkHash. The actual spelling disambiguates.
        lookup = self.manifest({"tex_23540":"0.dds","tex_27284":"1.dds","Panel":"2.dds"})
        self.assertEqual(lookup.lookup("tex_27284")["texture"],"tex_27284")
        self.assertEqual(lookup.lookup("hash_34c6a242"),
                         {"status":"ambiguous","candidates":["tex_23540","tex_27284"]})
        self.assertEqual(lookup.lookup("hash_10c1c125")["texture"],"panel")
        self.assertEqual(lookup.lookup("panel.dds")["texture"],"panel")
        self.assertEqual(lookup.lookup("pan")["status"],"missing")
        self.assertEqual(lookup.lookup("elsewhere/panel")["status"],"missing")

    def test_reverse_hash_requires_unique_source_across_all_slots(self):
        lookup = self.manifest({"hash_10c1c125.dds":"0.png","hash_34c6a242":"1.png"})
        lookup.register_requests(["panel", "panel.dds", "tex_23540", "tex_27284"])
        for name in ("panel", "panel.dds"):
            self.assertEqual(lookup.lookup(name)["texture"],"hash_10c1c125.dds")
        for name in ("tex_23540","tex_27284"):
            self.assertEqual(lookup.lookup(name)["status"],"ambiguous")
        lookup = self.manifest({"hash_34c6a242":"1.png", "tex_27284":"2.png"})
        lookup.register_requests(["tex_23540","tex_27284"])
        self.assertEqual(lookup.lookup("tex_27284")["texture"],"tex_27284")
        self.assertEqual(lookup.lookup("tex_23540")["status"],"ambiguous")
        self.assertEqual(lookup.lookup("folder/tex_27284")["status"],"missing")

    def test_stem_hash_for_dictionary_entries_with_dds_extension(self):
        lookup=self.manifest({"Panel.dds":"2.dds"})
        self.assertEqual(lookup.lookup("hash_10c1c125")["texture"],"panel.dds")

    def test_duplicates_in_one_dictionary_are_distinct_from_shadowing(self):
        lookup = self.manifest({"A":"0.dds","b":"1.dds","c":"2.dds","C":"3.dds"},
                               {"A":["model.yft","1.ytd"],"b":["1.ytd","1.ytd"]})
        self.assertEqual(lookup.lookup("a")["dictionary"],"model.yft")
        self.assertEqual(lookup.lookup("a")["shadowed"],["1.ytd"])
        for name in ("b","c"):
            self.assertEqual(lookup.lookup(name)["status"],"ambiguous")

    def test_declared_parent_chain_and_edition_precede_unrelated_dictionaries(self):
        model = "asset/dlc.rpf/stream/item.yft"
        meta = b"""<C><InitDatas><Item><modelName> ITEM </modelName><txdName> Alias </txdName>
          </Item></InitDatas><txdRelationships>
          <Item><child>alias</child><parent>item</parent></Item>
          <Item><child>item</child><parent>Shared</parent></Item>
          <Item><child>shared</child><parent>alias</parent></Item>
          </txdRelationships></C>"""
        for yft,ytd,other in [(171,5,13),(162,13,5)]:
            def data(version, payload):
                return b"RSC7"+struct.pack("<I",version)+payload
            files = {model:data(yft,b"model"),"asset/dlc.rpf/vehicles.meta":meta,
                     "asset/dlc.rpf/first/alias.ytd":data(other,b"wrong edition"),
                     "asset/dlc.rpf/second/alias.ytd":data(ytd,b"alias"),
                     "asset/dlc.rpf/third/item.ytd":data(ytd,b"item"),
                     "unrelated/dlc.rpf/stream/shared.ytd":data(ytd,b"sibling")}
            shared = {"a.ytd":data(ytd,b"optional"),"shared.ytd":data(ytd,b"parent")}
            with patch("gta5_convert.shared_files",return_value=[shared]):
                _,parts,_,_ = resources(files,model)
            self.assertEqual([x[8:] for x in parts.values()],[b"model",b"alias",b"item",b"parent",b"optional"])

    def test_no_silent_overwrite_of_competing_sampler_parameters(self):
        shader = xml(b"""<Item><Parameters>
          <Item name="SpecSampler" type="Texture"><Name>one</Name></Item>
          <Item name="SpecularTex" type="Texture"><Name>two</Name></Item>
        </Parameters></Item>""")
        with self.assertRaisesRegex(ValueError,"Conflicting GTA V texture references"):
            source_samplers(shader)

    def test_sampler_trace_survives_remapping_and_rejects_negative_shader_indices(self):
        self.manifest({"Panel":"0.png","tex_23540":"1.png","tex_27284":"2.png"})
        (self.directory/"0.png").write_bytes(solid_png((15,47,63,255)))
        root = xml(b"""<Fragment><Drawable><ShaderGroup><Shaders>
          <Item><Name>vehicle_mesh</Name><Parameters>
            <Item name="DiffuseSampler" type="Texture"><Name>discarded</Name></Item>
          </Parameters></Item>
          <Item><Name>vehicle_mesh</Name><Parameters>
            <Item name="DiffuseTex" type="Texture"><Name> PANEL.DDS </Name></Item>
            <Item name="SpecularTex" type="Texture"><Name>hash_34C6A242</Name></Item>
            <Item name="BumpTex" type="Texture"><Name>absent</Name></Item>
            <Item name="DetailSampler" type="Texture"><Name>Panel</Name></Item>
          </Parameters></Item></Shaders></ShaderGroup>
          <Skeleton><Bones><Item><Name>body</Name><Tag value="1"/><ParentIndex value="-1"/>
            <Translation x="0" y="0" z="0"/><Rotation x="0" y="0" z="0" w="1"/>
            <Scale x="1" y="1" z="1"/></Item></Bones></Skeleton>
          <DrawableModelsHigh><Item><HasSkin value="0"/><BoneIndex value="0"/><Geometries><Item>
            <ShaderIndex value="1"/><VertexBuffer><Layout><Position/><TexCoord0/></Layout>
              <Data>0 0 0 0 0  1 0 0 1 0  0 1 0 0 1</Data></VertexBuffer>
            <IndexBuffer><Data>0 1 2</Data></IndexBuffer>
          </Item></Geometries></Item></DrawableModelsHigh></Drawable></Fragment>""")
        out = self.directory/"test.glb"
        info = write_glb(root,self.directory,out,"test")
        doc,_ = read_geometry_source(out)
        self.assertEqual(info["missingTextures"],["absent"])
        self.assertEqual(info["ambiguousTextures"],["hash_34c6a242"])
        self.assertEqual(doc["meshes"][0]["primitives"][0]["material"],0)
        mat, = doc["materials"]
        self.assertEqual(mat["extras"]["sourceShaderIndex"],1)
        self.assertNotIn("specularTexture",mat["extras"])
        self.assertEqual(mat["pbrMetallicRoughness"]["baseColorTexture"]["index"],0)
        trace = mat["extras"]["samplerBindings"]
        self.assertEqual(trace["diffusesampler"],{"texture":"panel","status":"bound"})
        self.assertEqual(trace["specsampler"]["status"],"ambiguous")
        self.assertEqual(trace["bumpsampler"]["status"],"missing")
        self.assertEqual(trace["detailsampler"]["status"],"unused")
        root.find(".//ShaderIndex").set("value","-1")
        with self.assertRaisesRegex(ValueError,"Invalid YFT shader reference"):
            write_glb(root,self.directory,out,"test")
