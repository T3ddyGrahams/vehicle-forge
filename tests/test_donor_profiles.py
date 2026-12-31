import unittest
from unittest.mock import patch
import numpy as np
import hashlib, struct, io, json, zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from donor_profiles import PINS, TIERS, check_inputs, package_profile, pinned_reference
from donor_sections import check_mask
import handling_info as hi
import project
import reference_data
from vehicle_runtime import library, startup


def candidate():
    return dict(build="1.0.2.1",version=1,modelId="demo",modelHash=project.model_hash("demo"),
                donor="deviant",handlingRevision=2,
                privateHandlingInfo=True,retainDonorWindows=True,
                componentCatalog=dict(binding="startup",profile="deviant",variants=1),
                panelSections={s:dict(hood=[0],trunk=[1],door_left=[2],door_right=[3])
                               for s in ("high","medium","base")})


class Profiles(unittest.TestCase):
    def test_only_dedicated_catalogs_require_an_archive_during_measurement(self):
        from component_catalog import donor_catalog
        with TemporaryDirectory() as folder:
            fallback = Path(folder) / "prepared.pso"
            fallback.write_bytes(b"prepared")
            for donor in ("phoenix", "deviant"):
                self.assertEqual(donor_catalog(donor, None, fallback), b"prepared")
            for donor in ("schafter3", "italirsx"):
                with self.assertRaisesRegex(ValueError, "Original game archives required"):
                    donor_catalog(donor, None, fallback)

    def test_graphite_only_uses_the_matching_native_part_table(self):
        from startup_package import native_paint
        rows=[dict(role="paint",textures={},linear=[.019,.019,.019,1])]
        profile=native_paint("phoenix",rows,None,True)
        self.assertEqual(profile["material_indices"],[0])
        for donor in ("deviant","schafter3","italirsx"):
            with self.subTest(donor=donor):
                self.assertIsNone(native_paint(donor,rows,None,True))
                with self.assertRaisesRegex(ValueError,"requires Phoenix"):
                    native_paint(donor,rows,profile,True)

    def test_fixed_profile_checks_also_apply_to_existing_manifests(self):
        for donor,layout,wrong in (("schafter3","schafter3","super_low"),
                                   ("italirsx","super_low","schafter3")):
            row=candidate()
            row.pop("panelSections")
            row.update(donor=donor,retainDonorWindows=False,occupantLayout=layout)
            row["componentCatalog"]["profile"]=donor
            self.assertEqual(package_profile(row),donor)
            for change in (dict(occupantLayout=wrong),dict(occupantLayout="unknown"),
                           dict(omitVisuals=["bonnet"]),dict(importedWheelAssembly=["tyres"]),
                           dict(paintRGB=[38]*3),dict(materials=[dict(nativePart=36)])):
                with self.subTest(donor=donor,change=change), self.assertRaises(ValueError):
                    package_profile(row|change)

    def test_package_builder_checks_the_actual_donor_before_io(self):
        from startup_package import build
        for donor,field,value in (("schafter3","fEngineInertia",.3),
                                  ("italirsx","fSuspensionRaise",.03)):
            fit=dict(private_handling_info=True, handling_overrides={field:value})
            with self.assertRaisesRegex(ValueError,donor+".*"+field):
                build(None,None,"demo",fit=fit,donor=donor)

    def test_fitted_examples_use_stock_phoenix_and_private_deviant_handling(self):
        from tests.fixtures.panel_vehicle.fitted import fitted_project
        from startup_family import PHOENIX_HOOD, PHOENIX_INDUCTION
        phoenix = fitted_project("phoenix")
        deviant = fitted_project("deviant")
        self.assertEqual(phoenix["fit"], {"omit_visuals": [*PHOENIX_HOOD, PHOENIX_INDUCTION]})
        self.assertEqual(deviant["fit"], {"private_handling_info": True})
        self.assertNotEqual(phoenix["model"], deviant["model"])
        for donor, doc in (("phoenix", phoenix), ("deviant", deviant)):
            self.assertEqual(doc["template"], donor)
            self.assertEqual(doc["config"]["donor"], donor)
            self.assertTrue(doc["config"]["retain_donor_windows"])
        with self.assertRaises(ValueError):
            fitted_project("unknown")

    def test_each_donor_has_its_own_skeleton(self):
        with TemporaryDirectory() as directory:
            source=Path(directory)
            for donor in PINS:
                for suffix in TIERS:
                    (source/(donor+suffix+".zft")).touch()
            def extract(path):
                name=path.stem.split("_")[0]
                return dict(drawable=dict(skeleton=[dict(name=name,parent=None)]))
            with patch.object(reference_data,"extract",side_effect=extract):
                self.assertEqual(set(reference_data.generate(source)["records"]),
                                 {d+s+".zft" for d in PINS for s in TIERS})
                (source/"deviant_mid.zft").unlink()
                with self.assertRaisesRegex(ValueError,"deviant_mid.zft"):
                    reference_data.generate(source)

    def test_phoenix_only_cache_explains_how_to_prepare_deviant(self):
        with TemporaryDirectory() as directory:
            cache=Path(directory)/"resources.json"
            cache.write_text(json.dumps(dict(schema=1,build="1.0.2.1",records={})))
            with patch.object(reference_data,"settings",return_value=cache):
                with self.assertRaisesRegex(ValueError,"deviant_hi.zft.*Select its donor in Studio"):
                    check_inputs("deviant",Path(directory)/"packs.rpf")

    def test_selecting_deviant_prepares_missing_tiers_and_reuses_complete_cache(self):
        with TemporaryDirectory() as directory:
            folder=Path(directory)
            cache=folder/"resources.json"
            row=dict(title="title",catalog="catalog",changeset="changeset")
            index=dict(source=str(folder),records={})
            cache.write_text(json.dumps(index))
            with patch.object(reference_data,"settings",return_value=cache), \
                    patch("game_resources.read",return_value=dict(active="test",profiles={"test":row})), \
                    patch.object(reference_data,"prepare") as prepare:
                reference_data.ensure_donor("deviant")
                prepare.assert_called_once_with("title","catalog","changeset",profile=row,
                                               allow_partial=True,reuse=True,donor="deviant")
                index["records"]={"deviant"+suffix+".zft":{} for suffix in TIERS}
                (folder/"deviant-info.bin").touch()
                cache.write_text(json.dumps(index))
                reference_data.ensure_donor("deviant")
                prepare.assert_called_once()

    def test_missing_info_precedes_handling_or_geometry(self):
        with TemporaryDirectory() as directory:
            def reference(name):
                tier=next(i for i,s in enumerate(TIERS) if "deviant"+s+".zft"==name)
                return Path(directory)/name,dict(source_sha256=PINS["deviant"][tier])
            with patch("tools.setup_sources.encoder_ready",return_value=True), \
                    patch.object(reference_data,"reference",side_effect=reference), \
                    patch.object(reference_data,"ensure_donor"), \
                    patch.object(project,"environment",return_value={"archive":"packs.rpf"}), \
                    patch.object(project,"validate_with_output") as geometry:
                with self.assertRaisesRegex(ValueError,"deviant-info.bin"):
                    project.compile_project({"template":"deviant"})
                geometry.assert_not_called()

    def test_project_rejects_mixed_fit_before_reading_source(self):
        cfg=dict(donor="deviant",wheel_source="native",retain_donor_windows=True,
                 panels=dict.fromkeys(["door_left","door_right","hood","trunk"],[]))
        p=dict(schema=1,name="Demo",version="1.0.0",model="demo",template="deviant",
               config=cfg,fit={"private_handling_info":True})
        for changes in [dict(template="unknown"),dict(model="deviant"),dict(fit={}),
                        dict(config=cfg|{"donor":"phoenix"}),dict(config=cfg|{"panels":{}}),
                        dict(config=cfg|{"retain_donor_windows":1}),
                        dict(config=cfg|{"apply_seat_anchors":"yes"}),
                        dict(config=cfg|{"wheel_source":"imported"})]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                project.validate(p|changes,source_only=True)

    def test_missing_dependency_keeps_install_and_startup_untouched(self):
        with TemporaryDirectory() as work:
            base=Path(work)
            old=base/"Installed/demo/package.json"
            old.parent.mkdir(parents=True)
            catalog=base/"catalog.json"
            for path in (old,catalog,base/"startup.deflate"):
                path.write_bytes(b"previous")
            def snapshot():
                return {p:p.read_bytes() for p in base.rglob("*") if p.is_file()}
            before=snapshot()
            env={"catalog":str(catalog),"archive":"packs.rpf"}
            with patch.object(library,"check_build",return_value=candidate()), \
                    patch.object(reference_data,"environment",return_value=env), \
                    patch.object(startup,"environment",return_value=env), \
                    patch.object(startup,"original",return_value=(b"",b"")), \
                    patch.object(startup,"stock_ids",return_value=[str(i) for i in range(327)]), \
                    patch("donor_profiles.check_inputs",side_effect=ValueError("Missing data.rpf")):
                with self.assertRaisesRegex(ValueError,"Missing data.rpf"):
                    library.publish("demo",base,base)
                with self.assertRaisesRegex(ValueError,"Missing data.rpf"):
                    startup.compile_set(base,base)
            self.assertEqual(snapshot(),before)

    def test_default_spawn_tags_survive_shared_parent(self):
        from startup_family import check_deviant_choices
        presets=[[key,0x7058dfe1,0x0d399106,0xdd58e08a] for key in (
            0x61cf93d6,0x68090f3c,0xcc751d74,0x518e5c1c,0x4f9263bb)]
        check_deviant_choices(presets[::-1])
        for rows in (presets[:1],presets[:4],presets[:-1]+presets[:1],
                     presets+[presets[0]],presets[:-1]+[[0xcc751d74,0x4f9263bb]]):
            with self.subTest(choices=rows),self.assertRaisesRegex(ValueError,"Deviant"):
                check_deviant_choices(rows)

    def test_only_the_paired_deviant_bumpers_use_the_stock_empty_choice(self):
        from startup_family import deviant_front_group, hash32
        parts={0xbdf5723a,0xb4335eb6,0xa148b8e1}
        empty=hash32("null")
        front=0xe7a4b1f5
        self.assertTrue(deviant_front_group("deviant",front,parts|{empty}))
        self.assertFalse(deviant_front_group("phoenix",front,parts|{empty}))
        self.assertFalse(deviant_front_group("deviant",0xd418625e,parts|{empty}))
        self.assertFalse(deviant_front_group("deviant",front,{0x946de78b,0x7f199d26,0x88cfacc2,empty}))
        for choices in (parts,parts|{empty,1},{empty,0xbdf5723a}):
            with self.assertRaisesRegex(ValueError,"bumper and grille"):
                deviant_front_group("deviant",front,choices)

    def test_phoenix_blower_filter_is_separate_from_the_body(self):
        from startup_family import ATTACHMENTS, PHOENIX_HOOD, PHOENIX_INDUCTION, attachment_filters
        hood=["bonnet_mu_01b","bonnet_mu_01c","intakes_filter_01","intakes_manifold_01"]
        self.assertEqual(list(PHOENIX_HOOD),hood)
        self.assertEqual(attachment_filters("phoenix",[]),([],False))
        self.assertEqual(attachment_filters("phoenix",list(ATTACHMENTS)),(list(ATTACHMENTS),False))
        self.assertEqual(attachment_filters("phoenix",[*hood,PHOENIX_INDUCTION]),(hood,True))
        self.assertEqual(attachment_filters("phoenix",[PHOENIX_INDUCTION]),([],True))

    def test_wrong_donor_and_malformed_blower_filters_are_rejected(self):
        from startup_family import PHOENIX_INDUCTION, attachment_filters
        for donor,filters in [("deviant",[PHOENIX_INDUCTION]),("phoenix",[PHOENIX_INDUCTION]*2),
                              ("phoenix",PHOENIX_INDUCTION),("phoenix",["unknown"]),("phoenix",[{}])]:
            with self.subTest(filters=filters),self.assertRaisesRegex(ValueError,"attachment filter"):
                attachment_filters(donor,filters)

    def test_distinct_level_allocations(self):
        from native_preflight import claim_buffers
        def links(base):
            return {base+8:base+80,base+64:base+160,base+144:base+176,
                    base+120:base+496,base+160:base+528,base+568:base+592}
        first,second=links(0x1000),links(0x2000)
        fields=first|second
        owners={}
        def read(field,size):
            return fields[field]
        claim_buffers(owners,0,32,0x1000,read)
        claim_buffers(owners.copy(),1,32,0x2000,read)
        self.assertEqual(len(owners),7)
        with self.assertRaisesRegex(ValueError,"Shared drawable allocation"):
            claim_buffers(owners.copy(),1,32,0x1000,read)
        for field in second:
            fields[field]=first[field-0x1000]
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"Shared drawable allocation"):
                claim_buffers(owners.copy(),1,32,0x2000,read)
            fields[field]=second[field]

    def test_mismatched_profiles(self):
        self.assertEqual(package_profile(candidate()),"deviant")
        for changes in [dict(donor="unknown"),dict(donor="phoenix"),dict(donor=None),
                        dict(build="1.0.2.0"),dict(version=True),dict(componentCatalog={}),
                        dict(privateHandlingInfo=False),dict(handlingOverrides={"fMass":1600}),
                        dict(retainDonorWindows=False),dict(panelSections={})]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                package_profile(candidate()|changes)

    def test_input_identity(self):
        ref={"source_sha256":PINS["deviant"][0]}
        pinned_reference("deviant","_hi",ref)
        for donor,tier in [("phoenix","_hi"),("deviant","_mid"),("unknown","")]:
            with self.assertRaises(ValueError):
                pinned_reference(donor,tier,ref)

    def test_rejected_before_writes(self):
        with TemporaryDirectory() as work:
            out=Path(work)
            cat=out/"input"
            cat.write_bytes(b"fixture")
            with patch.object(startup,"environment",return_value={"catalog":str(cat),"archive":"ignored"}), \
                 patch.object(startup,"original",return_value=(b"",b"")), \
                 patch.object(startup,"discover",return_value=[candidate()|dict(donor="unknown")]), \
                 patch.object(startup,"stock_ids",return_value=[str(i) for i in range(327)]):
                with self.assertRaisesRegex(ValueError,"Unsupported native donor"):
                    startup.compile_set(out)
                self.assertEqual(list(out.iterdir()),[cat])

    def test_multi_joint_mask(self):
        m=bytearray(144)
        m[0]=1
        m[2]=4
        m[33]=1
        check_mask(np.array([18,264,18]),m,290)
        m[33]=0
        with self.assertRaisesRegex(ValueError,"mask mismatch"):
            check_mask(np.array([18,264]),m,290)

    def test_reverse_first_bucket(self):
        src=bytearray(17840)
        src[14976:16032]=(bytes([128])*16+bytes(512))*2
        key=hi.hash32("deviant")
        src[14976]=key&127
        struct.pack_into("<II",src,14992,key,983)
        struct.pack_into("<Q",src,56,0x50000000+16224)
        struct.pack_into("<H",src,76,5)
        for i,((kind,size),offset) in enumerate(zip(hi.SINGLE,(14976,16304,96,16872,16032))):
            struct.pack_into("<IIQ",src,16224+16*i,kind,size,0x50000000+offset)
        struct.pack_into("<Q",src,16312,hi.owner_id("deviant"))
        class Fake:
            def open(self,mode):
                class Stream(io.BytesIO):
                    def seek(self,offset):
                        if offset!=170303504:raise AssertionError(offset)
                        return super().seek(0)
                return Stream(zlib.compress(src))
        with patch.dict(PINS,{"deviant":PINS["deviant"][:4]+(hashlib.sha256(src).hexdigest(),)}):
            resource=hi.clone(Fake(),"demo","deviant")
            self.assertEqual(hi.inspect_private(resource,"demo","deviant"),hi.hash32("demo"))
            with self.assertRaises(ValueError):
                hi.inspect_private(resource,"demo","phoenix")
