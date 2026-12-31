import unittest
from vehicle_identity import detect,full_name,valid_year,migrate
from project import model_hash
from identity_text import labels

class VehicleIdentity(unittest.TestCase):
    def test_import_id_rules_are_stable_across_sources(self):
        from vehicle_identity import import_model_id,valid_model_id
        from donor_sources import identities
        for raw,expected in (("17roadster","roadster_17"),("2025 Rally","vehicle_2025_rally"),
                             ("a__b_","a__b_"),("42","vehicle_42"),("X","vehicle_x"),
                             ("MK-2 Cup","mk_2_cup"),("AUX","vehicle_aux"),("lpt1","vehicle_lpt1")):
            with self.subTest(raw=raw):
                self.assertEqual(import_model_id(raw),expected)
                for suffix in (".gltf",".glb"):
                    doc={"asset":{"extras":{"modelId":raw,"displayName":"Touring"}}}
                    values,_=detect(doc,"example"+suffix)
                    self.assertEqual(values["model"],expected)
                    self.assertEqual(values["name"],"Touring")
        for raw in (*identities(),"con","prn","nul","COM9","_","123","a"*49):
            with self.subTest(raw=raw):
                self.assertFalse(valid_model_id(raw))
                result=import_model_id(raw)
                self.assertTrue(valid_model_id(result))
                self.assertEqual(import_model_id(result),result)
        self.assertEqual(detect({},"17roadster.glb")[0]["model"],"roadster_17")
        for a,b in (("a"*48+"1","a"*48+"2"),("東京","京都")):
            with self.subTest(raw=a):
                first=import_model_id(a)
                self.assertTrue(valid_model_id(first))
                self.assertEqual(first,import_model_id(a))
                self.assertNotEqual(first,import_model_id(b))

    def test_migration_respects_source_and_user_ownership(self):
        import project
        from copy import deepcopy
        source="17tourer"
        original=dict(model=source,name="Tourer",manufacturer="Example",
                      gta5=dict(sourceModel=source),identityOrigins={"model":"Inferred / display name"})
        for value,origin in (("user_choice","User"),(source,"User"),("12manual","Inferred / display name")):
            other=dict(original,model=value,identityOrigins={"model":origin})
            migrate(other)
            self.assertEqual(other["model"],value)
            if value==source:
                with self.assertRaisesRegex(ValueError,"lower-case ID"):
                    project.validate(other,source_only=True)
        legacy=deepcopy(original)
        legacy.pop("identityOrigins")
        migrate(legacy)
        self.assertEqual(legacy["model"],"tourer_17")
        self.assertEqual(legacy["gta5"],original["gta5"])
        saved=deepcopy(legacy)
        migrate(legacy)
        self.assertEqual(saved,legacy)
        gltf=dict(model="aux",manufacturer="",name="Aux",identityOrigins={"model":"Inferred / display name"})
        migrate(gltf)
        self.assertEqual(gltf["model"],"vehicle_aux")

    def test_filename(self):
        d,s=detect({},'free_orbit_comet.glb')
        self.assertEqual(d['model'],'orbit_comet')
        self.assertEqual(d['name'],'Orbit Comet')
        self.assertNotIn('modelYear',d)
        self.assertIn('Inferred',s['manufacturer'])

    def test_native_labels(self):
        d=dict(name="Example Motors T",manufacturer="Example Motors",modelYear="2023")
        self.assertEqual(list(labels("example_t",d).values()),["Example Motors","T (2023)"])
        d["name"]="Custom Edition"
        self.assertEqual(list(labels("example_t",d).values()),["Example Motors","Custom Edition (2023)"])
        self.assertFalse(labels("example_t",d).keys() & labels("example_b",d).keys())

    def test_unicode_prefix_migration_and_preview(self):
        from identity_editor import IdentityEditor
        from types import SimpleNamespace
        from unittest.mock import Mock
        for make, label in (("Straße","STRASSE Orion"),("A STRASSE","A Straße Orion"),
                            ("SSSSSS","ßßß Orion")):
            with self.subTest(make=make):
                value = dict(manufacturer=make,name=label)
                migrate(value)
                self.assertEqual(value["modelName"],"Orion")
                values,_ = detect(dict(asset=dict(extras=dict(vehicle=dict(
                    manufacturer=make,displayName=label)))), "example.glb")
                self.assertEqual(values["modelName"],"Orion")
                value.update(name=label+" (2024)",modelYear="2024")
                self.assertEqual(list(labels("sample",value).values()),[make,"Orion (2024)"])
                ui = SimpleNamespace(p=value,fields={k:Mock() for k in value},
                                     identity_preview=Mock(),identity_values=lambda:value)
                IdentityEditor.render_identity(ui)
                self.assertEqual(ui.identity_preview.setText.call_args.args[0].splitlines()[2],
                                 "ORION (2024)")

    def test_legacy_labels_require_exact_manifest(self):
        from vehicle_runtime.library import verified_labels
        identity = dict(name="STRASSE Orion",manufacturer="Straße")
        words = labels("sample",identity)
        make,name = [f"{k:08x}" for k in words]
        item = dict(modelId="sample",labelVersion=1,identity=identity,
                    localization={make:"Straße",name:"E Orion"})
        self.assertEqual(list(verified_labels(item).values()),["Straße","E Orion"])
        with self.assertRaisesRegex(ValueError,"version"):
            verified_labels(dict(item,labelVersion=True))
        item["localization"][name] = "Unrelated"
        with self.assertRaisesRegex(ValueError,"Recompile"):
            verified_labels(item)

    def test_label_set_is_order_independent_and_utf8(self):
        from vehicle_runtime.library import session_labels
        def entry(model,make,name):
            identity = dict(manufacturer=make,name=name)
            return dict(modelId=model,labelVersion=1,identity=identity,
                        localization={f"{k:08x}":v for k,v in labels(model,identity).items()})
        rows = [entry("dawn","Møller","Møller Étoile"),dict(modelId="old"),
                entry("aurora","","星")]
        expected = ("vsdk_name_aurora\t星\nvsdk_name_dawn\tÉtoile\nvsdk_make_dawn\tMøller\n").encode()
        self.assertEqual(session_labels(rows),({"aurora":False,"dawn":True},expected))
        self.assertEqual(session_labels(rows),session_labels(reversed(rows)))
        for text in ("界"*86, "Ä\tB", "Ä\nB", "Ä~B"):
            with self.assertRaisesRegex(ValueError,"UTF-8"):
                entry("dawn","",text)

    def test_explicit(self):
        d,s=detect(dict(asset=dict(extras=dict(vehicle=dict(make='Example Motors',model='A1',trim='R'))),
                        nodes=[dict(extras=dict(modelYear=2020))]),'free_test_car.glb')
        self.assertEqual(full_name(d),'Example Motors A1 R')
        self.assertEqual(d['modelYear'],'2020')
        self.assertIn('nodes',s['modelYear'])
        self.assertRaises(ValueError,valid_year,'20.5')

    def test_stable_keys(self):
        d=dict(name='Example Motors T',manufacturer='Example Motors',model='example_t')
        migrate(d)
        before=labels(d['model'],d)
        h=model_hash(d['model'])
        d['name']='Changed'
        after=labels(d['model'],d)
        self.assertEqual(before.keys(),after.keys())
        self.assertNotEqual(before,after)
        self.assertEqual(h,model_hash(d['model']))
        self.assertEqual(d['modelName'],'T')
