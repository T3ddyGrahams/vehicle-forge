"""Cross the editor/compiled surface boundary without native fixtures."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import project
from glb_geometry import validate_links, validate_surfaces, rows
from document_loader import read_document
from gta5_import import publish_import


class SourceIntegration(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)

    def test_gta_import_and_legacy_reopen_share_safe_id_without_source_rename(self):
        from gta5_convert import make_project
        src=project.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.glb"
        for edition in ("Legacy","Enhanced"):
            info=dict(sourceModel="17roadster",edition=edition,
                      vehicle=dict(gameName="Roadster",handlingId="17ROADSTER"))
            p=make_project(src,info)
            self.assertEqual((p["model"],p["name"]),("roadster_17","Roadster"))
            self.assertEqual(p["gta5"]["sourceModel"],"17roadster")
            self.assertEqual(p["gta5"]["vehicle"]["handlingId"],"17ROADSTER")
            p["model"]=info["sourceModel"]
            p["identityOrigins"]["model"]="Inferred / display name"
            path=self.root/"old.vehicle"
            project.save(path,p)
            before=path.read_bytes()
            opened=read_document(path)[2]
            self.assertEqual(opened["model"],"roadster_17")
            self.assertEqual(opened["gta5"],info)
            self.assertEqual(path.read_bytes(),before)

    def test_import_publishes_only_a_complete_pair(self):
        for interrupt in (True,False):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                stage=Path(tmp)
                (stage/"vehicle.glb").write_bytes(b"geometry")
                data={"source":"vehicle.glb"}
                if interrupt:
                    with patch("project.save",side_effect=PermissionError), self.assertRaises(PermissionError):
                        publish_import(stage,data)
                    self.assertFalse(list(self.root.glob("gta5-*")))
                    continue
                target=publish_import(stage,data)
            self.assertEqual((target.parent/project.load(target)["source"]).read_bytes(),b"geometry")

    def test_failed_replace_preserves_edit_and_other_writers(self):
        path=self.root/"p.vehicle"
        project.save(path,{"v":1})
        sibling=self.root/"p.vehicle.tmp"
        sibling.write_bytes(b"independent")
        with patch.object(Path,"replace",side_effect=PermissionError), self.assertRaises(PermissionError):
            project.save(path,{"v":2})
        self.assertEqual(project.load(path),{"v":1})
        self.assertEqual(sibling.read_bytes(),b"independent")
        self.assertEqual(set(self.root.iterdir()),{path,sibling})

    def test_new_document_uses_one_read_and_never_reuses_previous_content(self):
        path=project.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.glb"
        with patch("document_loader.read_geometry_source",wraps=project.read_geometry_source) as read, \
             patch("project.read_geometry_source",side_effect=AssertionError("duplicate parse")):
            first=read_document(path,review=True)
            first[4]["meshes"].clear()
            self.assertTrue(read_document(path,review=True)[4]["meshes"])
            self.assertEqual(read.call_count,2)

    def test_surface_contract_before_preview_or_build(self):
        mat={"baseColorTexture":{"index":0}}
        attrs={"POSITION":0,"NORMAL":1}
        doc=dict(meshes=[dict(primitives=[dict(material=0,attributes=attrs)])],
                 materials=[dict(pbrMetallicRoughness=mat)],accessors=[dict(count=3),dict(count=2)],
                 textures=[dict(source=0)],images=[{}])
        with self.assertRaisesRegex(ValueError,"NORMAL count"):
            validate_links(doc)
        doc["accessors"][1]["count"]=3
        with self.assertRaisesRegex(ValueError,"TEXCOORD_0"):
            validate_surfaces(doc)
        attrs["TEXCOORD_0"]=1
        validate_links(doc)
        validate_surfaces(doc)
        mat["baseColorTexture"]["index"]=-1
        with self.assertRaisesRegex(ValueError,"invalid textures"):
            validate_links(doc)
        mat["baseColorTexture"]["index"]=0
        doc["textures"][0]["source"]=-1
        with self.assertRaisesRegex(ValueError,"invalid images"):
            validate_links(doc)

    def test_mesh_instancing_is_valid_reused_node_is_not(self):
        doc={"nodes":[{"mesh":0},{"mesh":0}],"meshes":[{"primitives":[]}],"scenes":[{"nodes":[0,1]}]}
        validate_links(doc)
        doc["nodes"][0]["children"]=[1]
        with self.assertRaisesRegex(ValueError,"separate nodes"):
            validate_links(doc)

    def test_dense_and_interleaved_offsets_are_equivalent(self):
        doc=dict(accessors=[dict(count=3,type="SCALAR",componentType=5121,bufferView=0,byteOffset=1)],
                 bufferViews=[dict(buffer=0,byteOffset=1,byteLength=4)])
        self.assertEqual(rows(doc,b"__abc",0,"SCALAR",(5121,)),[(97,),(98,),(99,)])
        doc["bufferViews"][0].update(byteLength=6,byteStride=2)
        self.assertEqual(rows(doc,b"__a_b_c",0,"SCALAR",(5121,)),[(97,),(98,),(99,)])
