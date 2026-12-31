"""Generated OPEN records only. No external reader, game or network required."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image

from gta5_convert import convert
from gta5_records import Resource, Dictionaries
from native_materials import parameter_hash
from tools import bootstrap, reader_policy, setup_sources as compiler
from vehicle_runtime import player


class Record:
    def __init__(self):
        self.data = bytearray(8192)

    def put(self, pos, fmt, *values):
        struct.pack_into("<"+fmt, self.data, pos, *values)

    def ref(self, pos, value):
        self.put(pos, "Q", 0x50000000+value)

    def vector(self, pos, table, item):
        self.ref(pos, table)
        self.put(pos+8, "HH", 1, 1)
        self.ref(table, item)

    def resource(self, version):
        return struct.pack("<4sIII",b"RSC7",version,1 << 17,0)+zlib.compress(self.data,wbits=-15)


def triangle(enhanced, invalid_index=False):
    a = Record()
    a.ref(0x30,512)
    a.ref(512+16,768)
    a.vector(768+16,840,928)
    key = parameter_hash("vehicle_paint1")
    if enhanced:
        a.put(928,"I",key)
        a.ref(928+32,1000)
        a.put(1000,"BB2xB",1,0,1)
        a.put(1008,"II",0xc194ef36,(16 << 20) | 3)
        a.ref(936,1024)
        a.ref(1024,1064)
    else:
        a.ref(928,1000)
        a.put(936,"I4xB",key,1)
        a.put(1000,"B",1)
        a.ref(1008,1064)
        a.put(1032,"I",parameter_hash("matDiffuseColor"))
    a.put(1064,"4f",2,1,1,0)
    a.ref(512+24,1104)
    a.ref(1104+32,1232)
    a.put(1104+94,"H",1)
    a.put(1232,"4f",0,0,0,1)
    a.put(1232+32,"3f",1,1,1)
    a.put(1232+50,"h",-1)
    a.ref(1232+56,1360)
    a.put(1360,"8s",b"chassis")
    a.ref(512+80,1440)
    a.vector(1440,1464,1504)
    a.vector(1512,1576,1632)
    a.ref(1504+32,1600)
    a.ref(1632+24,1792)
    a.ref(1632+56,1920)
    if enhanced:
        a.put(1800,"IH",3,12)
        a.ref(1792+24,3072)
        a.ref(1792+56,2048)
        a.put(2048+260,"B",6)
        a.put(1928,"IH",3,2)
        a.ref(1920+24,3200)
    else:
        a.put(1800,"H",12)
        a.put(1792+24,"I",3)
        a.ref(1792+32,3072)
        a.ref(1792+48,2048)
        a.put(2048,"I4xQ",1,6)
        a.put(1928,"I",3)
        a.ref(1920+16,3200)
    a.put(3072,"9f",0,0,0,1,0,0,0,1,0)
    a.put(3200,"3H",0,1,3 if invalid_index else 2)
    a.ref(0x110,4000)
    a.put(0x118,"H",1)
    a.put(4116,"3f",1,2,3)
    return a.resource(171 if enhanced else 162)


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_both_editions_convert_without_external_programs(self):
        for enhanced in (False,True):
            with self.subTest(enhanced=enhanced), patch("subprocess.run") as run:
                self.assertTrue(reader_policy.included())
                dest = self.root/f"{enhanced}.glb"
                convert({"demo.yft": triangle(enhanced)},"demo.yft",dest)
                run.assert_not_called()
                data = dest.read_bytes()
                d = json.loads(data[20:20+struct.unpack_from("<I",data,12)[0]])
                self.assertEqual(d["nodes"][0]["name"],"chassis")
                self.assertEqual(d["materials"][0]["extras"]["sourceShader"],"vehicle_paint1")
                self.assertEqual(d["materials"][0]["extras"]["vectors"]["matDiffuseColor"]["x"],"2.0")
                self.assertEqual(d["extras"]["sourceLights"][0]["Direction"]["y"],"2.0")
                self.assertEqual(d["extras"]["sourceLODs"]["High"],1)

    @staticmethod
    def dictionary(enhanced, w=2, h=2, value=32, *, duplicate=False, kind=None):
        f = Record()
        f.vector(48,96,256)
        if duplicate:
            f.put(56,"HH",2,2)
            f.ref(104,256)
        f.ref(296,512)
        f.put(512,"12s",b"Trim")
        if enhanced:
            f.put(256+24,"HH3xB",w,h,kind or 28)
            f.ref(256+56,1024)
        else:
            f.put(256+80,"HH4xI",w,h,kind or 32)
            f.ref(256+112,1024)
        f.put(1024,"4B",value,150,80,219)
        return f.resource(5 if enhanced else 13)

    def test_higher_resolution_requires_explicit_paired_dictionary(self):
        from gta5_reader import read_vehicle
        from gta5_convert import resources, TextureLookup
        for enhanced in (False,True):
            base = self.dictionary(enhanced)
            big = self.dictionary(enhanced,4,4,200)
            for path, alternate, use in (
                    ("alias+hi",big,True),
                    ("alias+hi",self.dictionary(enhanced,8,4),False),
                    ("alias+hi",self.dictionary(enhanced,2,2,245),False),
                    ("alias+hi",self.dictionary(enhanced,4,4,kind=61 if enhanced else 50),False),
                    ("alias+hi",self.dictionary(enhanced,4,4,duplicate=True),False),
                    ("alias+hi",self.dictionary(not enhanced,4,4),False),
                    ("other+hi",big,False), ("other",big,False)):
                with self.subTest(enhanced=enhanced, path=path, expected=use), \
                     tempfile.TemporaryDirectory(dir=self.root) as tmp, \
                     patch("gta5_convert.shared_files",return_value=[]):
                    root = Path(tmp)
                    files = {"a/stream/car.yft":triangle(enhanced),
                             "a/vehicles.meta":b"<C><InitDatas><Item><modelName>car</modelName>"
                             b"<txdName>alias</txdName></Item></InitDatas></C>",
                             "a/stream/"+path+".ytd":alternate, "a/stream/alias.ytd":base,
                             "b/stream/alias+hi.ytd":big}
                    deps = {}
                    _, parts, _, _ = resources(files,"a/stream/car.yft",dependencies=deps)
                    read_vehicle(parts,root,texture_pairs=deps.get("texturePairs"))
                    lookup = TextureLookup(root)
                    result = lookup.lookup("trim")
                    self.assertEqual(result["status"],"unused")
                    self.assertEqual(result["dictionary"],"2.ytd" if use else "1.ytd")
                    if use:
                        self.assertEqual(result["shadowed"],["1.ytd"])
                    with Image.open(root/next(iter(lookup.files["trim"]))) as tex:
                        self.assertEqual(tex.size,(4,4) if use else (2,2))
                        self.assertEqual(tex.getpixel((0,0)),(200 if use else 32,150,80,219))

    def test_companion_never_overrides_embedded_or_ambiguous_names(self):
        from gta5_convert import TextureLookup
        for embedded in (False, True):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                folder = Path(tmp)
                table = Dictionaries(folder)
                def texture(**kw):
                    return Resource(self.dictionary(True,**kw),(13,5))
                if embedded:
                    table.collect(texture(),0,"model.yft")
                table.collect(texture(duplicate=not embedded),0,"1.ytd")
                table.collect(texture(w=4,h=4),0,"2.ytd",companion_of="1.ytd")
                table.finish()
                result = TextureLookup(folder).lookup("trim")
                self.assertEqual(result["dictionary"],"model.yft" if embedded else "1.ytd")
                self.assertEqual(result["status"],"unused" if embedded else "ambiguous")

    def test_companion_reaches_the_imported_material_with_exact_channels(self):
        import io
        from glb_geometry import read_geometry_source
        for enhanced in (False,True):
            with self.subTest(enhanced=enhanced), patch("gta5_convert.shared_files",return_value=[]):
                model = Record()
                model.data[:] = zlib.decompress(triangle(enhanced)[16:],wbits=-15)
                model.ref(5100+40,5200)
                model.put(5200,"5s",b"trim")
                if enhanced:
                    model.put(1000,"BB2xB",1,1,1)
                    model.put(1008,"II",parameter_hash("DiffuseTex"),0)
                    model.ref(928+16,5000)
                    model.ref(5000,5100)
                else:
                    model.put(1000,"B",0)
                    model.ref(1008,5100)
                    model.put(1016,"I",parameter_hash("DiffuseSampler"))
                dest = self.root/f"{enhanced}-paired.glb"
                result = convert({"car.yft":model.resource(171 if enhanced else 162),
                                  "car+hi.ytd":self.dictionary(enhanced,4,4,201),
                                  "car.ytd":self.dictionary(enhanced)}, "car.yft",dest)
                self.assertEqual(result["sourceDependencies"]["texturePairs"],{"2.ytd":"1.ytd"})
                doc, data = read_geometry_source(dest)
                mat = doc["materials"][0]
                self.assertEqual(mat["extras"]["samplerBindings"]["diffusesampler"],
                    {"status":"bound","texture":"trim","dictionary":"2.ytd","shadowed":["1.ytd"]})
                view = doc["bufferViews"][doc["images"][0]["bufferView"]]
                start = view.get("byteOffset",0)
                with Image.open(io.BytesIO(data[start:start+view["byteLength"]])) as tex:
                    self.assertEqual(tex.size,(4,4))
                    self.assertEqual(tex.getpixel((0,0)),(201,150,80,219))

    def test_companions_are_scoped_declared_and_edition_matched(self):
        import zipfile
        from gta5_archive import discover
        from gta5_convert import resources
        for enhanced in (False,True):
            with self.subTest(enhanced=enhanced), patch.dict(os.environ,VEHICLE_FORGE_GTAV_TEXTURES=""):
                folder=self.root/str(enhanced)
                folder.mkdir()
                path=folder/"mod.zip"
                meta=(b"<root><txdRelationships><Item><child>demo</child>"
                      b"<parent>fabric</parent></Item></txdRelationships></root>")
                primary=self.dictionary(enhanced,4,4,117)
                with zipfile.ZipFile(path,"x") as archive:
                    archive.writestr("a/stream/demo.yft",triangle(enhanced))
                    archive.writestr("a/data/vehicles.meta",meta)
                    archive.writestr("b/stream/vehshare.ytd",self.dictionary(enhanced,4,4,99))
                    archive.writestr("a/shared/fabric.ytd",primary)
                shared=folder/"textures"
                shared.mkdir()
                (shared/"unknown.ytd").write_bytes(self.dictionary(enhanced,4,4,15))
                (shared/"vehshare.ytd").write_bytes(self.dictionary(not enhanced))
                files=discover(path)
                key="mod.zip/a/stream/demo.yft"
                self.assertEqual(list(resources(files,key)[1].values())[1:],[primary])
                side=self.dictionary(enhanced,4,4,178)
                (shared/"vehshare.ytd").write_bytes(side)
                deps={}
                parts=resources(files,key,dependencies=deps)[1]
                self.assertEqual(list(parts.values())[1:],[primary,side])
                self.assertEqual(deps["externalDictionaries"],["fabric.ytd","vehshare.ytd"])
                self.assertNotIn(str(folder),json.dumps(deps))

    def test_texture_channels_and_safe_names(self):
        for enhanced in (False,True):
            f = Record()
            f.vector(48,96,256)
            f.ref(296,512)
            f.put(512,"12s",b"../outside")
            if enhanced:
                f.put(256+24,"HH3xB",1,1,28)
                f.ref(256+56,1024)
            else:
                f.put(256+80,"HH4xI",1,1,32)
                f.ref(256+112,1024)
            f.put(1024,"4B",5,15,25,255)
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                table = Dictionaries(Path(tmp))
                table.collect(Resource(f.resource(5 if enhanced else 13),(13,5)),0,"1.ytd")
                self.assertEqual(table.files, {"../outside":"0.dds"})
                with Image.open(Path(tmp)/"0.dds") as image:
                    self.assertEqual(image.getpixel((0,0)),(5,15,25,255))
                self.assertFalse((self.root/"outside").exists())

    def test_invalid_span_size_and_index(self):
        for blob in (triangle(False)[:-5],triangle(True,True),triangle(False,True),
                     Record().resource(171),Record().resource(163)):
            dest = self.root/"invalid.glb"
            with self.assertRaises(ValueError):
                convert({"demo.yft":blob},"demo.yft",dest)
            self.assertFalse(dest.exists())

    def test_pinned_local_recovery(self):
        payload = b"checked input"
        digest = hashlib.sha256(payload).hexdigest()
        path = self.root/"Offline"
        path.mkdir()
        (path/"demo-1-py3-none-any.whl").write_bytes(payload)
        with patch.object(bootstrap,"CACHE",self.root/"cache"), patch.object(bootstrap,"ROOT",self.root), \
             patch.object(bootstrap,"urlopen") as network:
            cached = bootstrap.wheel("demo","1",digest)
            self.assertNotEqual(cached.parent,path)
            self.assertEqual(cached.read_bytes(),payload)
            network.assert_not_called()
        with patch.object(player,"OFFLINE",path),patch.object(player,"PIN",digest), \
             patch.object(player,"SIZE",len(payload)),patch.dict(os.environ,LOCALAPPDATA=str(self.root)), \
             patch("urllib.request.urlopen") as network:
            (path/player.ASSET).write_bytes(payload)
            self.assertEqual(player.fetch(lambda _:None,lambda:False).read_bytes(),payload)
            network.assert_not_called()

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_only_reviewed_matching_compiler_may_run(self):
        file = self.root/"test.exe"
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)), \
             patch("vehicle_runtime.helper_status.capabilities",return_value={}) as probe, \
             patch.object(compiler,"LOCAL_BUILDS",{compiler.build_id():hashlib.sha256(b"ok").hexdigest()}):
            file.write_bytes(b"unknown")
            with self.assertRaisesRegex(ValueError,"match"):
                compiler.reuse_encoder(file)
            probe.assert_not_called()
            file.write_bytes(b"ok")
            self.assertEqual(compiler.reuse_encoder(file),compiler.encoder_path())
            self.assertTrue(compiler.encoder_ready())
            with patch.object(compiler,"build_id",return_value="new"):
                self.assertFalse(compiler.encoder_ready())
                with self.assertRaises(ValueError):
                    compiler.reuse_encoder(file)
