"""Cross-tier regression tests use only locally authenticated reference streams."""
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from complex_drawable import rigid_template
from donor_probe import stock_tiers
from native_finishes import sampler_objects
from native_materials import local_opaque, _local_template
import reference_data


@unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"), "locally prepared donor streams required")
class CrossTierTemplates(unittest.TestCase):
    def setUp(self):
        self.packs=Path(os.environ["FORGE_TEST_PACKS"])

    def test_primary_glass_is_selected_by_fracture_child_not_descriptor_order(self):
        from native_materials import select_template
        from vehicle_glass import primary_template, geometry_slot, read_windows
        from articulation import window_links
        # The same merged mesh owns most windows. A simple section count
        # would tie, while the largest individual surface can be decorative.
        for model in ("coquette4","mesa","tempesta","aleutian"):
            for tier,f,row in stock_tiers(self.packs,model):
                shaders=row["drawable"]["shaders"]
                glass=[s for s in shaders if s["name_hash"]=="fa9cc069"]
                if len(glass)<2:
                    continue
                with self.subTest(model=model,tier=tier):
                    before=bytes(f.v)
                    actual=select_template(shaders,"fa9cc069",f)
                    self.assertIsNot(actual,glass[0])
                    self.assertEqual(bytes(f.v),before)
                    self.assertIs(select_template(shaders,"fa9cc069"),glass[0])
                    records=read_windows(f.v)
                    links=window_links(f,row["drawable"]["skeleton"],records)
                    sections=[geometry_slot(records[c]) for c in links]
                    m=f.ptr(f.ptr(f.ptr(f.draw+80)))
                    selected=shaders.index(actual)
                    self.assertGreater(sum(struct.unpack_from("<H",f.v,f.ptr(m+32)+g*2)[0]==selected
                                           for g in sections),len(links)//2)
                    # No valid majority means no inferred ownership.
                    with patch("articulation.window_links",return_value={}):
                        self.assertIsNone(primary_template(f,shaders))
                        self.assertIs(select_template(shaders,"fa9cc069",f),glass[0])
                    with patch("vehicle_glass.geometry_slot",return_value=65535):
                        self.assertIsNone(primary_template(f,shaders))

    def test_native_first_section_may_use_a_weighted_or_absent_joint(self):
        alternatives=0
        for donor in ("baller2","asterope2","comet7"):
            for suffix,f,_ in stock_tiers(self.packs,donor):
                with self.subTest(donor=donor,tier=suffix):
                    model,g=rigid_template(f,f.ptr(f.draw+80))
                    first=f.ptr(f.ptr(model+8))
                    selected=f.ptr(f.ptr(g+8)+64)
                    self.assertIn(f.v[selected+228],(1,2))
                    if first!=g:
                        alternatives+=1
                        self.assertNotIn(f.v[f.ptr(f.ptr(first+8)+64)+228],(1,2))
                    struct.pack_into("<HH",f.v,model+16,3,2)
                    with self.assertRaisesRegex(ValueError,"geometry table"):
                        rigid_template(f,f.ptr(f.draw+80))
        self.assertGreater(alternatives,0)

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"),"validated shader declarations required")
    def test_switched_material_moves_only_the_descriptor_at_matching_tiers(self):
        root=Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        def reference(name="phoenix.zft"):
            p=root/name
            return p,reference_data.extract(p)
        with patch.object(reference_data,"reference",reference):
            for suffix,f,row in stock_tiers(self.packs,"dorado"):
                shaders=row["drawable"]["shaders"]
                if not suffix:
                    with self.assertRaisesRegex(ValueError,"declaration"):
                        _local_template(f,shaders,"29648098",suffix)
                    continue
                self.assertNotIn("29648098",{s["name_hash"] for s in shaders})
                local={obj for shader in shaders if shader["textures"]
                       for obj in sampler_objects(f,shader).values()}
                template,aux=_local_template(f,shaders,"29648098",suffix)
                self.assertFalse(aux)
                self.assertEqual(template["name_hash"],"29648098")
                self.assertEqual(template["sharedTemplate"],reference("phoenix"+suffix+".zft")[1]["source_sha256"])
                self.assertTrue(set(sampler_objects(f,template).values()) <= local)
                with self.assertRaisesRegex(ValueError,"shared texture identity"):
                    _local_template(f,[], "29648098",suffix)

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR"),"validated shader declarations required")
    def test_shared_shader_owns_its_local_instance_and_never_uses_foreign_textures(self):
        root=Path(os.environ["FORGE_TEST_PHOENIX_DIR"])
        def reference(name="phoenix.zft"):
            p=root/name
            return p,reference_data.extract(p)
        suffix,f,ref=next(q for q in stock_tiers(self.packs,"blast") if q[0]=="_hi")
        shaders=ref["drawable"]["shaders"]
        self.assertNotIn("412da645",{s["name_hash"] for s in shaders})
        before=bytes(f.v)
        local={obj for shader in shaders if shader["textures"]
               for obj in sampler_objects(f,shader).values()}
        with patch.object(reference_data,"reference",reference):
            template,aux=local_opaque(f,shaders)
            with self.assertRaisesRegex(ValueError,"shared texture identity"):
                local_opaque(f,[])
        self.assertEqual(bytes(f.v[:len(before)]),before)
        self.assertEqual(template["name_hash"],"412da645")
        self.assertGreaterEqual(template["record_off"],len(before))
        for field in (8,16,32):
            self.assertGreaterEqual(f.ptr(template["record_off"]+field),len(before))
        slots=sampler_objects(f,template)
        self.assertTrue(set(slots.values()) <= local)
        self.assertEqual({k:slots[k] for k in aux},aux)
        self.assertIn(slots["c8e8c282"],aux.values())

    @unittest.skipUnless(os.environ.get("FORGE_TEST_PHOENIX_DIR") and os.environ.get("FORGE_TEST_ENCODER"),
                         "verified shader declarations and encoder required")
    def test_static_glass_survives_encoding_and_fragment_serialization_without_native_glass(self):
        from tempfile import TemporaryDirectory
        from donor_probe import MemoryFile
        from native_materials import MaterialCompiler, local_glass, _external_name
        from reference_fragment import ReferenceFragment
        from tools import setup_sources
        encoder=Path(os.environ["FORGE_TEST_ENCODER"]).resolve(strict=True)
        self.assertEqual(setup_sources.digest(encoder),setup_sources.LOCAL_BUILDS.get(setup_sources.build_id()))
        root=Path(os.environ["FORGE_TEST_PHOENIX_DIR"])

        def reference(name="phoenix.zft"):
            p=root/name
            return p,reference_data.extract(p)

        with patch.object(reference_data,"reference",reference), TemporaryDirectory() as work:
            base_only=("airtug","blast","transgressor","wastelander")
            for model in ("apc","bandito","caddy2","outlaw","ridgway","swamp",*base_only):
                for suffix,f,row in stock_tiers(self.packs,model):
                    if suffix and model in base_only:
                        continue
                    with self.subTest(model=model,tier=suffix):
                        src=reference("phoenix"+suffix+".zft")
                        source=ReferenceFragment(src[0])
                        native=next(t for t in src[1]["drawable"]["shaders"] if t["name_hash"]=="fa9cc069")
                        originals=sampler_objects(source,native)
                        draw=row["drawable"]
                        self.assertNotIn("fa9cc069",{s["name_hash"] for s in draw["shaders"]})
                        mat=dict(alphaMode="BLEND",pbrMetallicRoughness=dict(baseColorFactor=[.22,.31,.48,.41]))
                        compiler=MaterialCompiler(f,draw,Path(work),encoder)
                        base=compiler.compile(dict(materials=[mat]),Path(work),tier=suffix)
                        stored=MemoryFile(f.finish())
                        data=reference_data.extract(stored)["drawable"]
                        self.assertEqual(len(data["shaders"]),base+1)
                        selected=data["shaders"][base]
                        self.assertEqual(selected["name_hash"],"fa9cc069")
                        self.assertEqual(compiler.templates[0]["sharedTemplate"],src[1]["source_sha256"])
                        parsed=ReferenceFragment(stored)
                        slots=sampler_objects(parsed,selected)
                        self.assertEqual(slots.keys(),originals.keys())
                        self.assertEqual(len(slots),16)
                        for key,obj in slots.items():
                            if key in {"c8e8c282","c6f46e79","1e77bf4c"}:
                                self.assertIn(obj,{o for _,o in compiler.textures.values()})
                            else:
                                self.assertEqual(_external_name(parsed,obj),_external_name(source,originals[key]),key)
                        with self.assertRaisesRegex(ValueError,"shared texture identity"):
                            local_glass(parsed,[],suffix)
