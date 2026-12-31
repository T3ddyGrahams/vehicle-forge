from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np
import project
from glb_geometry import validate_links
from import_rules import Analysis,apply_verified,dimensions,parts,materials,geometry,fit


def sample():
    a=Analysis.__new__(Analysis)
    a.key="fit.axes"
    a.data={}
    a.rows=[]
    a.doc={"nodes":[],"meshes":[],"materials":[]}
    a.p={"fit":{},"identityOrigins":{},"template":"phoenix",
         "config":{"wheel_source":"native","orientation":[0,0,0,1],"material_overrides":{}}}
    a.scene={"seats":{},"wheels":{},"bounds":[[-1,0,-2],[1,1.5,2]],"matrices":{},"backwards":False}
    return a


class ImportRules(unittest.TestCase):
    def test_native_brake_default_without_optional_auto_import(self):
        p = sample().p
        for mode in ("auto", "compatibility", "manual"):
            p["config"]["import_mode"] = mode
            self.assertNotIn("brake_scale", project.effective_fit(p))
            self.assertNotIn("orient_right_wheels", project.effective_fit(p))
            self.assertEqual(p["fit"], {})
        p["fit"]["brake_scale"] = .65
        self.assertEqual(project.effective_fit(p)["brake_scale"], .65)
        p["fit"].clear()
        for value in (False, True):
            p["fit"]["orient_right_wheels"] = value
            self.assertNotIn("orient_right_wheels", project.effective_fit(p))
            self.assertIs(p["fit"]["orient_right_wheels"], value)
        p["config"]["wheel_source"] = "imported"
        self.assertNotIn("orient_right_wheels", project.effective_fit(p))
        self.assertNotIn("brake_scale", project.effective_fit(p))
        del p["config"]["wheel_source"]
        self.assertNotIn("orient_right_wheels", project.effective_fit(p))

    def test_donor_catalog_replaces_legacy_auto_scale_without_editing_project(self):
        from donor_profiles import PINS
        from main import Studio
        from unittest.mock import Mock
        from vehicle_fit import NATIVE_BRAKE_SCALE
        for donor in PINS:
            with self.subTest(donor=donor):
                a = sample()
                a.p["template"] = donor
                a.p["config"]["seat_preview"] = {}
                apply_verified(a.p,a.doc,b"")
                fit = a.p["fit"]
                self.assertNotIn("brake_scale", fit)
                self.assertNotIn("orient_right_wheels", fit)
                fit["brake_scale"] = NATIVE_BRAKE_SCALE
                self.assertNotIn("brake_scale", project.effective_fit(a.p))
                self.assertEqual(fit["brake_scale"], NATIVE_BRAKE_SCALE)
                fit["brake_scale"] = .65
                self.assertEqual(project.effective_fit(a.p)["brake_scale"], .65)
                before = dict(fit)
                ui = SimpleNamespace(p=a.p,brakes=Mock())
                Studio.fit_brakes(ui)
                self.assertEqual(fit,{k:v for k,v in before.items() if k != "brake_scale"})
                ui.brakes.setText.assert_called_once_with("Brake scale: inherited")
                a.p["config"]["wheel_source"] = "imported"
                with self.assertRaisesRegex(ValueError,"native wheels"):
                    Studio.fit_brakes(ui)

    def test_visual_cleanup_is_phoenix_only(self):
        from main import Studio
        from unittest.mock import Mock
        for donor in ("phoenix", "deviant"):
            a=sample()
            a.p["template"]=donor
            box=Mock()
            ui=SimpleNamespace(p=a.p, attachments={"part":box}, say=Mock())
            Studio.clean_donor(ui)
            parts(a)
            self.assertEqual(any(r["component"]=="Donor" for r in a.rows), donor=="phoenix")
            if donor=="phoenix":
                box.setChecked.assert_called_once_with(False)
            else:
                box.setChecked.assert_not_called()

    def test_offline_reference_hubs_survive_missing_donor(self):
        from fit_scene import auto_fit
        from import_rules import analyze
        path = project.ROOT / "examples/kiri86/kiri86.glb"
        doc, blob = project.read_geometry_source(path)
        p = project.new(path)
        p["config"].update(auto_fit(doc, blob, p["config"]))
        with patch("reference_data.reference", side_effect=ValueError("Prepare donor resources")):
            report = analyze(p, doc, blob)
        measured = report["measurements"]
        self.assertEqual(set(measured["wheels"]), {"lf", "rf", "lr", "rr"})
        self.assertEqual(measured["separate_wheel_roots"], 4)
        self.assertAlmostEqual(measured["fit"]["axles"][0], 2.459, places=3)
        self.assertNotIn("score", measured["fit"])
        self.assertTrue(any(i["severity"] == "Blocking" and "Prepare donor" in i["cause"]
                            for i in report["issues"]))

    def test_fit_names_the_active_donor(self):
        a=sample()
        a.p["template"]="deviant"
        mounts=[{"bone":"wheel_"+k,"centre":[x,-z,0]}
                for k,x,z in (("lf",-1,-2),("rf",1,-2),("lr",-1,2),("rr",1,2))]
        a.scene["wheels"]={m["bone"][6:]:dict(center=[x,0,-y],radius=1,node=k)
                           for k,m in enumerate(mounts) for x,y,_ in [m["centre"]]}
        with patch("import_rules.reference_data.reference",return_value=(None,{"wheel_mounts":mounts})) as ref:
            fit(a)
        ref.assert_called_once_with("deviant.zft")
        self.assertTrue(any(r["component"].startswith("Deviant") for r in a.rows))

    def test_donor_comparison(self):
        from copy import deepcopy
        from import_rules import donor_comparison
        from donor_profiles import TIERS
        a = sample()
        a.key = "fit.profiles"
        a.p["template"] = "selected"
        a.p["config"]["panels"] = {"hood":[{"node":"moving"}]}
        before = deepcopy(a.p)
        positions = {"lf":(-1,-2),"rf":(1,-2),"lr":(-1,2),"rr":(1,2)}
        a.scene["wheels"] = {k:dict(center=[x,0,z]) for k,(x,z) in positions.items()}
        a.data = dict(fit=dimensions(a.scene),profile={})
        donors = ("selected","equal","better","incomplete","moved","bad_pin","missing_panel")
        pins = {n:tuple(n+t for t in TIERS) for n in donors}
        def reference(filename):
            name, tier = next((n,t) for n in donors for t in TIERS if n+t+".zft"==filename)
            if name=="incomplete" and tier=="_mid":
                raise ValueError("Missing local reference")
            names = ["chassis", *("wheel_"+k for k in positions)]
            if name!="missing_panel":
                names.append("bonnet_mesh")
            if tier=="_mid" and name=="moved":
                names.reverse()
            length = 1.25 if name=="selected" else 1
            return None, dict(source_sha256="changed" if name=="bad_pin" else name+tier,
                wheel_mounts=[dict(bone="wheel_"+k,centre=[x,-z*length,0]) for k,(x,z) in positions.items()],
                drawable=dict(skeleton=[dict(name=n,parent=0 if i else None) for i,n in enumerate(names)]))
        with patch("donor_profiles.PINS",pins), patch("reference_data.reference",side_effect=reference):
            donor_comparison(a)
            profile = a.data["profile"]
            self.assertEqual(a.p,before)
            self.assertEqual(profile["alternatives"],["better","equal"])
            self.assertEqual([(r["score"],r["donor"]) for r in profile["geometryComparison"]],
                             [(100,"better"),(100,"equal"),(80,"selected")])
            self.assertEqual([r["donor"] for r in profile["unavailable"]],
                             ["bad_pin","incomplete","missing_panel","moved"])
            self.assertTrue(any("No clear" in r["action"] for r in a.rows))
            self.assertTrue(all(r["severity"]=="Info" for r in a.rows))
            a.p["config"]["seat_preview"] = {"left":{}}
            donor_comparison(a)
            self.assertFalse(profile["alternatives"])
            self.assertTrue(any("seat_dside_f" in r["reason"] for r in profile["unavailable"]))
            a.p["config"]["apply_seat_anchors"] = False
            donor_comparison(a)
            self.assertEqual(profile["alternatives"],["better","equal"])
            a.scene["wheels"]["lf"]["center"][0] = float("nan")
            donor_comparison(a)
            self.assertEqual(a.data["profile"]["geometryComparison"],[])

    def test_fit(self):
        a=sample()
        mounts={k:[x,0,z] for k,x,z in (("lf",-1,-2),("rf",1,-2),("lr",-1,2),("rr",1,2))}
        for units in (.01,1,100):
            a.scene["wheels"]={k:dict(center=np.array(v)*units) for k,v in mounts.items()}
            d=dimensions(a.scene,mounts)
            self.assertEqual(d["score"],100)
            self.assertAlmostEqual(d["estimated_scale"],1/units)
        a.scene["wheels"]["lf"]["center"][0]*=2
        self.assertLess(dimensions(a.scene,mounts)["score"],90)

    def test_parts(self):
        a=sample()
        a.key="scene.parts"
        a.doc["nodes"]=[{"name":"Interior","children":[1,2]},{"name":"Seat A"},{"name":"Seat B"}]
        a.scene["seats"]={"left":{},"right":{}}
        parts(a)
        self.assertEqual(a.data["components"]["seat"],[1,2])
        a.p["fit"]["brake_scale"]=.65
        a.p["config"]["seat_preview"]={"right":{"yaw":25}}
        apply_verified(a.p,a.doc,b"")
        self.assertEqual(a.p["fit"]["brake_scale"],.65)
        self.assertEqual(a.p["config"]["seat_preview"]["right"]["yaw"],25)
        self.assertFalse(apply_verified(a.p,a.doc,b""))

    def test_geometry(self):
        a=sample()
        a.key="mesh.integrity"
        a.doc["nodes"]=[{"mesh":-1}]
        with self.assertRaisesRegex(ValueError,"invalid meshes"):
            validate_links(a.doc)
        a.doc["materials"]=[{}]
        a.doc["meshes"]=[dict(primitives=[dict(attributes={"POSITION":0},material=0)])]
        a.blob=b""
        with patch("import_rules.array",return_value=np.zeros((3,3))):
            geometry(a)
        self.assertEqual(a.data["geometry"]["degenerate"],1)
        self.assertEqual(a.data["geometry"]["missing_normals"],1)

    def test_materials(self):
        a=sample()
        a.key="material.pbr"
        a.doc["materials"]=[{"name":"dark","pbrMetallicRoughness":{"baseColorFactor":[0,0,0,1]}}]
        materials(a)
        self.assertTrue(any("near-black" in i["cause"] for i in a.rows))
        self.assertEqual(a.doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"],[0,0,0,1])

    def test_registered_checks_use_analysis_and_report_internal_failures(self):
        import import_rules as rules
        import inspect, tempfile
        from pathlib import Path
        self.assertIs(dict(rules.CHECKS)["motion.bindings"],rules.bindings)
        for key, check in rules.CHECKS:
            inspect.signature(check).bind(sample())
        a=sample()
        def bad(check):
            raise TypeError("broken internal check")
        with tempfile.TemporaryDirectory() as tmp, patch("project.workspace_paths.root",return_value=Path(tmp)), \
                patch.object(rules,"CHECKS",[("motion.bindings", bad)]), \
                patch.object(rules,"Analysis",return_value=a), \
                patch.object(rules,"preflight",return_value=(None,None,[])), self.assertLogs("import_rules","ERROR"):
            result=rules.analyze(dict(model="example"),{},b"")
            self.assertIn("TypeError: broken internal check",(Path(tmp)/"error.log").read_text())
        issue=result["issues"][0]
        self.assertEqual(issue["severity"],"Blocking")
        self.assertTrue(issue["internal"])
        self.assertIsNone(issue["page"])
        self.assertNotIn("broken internal check",str(issue))

    def test_analysis_keeps_the_emitter_for_a_new_moving_section(self):
        from import_rules import CHECKS
        bindings=dict(CHECKS)["motion.bindings"]
        a=sample()
        a.key="motion.bindings"
        a.selected_path="local"
        a.blob=b""
        a.doc.update(nodes=[dict(mesh=0)],materials=[{}],
                     asset={"generator":"Vehicle Forge"},extras={"sourceModel":"source"},
                     meshes=[dict(primitives=[dict(material=0,extras={"gta5LightChannel":7})])])
        bones=[dict(name=n,index=i,parent=p) for i,(n,p) in
               enumerate((("chassis",65535),("boot",0),("boot_mesh",1),("indicator_lr",0)))]
        a.selected_reference={"drawable":{"skeleton":bones}}
        row=dict(role="light",name="chip",notes=[],shader="5a693bbe")
        a.data["materials"]=[row]
        lamp=dict(material=0,yaw=180.,role="indicator",side="left")
        data=dict(lamps={},all_emitters={"0:0:0":lamp},regions={"0:0:0":list(range(6))},
                  rear={},manual={})
        a.lights=data,dict(automotive=[row],materials=[{}]),{}
        rig=SimpleNamespace(details={},warnings=[],selected={},joints={"trunk":"boot_mesh"},
                            fixed_glass={(0,0):dict.fromkeys((3,4,5),"boot_mesh")})
        cabin=dict(diagnostics={"warnings":[]},offsets={},primitives=[])
        damage=SimpleNamespace(regions=dict.fromkeys(range(len(bones)),0))
        with (patch("reference_fragment.ReferenceFragment"),
              patch("deformation_lattice.DamageMap.from_stock",return_value=damage),
              patch("articulation.plan",return_value=rig),
              patch("occupant_pipeline.prepare",return_value=cabin),
              patch("import_rules.beam_layout")):
            bindings(a)
        self.assertEqual(len(a.data["lampSwitches"]),2)
        self.assertEqual(a.data["lampSwitches"]["0:0:0"]["joint"],"indicator_lr")
        warning,=[r for r in a.rows if r["component"]=="Lighting"]
        self.assertEqual(warning["severity"],"Warning")
        self.assertEqual(warning["target"],("material",0))
        self.assertIn("indicator_lr",warning["cause"])
        self.assertEqual(list(data["all_emitters"]),["0:0:0"])

    def test_bindings(self):
        from import_rules import bindings,readiness
        a=sample()
        a.key="motion.bindings"
        a.selected_path="local"
        a.blob=b""
        a.selected_reference={"drawable":{"skeleton":[]}}
        a.data["materials"]=[{"role":"glass"}]
        rig=SimpleNamespace(details={"boot":{"primitives":4}},warnings=["Door outside its damage region."])
        cabin=dict(diagnostics={"warnings":["Steering pivot not isolated."]},offsets={},primitives=[])
        self.assertEqual(readiness(a.rows)[0],"ready")
        with patch("reference_fragment.ReferenceFragment"),patch("deformation_lattice.DamageMap.from_stock"),\
                patch("articulation.plan",return_value=rig),patch("occupant_pipeline.prepare",return_value=cabin):
            with patch("wheel_fit.resolve") as resolve:
                bindings(a)
                resolve.assert_not_called()
            self.assertEqual(readiness(a.rows)[0],"review")
            self.assertEqual(a.data["movingParts"],rig.details)
            self.assertEqual(set(i["component"] for i in a.rows),{"Glass","Cabin","Moving parts","Native parts"})
            a.p["config"].update(wheel_source="imported",wheels={"lf":{}})
            with patch("wheel_fit.resolve",side_effect=ValueError("Duplicate wheel geometry")):
                bindings(a)
        self.assertEqual(readiness(a.rows)[0],"blocked")
        self.assertTrue(any("Duplicate wheel" in i["cause"] and i["page"]==5 for i in a.rows))

    def test_visibility_uses_alpha_mode_and_flags_missing_source_maps(self):
        a=sample()
        a.key="material.pbr"
        a.doc.update(nodes=[dict(mesh=0,name="number_plate"),dict(mesh=1,name="dashboard")],
                     meshes=[dict(primitives=[dict(material=i)]) for i in range(2)],
                     extras=dict(missingTextures=["trim_detail"]),
                     materials=[dict(name="panel",alphaMode=m,pbrMetallicRoughness=dict(baseColorFactor=[1,1,1,0]))
                                for m in ("MASK","OPAQUE")])
        materials(a)
        self.assertEqual(a.data["plateMaterials"],[0])
        self.assertTrue(any("trim_detail" in i["cause"] for i in a.rows))
        self.assertEqual([i["target"] for i in a.rows if "alpha hides" in i["cause"]],[("material",0)])
