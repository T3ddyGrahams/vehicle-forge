"""Source and reflected shader checks for opaque vehicle finishes."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from native_finishes import (classify_finishes, finish_streams, rim_primitives,
                             COLOUR, SPECULAR, NORMAL, AUX, sampler_objects)
from native_materials import MaterialCompiler, solid_png, select_template


def source():
    return dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)),
                _gtaSurface=dict(map=dict(index=1),reflection=.45))


def plan(root, materials):
    from automotive import plan as classify
    model=dict(materials=materials, textures=[dict(source=i) for i in range(2)],
               images=[dict(path="base.png"),dict(path="spec.png")])
    model["automotive"]=classify(model)
    classify_finishes(model,root)
    return model


class NativeFinishTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/"base.png").write_bytes(solid_png([0,0,0,255]))
        (self.root/"spec.png").write_bytes(solid_png([57,125,33,255]))

    def test_select_by_source_response_and_coverage(self):
        mats=[source() for _ in range(7)]
        mats[1].pop("_gtaSurface")
        mats[2]["_gtaSurface"]["reflection"]=0
        mats[3]["_gtaSurface"]["intensity"]=0
        mats[4]["alphaMode"]="MASK"
        mats[5]["_gtaSurface"]=dict(missingSpecular="missing",reflection=.45)
        mats[6]["_gtaSurface"]["mask"]=[0,1,0]
        rows=plan(self.root,mats)["automotive"]
        self.assertEqual([i for i,r in enumerate(rows) if "surfaceProfile" in r],[0,5])
        for rgba in ([0,0,0,0],[1,1,1,255]):
            (self.root/"base.png").write_bytes(solid_png(rgba))
            self.assertNotIn("surfaceProfile",plan(self.root,[source()])["automotive"][0])

    def test_component_not_material_name_selects_vertex_inputs(self):
        records=[dict(node=5,primitive=i,material=3,families=[kind])
                 for i,kind in enumerate(("brakediscs","rims","calipers","tyres"))]
        self.assertEqual(rim_primitives(SimpleNamespace(diagnostics={"lf":dict(primitives=records)})),{(5,1)})
        self.assertEqual(rim_primitives(None),set())
        for channels in ({1:(24,4,38),12:(25,4,38)},{1:(24,4,38),12:(25,4,38),13:(26,4,38)}):
            payload=finish_streams(channels,"rim",3)
            self.assertEqual(payload[1], bytes.fromhex("4b0000ef")*3)
            self.assertEqual(payload[12],bytes.fromhex("9880803f")*3)
            self.assertEqual(payload.keys(),channels.keys())
            body=finish_streams(channels,"gloss",3)
            self.assertEqual(body[1],bytes.fromhex("ed0000e0")*3)
            self.assertEqual(body[12],bytes.fromhex("4080ff3f")*3)
            self.assertNotEqual(body[1],payload[1])
            self.assertEqual(finish_streams(channels,"primary",1)[1],bytes.fromhex("ffffff00"))
        with self.assertRaises(ValueError):
            finish_streams({},"rim",1)

    def test_both_rigid_layers_own_the_same_source_inputs(self):
        from reference_fragment import ReferenceFragment
        from reference_data import extract, texture_name_hash
        directory=os.getenv("FORGE_TEST_PHOENIX_DIR")
        encoder=Path(__file__).resolve().parents[1]/"tools"/"vehicle-texture-dictionary.exe"
        if directory and os.environ.get("FORGE_TEST_ENCODER"):
            from tools import setup_sources
            encoder = Path(os.environ["FORGE_TEST_ENCODER"]).resolve(strict=True)
            self.assertEqual(setup_sources.digest(encoder),
                             setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        if not directory or not encoder.exists():
            self.skipTest("requires prepared stock references and texture encoder")
        for suffix in ("_hi","_mid",""):
            path=Path(directory)/("phoenix"+suffix+".zft")
            draw=extract(path)["drawable"]
            f=ReferenceFragment(path)
            compiler=MaterialCompiler(f,draw,self.root,encoder)
            first=compiler.compile(plan(self.root,[source()]),self.root)
            self.assertEqual(compiler.surface_slots,{0})
            template=compiler.templates[0]
            self.assertEqual(template["name_hash"],"4aa38282" if suffix else "476ac73a")
            shader=f.ptr(f.ptr(f.group+16)+8*first)
            maps=sampler_objects(f,dict(template,record_off=shader))
            owned={obj for key,obj in compiler.textures.values()}
            self.assertEqual({maps[k] for k in COLOUR|SPECULAR|NORMAL},owned)
            for pair in (COLOUR,SPECULAR,NORMAL,AUX):
                self.assertEqual(len({texture_name_hash(f,maps[k]) for k in pair}),1)
            self.assertEqual({maps[k] for k in SPECULAR},
                             {compiler.texture((self.root/"spec.png").read_bytes(),True)})
            if suffix:
                for order in (draw["shaders"],draw["shaders"][::-1]):
                    opaque=select_template(order,"412da645",f)
                    standard=sampler_objects(f,opaque)
                    self.assertEqual(texture_name_hash(f,standard["1e77bf4c"]),
                                     texture_name_hash(f,sampler_objects(f,template)["84c69350"]))
