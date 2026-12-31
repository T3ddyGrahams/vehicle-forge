"""Synthetic fixtures only. No external reader or original game inputs needed."""
import io
import os
import subprocess
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

import numpy as np
from gta5_archive import discover, rpf
from gta5_convert import models, resources, repair_normals, xml, write_glb
from glb_geometry import read_geometry_source


class ModImportTests(unittest.TestCase):
    def test_single_dlc_skips_tuning_fragments_but_manual_keeps_them(self):
        for version,edition in ((162,"Legacy"),(171,"Enhanced")):
            header=struct.pack("<4sI",b"RSC7",version)
            prefix="addon.zip/car/dlc.rpf/x64/"
            vehicle=prefix+"vehicles.rpf/coupe.yft"
            kit=prefix+"vehiclemods/coupe_mods.rpf/"
            files={vehicle:header+b"body",vehicle[:-4]+"_hi.yft":header+b"high",
                   kit+"coupe_wing_1.yft":header+b"wing",kit+"other_hi.yft":header+b"hood"}
            self.assertEqual(list(models(files)),[(vehicle,edition)])
            self.assertEqual(len(list(models(files,manual=True))),3)
            other=prefix+"vehicles.rpf/coupe_2.yft"
            files[other]=header+b"second"
            self.assertEqual(set(models(files)),{(vehicle,edition),(other,edition)})
            self.assertFalse(list(models({k:v for k,v in files.items() if k.startswith(kit)})))

    def test_stream_kits_are_scoped_and_vehicle_declarations_win(self):
        header=struct.pack("<4sI",b"RSC7",171)
        files={f"{pack}/stream/{name}.yft":header+(pack+name).encode()
               for pack,name in (("one","car"),("one","extra"),("one","trim"),
                                 ("one","road"),("two","extra"))}
        files["one/data/carcols.meta"]=b"""<C><Kits><Item>
          <visibleMods><Item><modelName> EXTRA </modelName></Item>
          <Item><modelName>road</modelName></Item></visibleMods>
          <linkMods><Item><modelName>trim</modelName></Item></linkMods>
          </Item></Kits></C>"""
        files["one/data/vehicles.meta"]=b"<C><InitDatas><Item><modelName>Road</modelName></Item></InitDatas></C>"
        files["two/data/carcols.meta"]=b"malformed"
        self.assertEqual({k for k,_ in models(files)},
                         {"one/stream/car.yft","one/stream/road.yft","two/stream/extra.yft"})
        self.assertEqual(len(list(models(files,manual=True))),5)

    @unittest.skipUnless(os.name == "nt", "Windows system tar")
    def test_rar_in_unicode_workspace(self):
        # Two uncompressed RAR4 members distinguish a literal label from a glob.
        def header(data):
            return struct.pack("<H", zlib.crc32(data) & 0xffff) + data

        def member(name, data):
            return header(struct.pack("<BHHIIBIIBBHI", 0x74, 0x8000, 32+len(name),
                                      len(data), len(data), 3, zlib.crc32(data), 0,
                                      20, 0x30, len(name), 0x81a4) + name) + data

        with tempfile.TemporaryDirectory(prefix="Forge [ß] (車) ") as folder:
            root = Path(folder)
            mod = root/"Mod (車).rar"
            mod.write_bytes(bytes.fromhex("526172211a0700")
                            + header(struct.pack("<BHHHI", 0x73, 0, 13, 0, 0))
                            + member(b"kit [2]/body.yft", b"first")
                            + member(b"kit 2/body.yft", b"second")
                            + header(struct.pack("<BHH", 0x7b, 0x4000, 7)))
            with patch("project.workspace_paths.root", return_value=root), \
                    patch("gta5_archive.subprocess.Popen", wraps=subprocess.Popen) as invoked:
                files = discover(mod)
            self.assertEqual(files, {"mod (車).rar/kit [2]/body.yft": b"first",
                                     "mod (車).rar/kit 2/body.yft": b"second"})
            self.assertFalse(list((root/"Jobs").iterdir()))
            self.assertEqual(invoked.call_count, 3)
            for call in invoked.call_args_list:
                command = call.args[0]
                system = Path(os.environ["SystemRoot"])/"System32"
                self.assertEqual(Path(command[0]), system/"tar.exe")
                self.assertEqual(call.kwargs["cwd"], system)
                self.assertEqual(command[2], "-")

    def test_incomplete_or_other_edition_base_does_not_hide_readable_high(self):
        high=struct.pack("<4sI",b"RSC7",171)+b"geometry"
        for base in (b"partial",struct.pack("<4sI",b"RSC7",162)+b"alternate"):
            files={"item.yft":base,"item_hi.yft":high}
            for manual in (False,True):
                self.assertIn(("item_hi.yft","Enhanced"),list(models(files,manual=manual)))
            self.assertEqual(resources(files,"item_hi.yft")[1]["model.yft"],high)
        files["item.yft"]=high
        self.assertEqual(list(models(files,manual=True)),[("item.yft","Enhanced")])

    def test_incomplete_containers_name_the_input_and_do_not_return_partial_results(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"mod.zip"
            path.write_bytes(b"partial")
            with self.assertRaisesRegex(ValueError,"mod.zip"):
                discover(path)
            names=b"\0sample.yft\0"
            header=struct.pack("<4sII4s",b"7FPR",2,len(names),b"OPEN")
            root=struct.pack("<4I",0,0x7fffff00,1,1)
            for raw in (b"7FPR",header+root+struct.pack("<4I",1+(8<<16),0x80000100,0,0)+names+bytes(512),
                        header+root+struct.pack("<4I",1+(0xffff<<16),0x800001ff,0,0)+names):
                with zipfile.ZipFile(path,"w") as archive:
                    archive.writestr("first.yft",b"partial")
                    archive.writestr("bad.rpf",raw)
                with self.assertRaisesRegex(ValueError,"bad.rpf"):
                    discover(path)

    def test_nested_dlc_and_editions(self):
        names = b"\0sample.yft\0"
        entries = struct.pack("<4I",0,0x7fffff00,1,1)
        entries += struct.pack("<4I",1+(16<<16),0x80000100,0xa0000000,0x20000000)
        data = struct.pack("<4sII4s",b"7FPR",2,len(names),b"OPEN")+entries+names
        data = data.ljust(512,b"\0")+bytes(16)
        nested = io.BytesIO()
        with zipfile.ZipFile(nested,"w") as archive:
            archive.writestr("dlc.rpf",data)
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)/"mod.zip"
            with zipfile.ZipFile(path,"w") as archive:
                archive.writestr("legacy/sub.zip",nested.getvalue())
                for name in ("two","two_hi","three"):
                    archive.writestr(name+".yft",struct.pack("<4sI",b"RSC7",171)+name.encode())
            files = discover(path)
            choices = list(models(files))
            self.assertEqual([v for _,v in choices],["Legacy","Enhanced","Enhanced"])
            self.assertEqual(resources(files,choices[0][0])[0],"sample")
        with self.assertRaises(ValueError):
            list(rpf(data.replace(b"OPEN",b"LOCK")))

    def test_identical_replacement_alias_and_orphan_high(self):
        yft=struct.pack("<4sI",b"RSC7",162)+b"geometry"
        files={"addon/dlc.rpf/model.yft":yft,"addon/dlc.rpf/model_hi.yft":yft,
               "addon/dlc.rpf/vehicles.meta":b"<root/>","addon/dlc.rpf/model.ytd":b"paint",
               "replace/alias.yft":yft,"replace/alias.ytd":b"paint","replace/other_hi.yft":yft}
        self.assertEqual(list(models(files)),[("addon/dlc.rpf/model.yft","Legacy")])
        self.assertEqual(len(list(models(files,manual=True))),3)
        files["replace/alias.ytd"]=b"another livery"
        self.assertEqual(len(list(models(files))),2)

    def test_matching_dlc_editions(self):
        files={}
        for edition in (162,171):
            root=f"{edition}/dlc.rpf/"
            files[root+"car.yft"]=struct.pack("<4sI",b"RSC7",edition)
            for meta in ("vehicles.meta","carvariations.meta"):
                files[root+meta]=b"<root/>"
        self.assertEqual(list(models(files)),[("171/dlc.rpf/car.yft","Enhanced")])
        files["162/dlc.rpf/carvariations.meta"]=b"<other/>"
        self.assertEqual(len(list(models(files))),2)

    @staticmethod
    def palette(index):
        return (f"<C><variationData><Item><modelName>item</modelName><colors><Item>"
                f"<indices>{index} 0 0 0</indices></Item></colors></Item></variationData></C>").encode()

    def test_equal_fragments_do_not_hide_distinct_package_metadata(self):
        for version in (162, 171):
            files = {}
            for i in (1, 2):
                prefix = f"{i}/dlc.rpf/"
                files[prefix+"item.yft"] = struct.pack("<4sI",b"RSC7",version)
                files[prefix+"vehicles.meta"] = b"<C/>"
                files[prefix+"carvariations.meta"] = self.palette(i)
            self.assertEqual(len(list(models(files))), 2)
            files["2/dlc.rpf/carvariations.meta"] = self.palette(1)
            self.assertEqual(len(list(models(files))), 1)

    def test_stream_sidecar_is_scoped_and_loose_replacement_cannot_borrow_a_dlc(self):
        from gta5_convert import variations
        for stream in ("stream/", "pack/stream/"):
            nested = stream.removesuffix("stream/")
            key = stream + "item.yft"
            files = {key:b"mesh", nested+"data/carvariations.meta":self.palette(24),
                     "other/dlc.rpf/carvariations.meta":self.palette(65)}
            self.assertEqual(variations(files,key,"item")[0]["indices"][0], 24)
        files = {"item.yft":b"mesh", "other/dlc.rpf/carvariations.meta":self.palette(65),
                 "other/dlc.rpf/vehicles.meta":b"<C><InitDatas><Item><modelName>item</modelName></Item></InitDatas></C>"}
        self.assertEqual(variations(files,"item.yft","item"), [])
        self.assertIsNone(resources(files,"item.yft")[2])

    def test_duplicate_variations_are_safe_but_conflicts_need_review(self):
        from gta5_convert import variations
        report = {}
        files = {"stream/item.yft":b"mesh", "carvariations.meta":self.palette(2),
                 "data/carvariations.meta":self.palette(2)}
        def read():
            return variations(files, "stream/item.yft", "item", dependencies=report)
        self.assertEqual(read()[0]["indices"][0], 2)
        self.assertFalse(report["conflictingVariations"])
        files["data/carvariations.meta"] = self.palette(3)
        self.assertEqual(read(), [])
        self.assertTrue(report["conflictingVariations"])

    def test_scoped_indicator_hint_reaches_glb_without_repainting_surfaces(self):
        from gta5_convert import convert
        def read_vehicle(parts, folder, **kwargs):
            (folder/"textures.json").write_text("{}")
            return self.surface_model(b"vehicle_lightsemissive", b"""
                <Item name="matDiffuseColor" x="0.1" y="0.2" z="0.3" w="1"/>
                <Item name="emissiveMultiplier" x="5" y="0" z="0" w="0"/>""")
        for version in (162, 171):
            root = f"{version}/dlc.rpf/"
            key = root+"x64/vehicles.rpf/item.yft"
            files = {key:struct.pack("<4sI",b"RSC7",version),
                     root+"data/carvariations.meta":self.palette(65).replace(b"</colors>",
                         b'</colors><lightSettings value="0"/>'),
                     root+"data/carcols.meta":b"""<C><Lights>
                         <Item><id value="23"/><indicator><color value="0xFFFF0000"/></indicator></Item>
                         <Item><id value="0"/><indicator><color value="0xffF2730C"/>
                         <intensity value="0.375"/></indicator></Item></Lights></C>""",
                     "other/dlc.rpf/carcols.meta":b"invalid"}
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp, \
                    patch("gta5_reader.read_vehicle", side_effect=read_vehicle), \
                    patch("gta5_convert.shared_files", return_value=[]):
                dest = Path(tmp)/"source.glb"
                info = convert(files, key, dest)
                doc, _ = read_geometry_source(dest)
                expected = {"color":[242,115,12], "intensity":.375}
                self.assertEqual(info["sourceIndicator"], expected)
                self.assertEqual(doc["extras"]["sourceIndicator"], expected)
                self.assertEqual(info["colorVariations"][0]["indices"][0], 65)
                del files[root+"data/carcols.meta"]
                control = Path(tmp)/"unresolved.glb"
                self.assertNotIn("sourceIndicator", convert(files, key, control))
                unchanged, _ = read_geometry_source(control)
                self.assertNotIn("sourceIndicator", unchanged["extras"])
                self.assertEqual(doc["materials"], unchanged["materials"])
                self.assertEqual(doc["meshes"], unchanged["meshes"])

    def test_general_indicator_needs_unique_model_setting_and_light(self):
        from gta5_convert import _indicator_hints, package_scope
        scope = package_scope("pack/stream/item.yft")
        model = b'<Item><modelName> ITEM </modelName><lightSettings value="92"/></Item>'
        other = b'<Item><modelName>another</modelName><lightSettings value="0"/></Item>'
        color = b'<color value="0xFFfa1000"/>'
        lamp = b'<indicator>'+color+b'<intensity value="4.375"/></indicator>'
        target = b'<Item><id value="92"/>'+lamp+b'</Item>'
        def hints(entries=model, rows=target, extra=None):
            files = {"pack/data/carvariations.meta":b"<C><variationData>"+other+entries+b"</variationData></C>",
                     "pack/data/carcols.meta":b"<C><Lights>"+rows+b"</Lights></C>",
                     "pack/stream/other/dlc.rpf/carcols.meta":b"<C><Lights>"+target+b"</Lights></C>"}
            files.update(extra or {})
            return _indicator_hints(files, scope).get("item")
        self.assertEqual(hints(), ((250,16,0), 4.375))
        for entries in (b"", model*2, model+model.replace(b"92",b"93"),
                        model.replace(b"92",b"0"), model.replace(b"92",b""),
                        model.replace(b"92",b"-92"), model.replace(b"92",b"9.2")):
            with self.subTest(entries=entries):
                self.assertIsNone(hints(entries=entries))
        for rows in (b"", target*2, target.replace(b"92", b"3"), target.replace(color, color*2),
                     target.replace(lamp, lamp*2), target.replace(b"indicator", b"tailLight"),
                     target.replace(b"fa1000",b"xyz"),target.replace(b"0xFF", b"0x")):
            with self.subTest(rows=rows):
                self.assertIsNone(hints(rows=rows))
        self.assertIsNone(hints(extra={"pack/carcols.meta":b"malformed"}))
        self.assertIsNone(hints(extra={"pack/carcols.meta":b"<C><Lights>"+target+b"</Lights></C>"}))
        for invalid in (b"-1",b"bad",b"NaN",b"1e500",b""):
            self.assertEqual(hints(rows=target.replace(b"4.375",invalid)), ((250,16,0),None))
        self.assertEqual(hints(rows=target.replace(color,color+b'<intensity value="3"/>')), ((250,16,0),None))
        self.assertEqual(hints(rows=target.replace(b"4.375",b"0")), ((250,16,0),0.))

    def test_indicator_differences_keep_real_choices_but_not_unrelated_kits(self):
        for versions in ((162,162),(162,171)):
            files = {}
            for i,version in enumerate(versions):
                prefix = f"{i}/dlc.rpf/"
                files[prefix+"item.yft"] = struct.pack("<4sI",b"RSC7",version)
                files[prefix+"vehicles.meta"] = b"<C/>"
                files[prefix+"carvariations.meta"] = (b"<C><variationData><Item><modelName>item</modelName>"
                                                     b'<lightSettings value="4"/></Item></variationData></C>')
                files[prefix+"carcols.meta"] = (b"<C><Kits>"+str(i).encode()+b"</Kits><Lights>"
                    b'<Item><id value="4"/><indicator><color value="0xFFFF7711"/></indicator></Item></Lights></C>')
            with self.subTest(versions=versions):
                self.assertEqual(len(list(models(files))),1)
                other = "1/dlc.rpf/carcols.meta"
                files[other] = files[other].replace(b"FF7711", b"FF1122")
                self.assertEqual(len(list(models(files))),2)

    def test_dependency_evidence_uses_only_declared_same_edition_inputs(self):
        from unittest.mock import patch
        from gta5_convert import convert
        for yft, ytd in ((162,13),(171,5)):
            key = "owner/stream/item.yft"
            files = {key:struct.pack("<4sI",b"RSC7",yft),
                     "owner/data/vehicles.meta": b"""<C><InitDatas><Item><modelName>item</modelName>
                         <txdName>skin</txdName><handlingId>road</handlingId></Item></InitDatas>
                         <txdRelationships><Item><child>skin</child><parent>up</parent></Item></txdRelationships></C>""",
                     "owner/stream/skin.ytd":struct.pack("<4sI",b"RSC7",ytd),
                     "owner/stream/up.ytd":struct.pack("<4sI",b"RSC7",18-ytd),
                     "sibling/stream/up.ytd":struct.pack("<4sI",b"RSC7",ytd)+b"outside"}
            with tempfile.TemporaryDirectory() as temp, patch("gta5_reader.read_vehicle"), \
                    patch("gta5_convert.write_glb",side_effect=lambda *args, source: {}), \
                    patch("gta5_convert.shared_files",return_value=[]) as shared:
                def report():
                    return convert(files,key,Path(temp)/"item.glb")["sourceDependencies"]
                pending = report()
                self.assertEqual(pending["metadata"], "matched")
                self.assertEqual(pending["missingDictionaries"], ["up.ytd"])
                self.assertEqual(pending["missingHandling"], "road")
                shared.return_value = [{"up.ytd":files["sibling/stream/up.ytd"]}]
                files["owner/data/handling.meta"] = b"<C><HandlingData><Item><handlingName> ROAD </handlingName></Item></HandlingData></C>"
                resolved = report()
                self.assertEqual(resolved["missingDictionaries"], [])
                self.assertIsNone(resolved["missingHandling"])
                del files["owner/data/vehicles.meta"]
                self.assertEqual(report()["metadata"], "replacement-or-incomplete")

    def test_shared_wheel_requires_matching_disc_and_scale_across_axles(self):
        from gta5_convert import wheel_instances
        names=["wheel_"+c for c in ("lf","rf","lr","rr")]
        row=xml(b'<Item><wheelScale value=".3"/><wheelScaleRear value=".3"/></Item>')
        discs={i:np.array([.241,.7,.7]) for i in range(4)}
        discs[3][0]=.24
        self.assertEqual(wheel_instances(names,{0:[1]},discs,row),{1:0,2:0,3:0})
        self.assertEqual(wheel_instances(names,{0:[1],2:[2]},discs,row),{1:0,3:2})
        self.assertEqual(wheel_instances(names,{0:[1]},discs,None),{1:0})
        discs[2][0]=.4
        self.assertNotIn(2,wheel_instances(names,{0:[1]},discs,row))
        row.find("wheelScaleRear").set("value",".4")
        self.assertEqual(wheel_instances(names,{0:[1]},discs,row),{1:0})

    def test_reject_traversal(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)/"mod.zip"
            with zipfile.ZipFile(path,"w") as archive:
                archive.writestr("../outside.ytd",b"test")
            with self.assertRaises(ValueError):
                discover(path)

    def test_associated_handling_and_dictionary(self):
        files = {"mod/car.yft":b"base","mod/car_hi.yft":b"high","mod/shared.ytd":b"texture",
                 "mod/vehicles.meta":b"<C><InitDatas><Item><modelName>CAR</modelName><txdName>shared</txdName><handlingId>H</handlingId></Item></InitDatas></C>",
                 "mod/handling.meta":b'<C><HandlingData><Item><handlingName>h</handlingName><fMass value="1700"/></Item></HandlingData></C>'}
        _,parts,_,handling = resources(files,"mod/car.yft")
        self.assertEqual(parts,{"model.yft":b"high","1.ytd":b"texture"})
        self.assertEqual(handling,{"fMass":1700})

    def test_source_paint_channels_and_glass(self):
        from gta5_convert import source_surface, variations
        files={"one/dlc.rpf/carvariations.meta":b"<C><variationData><Item><modelName>item</modelName><colors><Item><indices>134 2 0 0</indices></Item></colors></Item></variationData></C>"}
        self.assertEqual(variations(files,"one/dlc.rpf/a/item.yft","item")[0]["indices"],[134,2,0,0])
        self.assertEqual(variations(files,"two/dlc.rpf/a/item.yft","item"),[])
        shader=xml(b'<Item><Name>vehicle_paint1</Name><Parameters><Item name="matDiffuseColor" type="Vector" x="2" y="1" z="1" w="0"/><Item name="specularFalloffMult" type="Vector" x="50"/></Parameters></Item>')
        pbr={}
        mat={"extras":{},"pbrMetallicRoughness":pbr}
        source_surface(shader,mat,True,False)
        self.assertNotIn("baseColorFactor",pbr)
        self.assertEqual(mat["extras"]["paintSelector"]["x"],"2")
        self.assertAlmostEqual(pbr["roughnessFactor"],(2/52)**.25)
        shader.find("Parameters/Item").set("x","0.25")
        pbr["baseColorFactor"]=[1,1,1,.4]
        source_surface(shader,mat,False,True)
        self.assertEqual(pbr["baseColorFactor"],[.25,1,1,.4])

    def test_repair_only_invalid_normals(self):
        normals = np.array([[0.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
        out = repair_normals(np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]]),np.arange(3),normals)
        np.testing.assert_array_equal(out[0],[0,0,1])
        np.testing.assert_array_equal(out[1:],normals[1:])

    @staticmethod
    def surface_model(kind,parameters):
        return xml(b"""<Fragment><Drawable>
        <ShaderGroup><Shaders><Item><Name>%s</Name><Parameters>
        %s
        </Parameters></Item></Shaders></ShaderGroup>
        <Skeleton><Bones><Item><Name>body</Name><Tag value="1"/><ParentIndex value="-1"/>
        <Translation x="0" y="0" z="0"/><Rotation x="0" y="0" z="0" w="1"/>
        <Scale x="1" y="1" z="1"/></Item></Bones></Skeleton>
        <DrawableModelsHigh><Item><HasSkin value="0"/><BoneIndex value="0"/><Geometries><Item>
        <ShaderIndex value="0"/><VertexBuffer><Layout><Position/><Normal/><TexCoord0/></Layout>
        <Data>0 0 0 0 0 0 0 0  1 0 0 0 0 1 1 0  0 1 0 0 0 1 0 1</Data></VertexBuffer>
        <IndexBuffer><Data>0 1 2</Data></IndexBuffer>
        </Item></Geometries></Item></DrawableModelsHigh></Drawable></Fragment>""" % (kind,parameters))

    def test_vehicle_tint_round_trips_as_metadata_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"textures.json").write_text("{}")
            control = None
            for i, (field, expected) in enumerate((
                (b"", None),
                (b'<diffuseTint value="0x001122ab"/>', "0x001122ab"),
                (b"<diffuseTint> 0X00FFFFFF </diffuseTint>", "0X00FFFFFF"),
                (b'<diffuseTint value="bad"/>', None),
                (b'<diffuseTint value="0x00112233"/>' * 2, None),
            )):
                with self.subTest(field=field):
                    dest = folder/f"item-{i}.glb"
                    row = xml(b"<Item><gameName>Test</gameName>"+field+b"</Item>")
                    model = self.surface_model(b"vehicle_vehglass", b"")
                    extras = write_glb(model, folder, dest, "item", row=row)
                    doc, _ = read_geometry_source(dest)
                    self.assertEqual(doc["extras"]["vehicle"], extras["vehicle"])
                    self.assertEqual(extras["vehicle"]["gameName"], "Test")
                    self.assertEqual(extras["vehicle"].get("diffuseTint"), expected)
                    if control is None:
                        control = doc["materials"]
                    self.assertEqual(doc["materials"], control)

    def test_serialized_glb(self):
        root = self.surface_model(b"vehicle_paint1",
            b'<Item name="matDiffuseColor" type="Vector" x="2" y="1" z="1" w="0"/>')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"textures.json").write_text("{}")
            dest = folder/"car.glb"
            write_glb(root,folder,dest,"car",colors=[{"indices":[36,2,0,0]}])
            doc,_ = read_geometry_source(dest)
            self.assertEqual(doc["extras"]["resolvedPaint"][0]["srgb"],"802800")
            from native_materials import srgb
            rgba=doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"]
            self.assertEqual(list(map(srgb,rgba)),[128,40,0,255])
            self.assertEqual(doc["accessors"][0]["min"],[0,0,-1])
            self.assertEqual(doc["nodes"][0]["name"],"body")
            self.assertEqual(doc["meshes"][0]["primitives"][0]["material"],0)

    def test_paint_control_alias_uses_dictionary_identity_not_colour_or_filename(self):
        from native_materials import parameter_hash,solid_png
        for data in ([255,255,255,255],[0,255,255,255],[0,0,0,255]):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder/"mask.png").write_bytes(solid_png(data))
                (folder/"art.png").write_bytes(solid_png([22,35,38,77]))
                (folder/"textures.json").write_text('{"mask":"mask.png","art_specmap_label":"art.png"}')
                for diffuse in ("hash_%08x"%parameter_hash("mask"), "art_specmap_label"):
                    root=self.surface_model(b"vehicle_paint1",
                        b'<Item name="matDiffuseColor" type="Vector" x="2" y="1" z="1" w="0"/>'
                        b'<Item name="DiffuseTex" type="Texture"><Name>'+diffuse.encode()+b'</Name></Item>'
                        b'<Item name="SpecularTex" type="Texture"><Name>mask</Name></Item>')
                    dest = folder/(diffuse+".glb")
                    write_glb(root,folder,dest,"car",colors=[{"indices":[36,2,0,0]}])
                    doc,_=read_geometry_source(dest)
                    material=doc["materials"][0]
                    self.assertEqual(material["extras"]["resolvedPaint"]["srgb"],"802800")
                    self.assertIn("specularTexture",material["extras"])
                    self.assertEqual("baseColorTexture" in material["pbrMetallicRoughness"],
                                     diffuse=="art_specmap_label")
                    self.assertEqual(doc["extras"]["missingTextures"],[])

    def test_black_diffuse_keeps_independent_specular_and_normal_inputs(self):
        from native_materials import solid_png
        from gta5_surface import native_surface, normal_xy
        from PIL import Image
        from material_sources import image_bytes
        root = self.surface_model(b"vehicle_tire", b"""
        <Item name="DiffuseSampler" type="Texture"><Name>dark</Name></Item>
        <Item name="SpecSampler" type="Texture"><Name>shine</Name></Item>
        <Item name="BumpSampler" type="Texture"><Name>detail</Name></Item>
        <Item name="specularIntensityMult" type="Vector" x="0.5"/>
        <Item name="specMapIntMask" type="Vector" x="1" y="0" z="0"/>
        <Item name="specularFalloffMult" type="Vector" x="180"/>
        <Item name="specularFresnel" type="Vector" x="0.75"/>
        <Item name="bumpiness" type="Vector" x="0.4"/>""")
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/"textures.json").write_text('{"dark":"a.png","shine":"b.png","detail":"c.png"}')
            for name,rgb in (("a",(0,0,0)),("b",(90,203,33)),("c",(120,140,251))):
                (folder/(name+".png")).write_bytes(solid_png([*rgb,255]))
            dest=folder/"sample.glb"
            write_glb(root,folder,dest,"sample")
            doc,data=read_geometry_source(dest)
            m=doc["materials"][0]
            pbr=m["pbrMetallicRoughness"]
            def read(ref):
                img=doc["images"][doc["textures"][ref["index"]]["source"]]
                return image_bytes(dest,doc,data,img)[0]
            def pixels(ref):
                with Image.open(io.BytesIO(read(ref))) as im:
                    return im.convert("RGBA").tobytes()
            self.assertEqual(pixels(pbr["baseColorTexture"]),bytes((0,0,0,255))*16)
            self.assertEqual(pbr["metallicFactor"],0)
            self.assertAlmostEqual(pbr["roughnessFactor"],(2/182)**.25)
            surface=m["_gtaSurface"]
            self.assertEqual(pixels(surface["map"]),bytes((90,203,33,255))*16)
            constants,scalar=native_surface(surface,pbr["roughnessFactor"])
            self.assertIsNone(scalar)
            self.assertEqual(constants,dict(specMapIntMask=(.5,0,0),fresnel=(.75,),bumpiness=(.4,)))
            with Image.open(io.BytesIO(normal_xy(read(m["normalTexture"])))) as im:
                self.assertEqual(im.getpixel((0,0)),(120,140,0,255))

    def test_transparent_padding_does_not_discard_real_normals(self):
        from gta5_surface import normal_xy
        from PIL import Image
        tile=Image.new("RGBA",(4,4))
        tile.putpixel((1,2),(96,155,243,210))
        buf=io.BytesIO()
        tile.save(buf,"PNG")
        with Image.open(io.BytesIO(normal_xy(buf.getvalue()))) as image:
            self.assertEqual(image.getpixel((1,2)),(96,155,0,255))
            self.assertEqual(image.getpixel((0,0)),(128,128,0,255))

    def test_missing_specular_uses_only_same_source_data_and_respects_zero(self):
        from gta5_surface import resolve_surfaces, native_surface
        from automotive import classify
        material=dict(extras=dict(sourceShader="vehicle_mesh",samplers={"specsampler":"detail"},
                                  vectors={"reflectivePower":{"x":"0.45"}}))
        doc=dict(asset={"generator":"Vehicle Forge"},extras={"sourceModel":"example"},
                 textures=[{"source":0}],materials=[material])
        resolve_surfaces(doc)
        surface=material["_gtaSurface"]
        self.assertIn("Missing source specular texture detail",classify(material)["notes"])
        self.assertEqual(native_surface(surface,.65),({},(.45,.65)))
        self.assertEqual(native_surface(dict(surface,intensity=0),.5)[1],(0,.5))
        doc["materials"].append(dict(extras=dict(samplers={"diffusesampler":"detail"}),
                                     pbrMetallicRoughness=dict(baseColorTexture={"index":0})))
        resolve_surfaces(doc)
        self.assertEqual(material["_gtaSurface"]["map"],{"index":0})
        del material["_gtaSurface"]
        doc["asset"]["generator"]="independent glTF"
        resolve_surfaces(doc)
        self.assertNotIn("_gtaSurface",material)

    def test_exact_missing_neutral_sampler_survives_reload_without_replacing_authored_values(self):
        import copy
        from gta5_surface import resolve_surfaces
        source=dict(asset={"generator":"Vehicle Forge"},extras={"sourceModel":"example"},materials=[
            dict(name="unrelated",extras=dict(sourceShader="vehicle_detail2",samplers={"diffusesampler":"Black.dds"},
                 samplerBindings={"diffusesampler":{"status":"missing"}},
                 vectors={"specularIntensityMult":{"x":"0.32"}}))])
        def resolve(doc):
            resolve_surfaces(doc)
            return doc["materials"][0]
        doc=copy.deepcopy(source)
        m=resolve(doc)
        self.assertEqual(m["pbrMetallicRoughness"]["baseColorFactor"],[0.,0.,0.,1.])
        self.assertAlmostEqual(m["_gtaSurface"]["intensity"],.32)
        binding=m["extras"]["samplerBindings"]["diffusesampler"]
        self.assertEqual(binding["status"],"missing")
        self.assertIn("approximation",binding)
        before=copy.deepcopy(doc)
        resolve(doc)
        self.assertEqual(doc,before)
        for key in ("ambiguous","bound","unused"):
            doc=copy.deepcopy(source)
            doc["materials"][0]["extras"]["samplerBindings"]["diffusesampler"]["status"]=key
            self.assertNotIn("baseColorFactor",resolve(doc)["pbrMetallicRoughness"])
        for shader,sampler in [("vehicle_paint1","black"),("vehicle_vehglass","black"),
                               ("vehicle_mesh","tyre_black"),("vehicle_mesh","black_metal"),
                               ("vehicle_lightsemissive","black"),("vehicle_detail2","hash_705337f2")]:
            doc=copy.deepcopy(source)
            doc["materials"][0]["extras"].update(sourceShader=shader,samplers={"diffusesampler":sampler})
            self.assertNotIn("baseColorFactor",resolve(doc).get("pbrMetallicRoughness",{}))
        for pbr in ({"baseColorTexture":{"index":0}},{"baseColorFactor":[1.,1.,1.,.4]}):
            doc=copy.deepcopy(source)
            doc["materials"][0]["pbrMetallicRoughness"]=copy.deepcopy(pbr)
            self.assertEqual(resolve(doc)["pbrMetallicRoughness"],pbr)
        doc=copy.deepcopy(source)
        doc["asset"]["generator"]="independent glTF"
        self.assertNotIn("pbrMetallicRoughness",resolve(doc))

    def test_source_light_color_strength_and_channel_survive_glb(self):
        root = xml(b"""<Fragment><Drawable>
        <ShaderGroup><Shaders><Item><Name>vehicle_lightsemissive</Name><Parameters>
        <Item name="matDiffuseColor" type="Vector" x="0.5" y="0" z="0" w="0"/>
        <Item name="emissiveMultiplier" type="Vector" x="3" y="0" z="0" w="0"/>
        </Parameters></Item></Shaders></ShaderGroup>
        <Skeleton><Bones><Item><Name>body</Name><Tag value="1"/><ParentIndex value="-1"/>
        <Translation x="0" y="0" z="0"/><Rotation x="0" y="0" z="0" w="1"/>
        <Scale x="1" y="1" z="1"/></Item></Bones></Skeleton>
        <DrawableModelsHigh><Item><HasSkin value="0"/><BoneIndex value="0"/><Geometries><Item>
        <ShaderIndex value="0"/><VertexBuffer><Layout><Position/><Colour0/></Layout>
        <Data>0 0 0 255 255 255 3  1 0 0 255 255 255 3  0 1 0 255 255 255 3</Data></VertexBuffer>
        <IndexBuffer><Data>0 1 2</Data></IndexBuffer>
        </Item></Geometries></Item></DrawableModelsHigh></Drawable></Fragment>""")
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/"textures.json").write_text("{}")
            target=folder/"generic.glb"
            write_glb(root,folder,target,"generic")
            doc,_=read_geometry_source(target)
            primitive=doc["meshes"][0]["primitives"][0]
            self.assertEqual(primitive["extras"]["gta5LightChannel"],3)
            material=doc["materials"][primitive["material"]]
            self.assertEqual(material["emissiveFactor"],[.5,0,0])
            self.assertEqual(material["pbrMetallicRoughness"]["baseColorFactor"],[.5,0,0,1])
            self.assertEqual(material["extensions"]["KHR_materials_emissive_strength"]["emissiveStrength"],3)
            from automotive import plan
            self.assertEqual(plan(doc)[0]["emission"],[1.5,0,0])

    def test_selects_first_lod_with_real_triangles(self):
        from copy import deepcopy
        for empty in ("shell", "flat", "visible"):
            with self.subTest(high=empty), tempfile.TemporaryDirectory() as tmp:
                root = self.surface_model(b"vehicle_lightsemissive",b"")
                draw = root.find("Drawable")
                high = draw.find("DrawableModelsHigh")
                low = deepcopy(high)
                low.tag = "DrawableModelsVeryLow"
                draw.append(low)
                geom = high.find("Item/Geometries")
                if empty == "shell":
                    geom.clear()
                elif empty == "flat":
                    geom.find("Item/IndexBuffer/Data").text = "0 1 1"
                else:
                    values = geom.find("Item/VertexBuffer/Data")
                    values.text = values.text.replace("1 0 0 0 0 1 1 0", "2 0 0 0 0 1 1 0")
                folder = Path(tmp)
                (folder/"textures.json").write_text("{}")
                dest = folder/"model.glb"
                write_glb(root,folder,dest,"source")
                doc,_ = read_geometry_source(dest)
                primitive, = doc["meshes"][0]["primitives"]
                a = doc["accessors"][primitive["attributes"]["POSITION"]]
                self.assertEqual(a["max"][0],2 if empty=="visible" else 1)

    def test_missing_lamp_uv_does_not_change_other_surfaces(self):
        from copy import deepcopy
        from native_materials import solid_png
        from automotive import plan
        root = self.surface_model(b"vehicle_lightsemissive", b"""
        <Item name="DiffuseSampler" type="Texture"><Name>mask</Name></Item>
        <Item name="BumpSampler" type="Texture"><Name>relief</Name></Item>""")
        geoms = root.find("Drawable/DrawableModelsHigh/Item/Geometries")
        other = deepcopy(geoms[0])
        other.find("VertexBuffer/Layout/TexCoord0").tag = "TexCoord1"
        geoms.append(other)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"textures.json").write_text('{"mask":"a.png","relief":"b.png"}')
            for name,col in (("a",[255,250,242,255]),("b",[128,128,255,255])):
                (folder/(name+".png")).write_bytes(solid_png(col))
            dest=folder/"model.glb"
            write_glb(root,folder,dest,"source")
            doc,_ = read_geometry_source(dest)
        a,b = doc["meshes"][0]["primitives"]
        self.assertIn("TEXCOORD_1", b["attributes"])
        self.assertNotIn("TEXCOORD_0", b["attributes"])
        left,right = [doc["materials"][p["material"]] for p in (a,b)]
        self.assertIn("emissiveTexture",left)
        self.assertIn("normalTexture",left)
        self.assertNotIn("emissiveTexture",right)
        self.assertNotIn("normalTexture",right)
        self.assertNotIn("baseColorTexture",right["pbrMetallicRoughness"])
        self.assertFalse(any(plan(doc)[b["material"]]["emission"]))
        self.assertEqual(right["extras"]["unmappedEmission"],left["emissiveFactor"])
        for name,field in (("diffusesampler","emissiveTexture"),("bumpsampler","normalTexture")):
            binding = right["extras"]["samplerBindings"][name]
            self.assertEqual(binding["status"],"retained")
            self.assertEqual(binding["textureIndex"],left[field]["index"])
            self.assertEqual(left["extras"]["samplerBindings"][name]["status"],"bound")

    def test_directional_lens_split_preserves_associated_vertices(self):
        from gta5_convert import lamp_sections
        a = np.array([[0,1,-1.7],[1,1,-1.8],[0,2,-1.9]])
        b = a * [1,1,-2]
        order = np.array([4,3,7,9,2,8])
        indices = np.array([0,2,1,3,4,5])
        for channel in (14,15):
            parts = list(lamp_sections(channel,np.vstack((a,b)),order,indices))
            self.assertEqual([p[3] for p in parts],["daytime",""])
            for i,(used,xyz,faces,_) in enumerate(parts):
                original = indices[i*3:i*3+3]
                np.testing.assert_array_equal(used[faces], order[original])
                np.testing.assert_array_equal(xyz[faces],np.vstack((a,b))[original])
        shared, = lamp_sections(14,np.vstack((a,b)),order,np.array([0,2,1,1,2,3,3,4,5]))
        self.assertEqual(len(shared[0]), 6)

    def test_channels_split_shared_light_shader(self):
        from gta5_convert import lamp_channels, lamp_role
        ids = np.repeat([1, 3, 5, 9, 12, 14],3)
        colours = np.column_stack((np.ones((len(ids),3)),ids))
        faces = np.arange(len(ids)).reshape(-1,3)
        channels = lamp_channels({"Colour0":colours},faces)
        self.assertEqual([lamp_role(v,True) for v in channels],
                         ["headlight","taillight","indicator","brakelight","reverse","daytime"])
        self.assertEqual(lamp_role(14,False),"")
        colours[0,3] = 4
        self.assertEqual(lamp_channels({"Colour0":colours},faces)[0],0)

    def test_neutral_mask_without_tinting_colored_lights(self):
        from PIL import Image
        from material_pixels import neutral_emission
        a = Image.new("RGBA",(20,20),(191,190,191,148))
        a.putpixel((0,0),(99,111,125,17))
        mask = neutral_emission(a)
        r,g,b,alpha=mask.split()
        self.assertEqual(r.tobytes(),g.tobytes())
        self.assertEqual(g.tobytes(),b.tobytes())
        self.assertEqual(alpha.tobytes(),a.getchannel("A").tobytes())
        for color in [(255,0,0),(220,140,10),(100,70,200),(190,200,212)]:
            self.assertIsNone(neutral_emission(Image.new("RGB",(8,8),color)))

    def test_dictionary_matches_selected_edition_and_package(self):
        key="a/dlc.rpf/item.yft"
        files={key:struct.pack("<4sI",b"RSC7",171),
               "a/dlc.rpf/item.ytd":struct.pack("<4sI",b"RSC7",13),
               "b/dlc.rpf/item.ytd":struct.pack("<4sI",b"RSC7",5)}
        self.assertEqual(resources(files,key)[1],{"model.yft":files[key]})

    def test_sibling_packages_and_shared_dictionary(self):
        import os
        from unittest.mock import patch
        files = {"multi/stream/sample.yft":b"RSC7"+struct.pack("<I",162),
                 "other/dlc.rpf/vehicles.meta":b"<Other/>",
                 "multi/vehicles.meta":b"<C><residentTxd>common</residentTxd></C>"}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"VEHICLE_FORGE_GTAV_TEXTURES":tmp}):
            root=Path(tmp)
            texture=b"RSC7"+struct.pack("<I",13)
            (root/"common.ytd").write_bytes(texture)
            (root/"other.ytd").write_bytes(b"RSC7"+struct.pack("<I",5))
            parts=resources(files,"multi/stream/sample.yft")[1]
            self.assertEqual(list(parts.values()),[files["multi/stream/sample.yft"],texture])

    def test_only_rank_known_unedited_channels(self):
        from vehicle_lighting import prefer_source_channels
        doc = {"asset":{"generator":"Vehicle Forge"}, "nodes":[{"mesh":0}],
               "meshes":[{"primitives":[{"material":i,"extras":{"gta5LightChannel":c}}
                                        for i,c in enumerate([9,11])]}],
               "materials":[{"name":"stop"},{"name":"third"}]}
        lamps={f"0:{i}:0":dict(role="brake",side="left",material=i) for i in range(2)}
        regions={k:[1,2,3] for k in lamps}
        rank=lambda manual,overrides:prefer_source_channels(doc,lamps,regions,manual,overrides)
        self.assertEqual(list(rank({},{})),["0:0:0"])
        self.assertEqual(rank({},{"third":"light"}),lamps)
        self.assertEqual(rank({"x":((0,1),1,[],{})},{}),lamps)
        doc["asset"].clear()
        self.assertEqual(rank({},{}),lamps)

    def test_wrapped_uv_mask_keeps_colored_regions(self):
        from PIL import Image
        from material_pixels import neutral_emission
        image = Image.new("RGBA",(32,32),(255,95,0,255))
        image.paste((140,143,145,128),(0,0,16,16))
        ix = np.arange(3)
        uv = np.array([[-.95,.05],[-.65,.05],[-.95,.35]])
        self.assertIsNotNone(neutral_emission(image,uv,ix))
        self.assertIsNone(neutral_emission(image,uv+[.5,0],ix))

    def test_tinted_island_on_nearly_grey_atlas(self):
        from PIL import Image
        from material_pixels import neutral_emission
        image = Image.new("RGBA", (128,128), (185,185,185,200))
        uv = np.array([[5,5],[10,5],[10,10],[5,10]])/128
        faces = [[0,1,2],[0,2,3]]
        for tint in ((195,215,211,255), (216,207,194,71), (190,195,215,0)):
            image.paste(tint, (4,4,12,12))
            for remote in ((185,185,185,200), (255,0,0,255)):
                image.putpixel((127,127), remote)
                self.assertIsNone(neutral_emission(image, uv, faces))
                self.assertIsNotNone(neutral_emission(image, uv+.5, faces))

    def test_emissive_subtexel_filter_crosses_repeat_in_linear_light(self):
        from PIL import Image
        from material_pixels import neutral_emission
        image = Image.new("RGBA", (8,8), (0,0,0,111))
        image.putpixel((7,3), (128,0,0,251))
        # The nearest texel is black. Four percent of the adjacent red in
        # linear light is >20 sRGB levels, versus only five in byte space.
        uv = np.array([[.46,3.5],[.47,3.5],[.46,3.51]])/8
        for offset in (0, 1, -2):
            self.assertIsNone(neutral_emission(image, uv+offset, [0,1,2]))
        neutral = neutral_emission(image, uv+[.05/8,0], [0,1,2])
        self.assertIsNotNone(neutral)
        self.assertEqual(neutral.getchannel("A").tobytes(), image.getchannel("A").tobytes())

    def test_emission_uses_interior_and_keeps_sparse_strip_compression_noise(self):
        from PIL import Image
        from material_pixels import neutral_emission
        image = Image.new("RGB", (32,32), (174,178,180))
        uv = np.array([[2,2],[26,2],[2,26]])/32
        image.putpixel((10,10), (150,176,200))
        self.assertIsNotNone(neutral_emission(image, uv, [0,1,2], strip=True))
        self.assertIsNone(neutral_emission(image, uv, [0,1,2]))
        image.putpixel((10,10), (0,125,255))
        self.assertIsNone(neutral_emission(image, uv, [0,1,2], strip=True))

    def test_emissive_coverage_keeps_texel_inside_oblique_edge(self):
        from PIL import Image
        from material_pixels import neutral_emission
        image = Image.new("RGB", (12,12), (200,200,200))
        image.putpixel((7,7), (0,180,255))
        uv = np.array([[3.1,8.9],[8.2,8.5],[8.3,7.]])/12
        self.assertIsNone(neutral_emission(image, uv, [0,1,2]))
