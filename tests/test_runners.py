import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import project
from vehicle_runtime import runners, library
from vehicle_runtime.local_pairing import approval_path, RUNNER_PROFILES


class RunnerProfiles(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve(strict=True)
        for mod in (runners,library):
            stub=patch.object(mod,"HOME",self.home)
            stub.start()
            self.addCleanup(stub.stop)
        self.exe=self.home/"vodka.exe"
        self.exe.write_bytes(b"synthetic executable")
        self.key=runners.add(self.exe)
        self.root=runners.directory(self.key)

    def test_empty_setup_offers_runner_selection(self):
        with self.assertRaisesRegex(ValueError, "Select runner folder.*Prepare modded game environment"):
            runners.require(runners.REFERENCE)

    def test_filename_does_not_authorize_execution(self):
        self.assertEqual(self.key,runners.add(self.exe))
        self.assertEqual(runners.inspect(self.key)["abi"],0)
        with self.assertRaisesRegex(ValueError,"startup adapter"):
            runners.require(self.key)

    def test_local_evaluation_is_bound_to_exact_host_path_and_component_set(self):
        with patch.dict("os.environ", {"LOCALAPPDATA": str(self.home)}):
            pair = {}
            for name in runners.COMPONENTS:
                path = self.exe.parent / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                pair[name] = project.digest(path)
            local = approval_path(self.exe)
            local.parent.mkdir(parents=True)
            local.write_text(json.dumps({
                "schema": 1, "runner": "vodka-072", "titleBuild": runners.BUILD,
                "startupAbi": 1, "upstreamRevision": RUNNER_PROFILES["vodka-072"][0],
                "hostSha256": project.digest(self.exe), "componentSha256": pair,
                "scope": "local-native-evaluation",
            }), encoding="utf-8")
            with patch.dict(runners.COMPONENTS, pair):
                self.assertEqual(runners.inspect(self.key)["error"], "No modded game environment configured")
                with self.assertRaisesRegex(ValueError, "Prepare modded game environment.*packs.rpf"):
                    runners.require(self.key)
                (self.exe.parent / "vise_core.dll").write_bytes(b"modified")
                self.assertIn("vise_core.dll", runners.inspect(self.key)["missing"])
                elsewhere = self.home / "other" / self.exe.name
                elsewhere.parent.mkdir()
                elsewhere.write_bytes(self.exe.read_bytes())
                self.assertEqual(runners.inspect(runners.add(elsewhere))["abi"], 0)
                self.exe.write_bytes(b"modified host")
                self.assertEqual(runners.inspect(self.key)["abi"], 0)

    def test_display_distinguishes_unknown_and_stock_abi_zero(self):
        from runner_status import format_status
        from vehicle_runtime import runner_dependencies
        unknown = runners.inspect(self.key, display=True)
        text = format_status(unknown)
        from types import SimpleNamespace
        from workspace import Workspace
        self.assertEqual(Workspace.runner_summary(SimpleNamespace(runner_key=self.key)), text)
        self.assertIn("Unknown executable", text)
        self.assertIn("Startup ABI capability · Unknown", text)
        self.assertIn("Native add-on readiness · Blocked", text)
        self.assertIn("reviewed ABI-1 pair", text)
        with self.assertRaisesRegex(ValueError, "startup adapter"):
            runners.require(self.key)
        fingerprint = project.digest(self.exe)
        with patch.dict(runners.HOSTS, {fingerprint: ("Vodka 0.7.2 stock", 0)}), \
                patch.object(runner_dependencies, "requirements", return_value={"shaderFiles": [],
                             "agilityFiles": {}, "agilityPackage": "fixture"}):
            stock = runners.inspect(self.key, display=True)
            self.assertTrue(stock["recognized"])
            self.assertEqual(stock["version"], "0.7.2")
            self.assertEqual(stock["abi"], 0)
            self.assertEqual(stock["pairing_status"], "not-authorized")
            self.assertEqual(stock["dependency_status"], "available")
            text = format_status(stock)
            self.assertIn("ABI 0", text)
            self.assertIn("documented ABI-1 runner build", text)
            self.assertIn("Native add-on readiness · Blocked", text)
            with self.assertRaisesRegex(ValueError, "startup adapter"):
                runners.require(self.key)

    def test_display_independently_reports_title_pairing_and_runtime(self):
        from runner_status import format_status
        from vehicle_runtime import runner_dependencies
        fingerprint = project.digest(self.exe)
        component = self.home / "vise_core.dll"
        components = {component.name: hashlib.sha256(b"component").hexdigest()}
        shader = self.home / "shader-replace/test.compute.dxil"
        agility = self.home / "D3D12/D3D12Core.dll"
        spec = {"shaderFiles": ["test.compute.dxil"],
                "agilityFiles": {agility.name: hashlib.sha256(b"runtime").hexdigest()},
                "agilityPackage": "fixture"}
        source = self.home / "source/packs.rpf"
        source.parent.mkdir()
        source.write_bytes(b"fixture")
        pack = self.home / "packs.rpf"
        pack.write_bytes(b"fixture")
        title = self.home / "game.exe"
        title.write_bytes(b"synthetic title")
        base = self.root.parent / "session"
        base.mkdir()
        project.save(self.root / "multi-host.json", dict(root=str(base),provider=runners.PROVIDER,
                     privateArchive=str(pack),process=self.exe.name,
                     arguments=["run",str(title),"--execute","--","-skipToIIS"],
                     environment=dict(VISE_NOTIFY_ONLY="1",LARP_DATA_DIR=str(base/"data"),
                                      LARP_CACHE_DIR=str(base/"cache"))))
        with (
            patch.dict(runners.HOSTS, {fingerprint: ("Vodka 0.7.2 experimental", 1)}),
            patch.object(runners, "VODKA_NATIVE_HOST", fingerprint),
            patch.object(runners, "COMPONENTS", components),
            patch.object(runners, "VODKA_NATIVE_PAIR", components),
            patch.object(runners, "environment", return_value={"archive": str(source)}),
            patch.object(runner_dependencies, "requirements", return_value=spec),
        ):
            status = runners.inspect(self.key, display=True)
            self.assertEqual(status["game"], "unknown")
            self.assertEqual(status["abi"], 1)
            self.assertEqual(status["pairing_status"], "mismatch")
            self.assertEqual(status["dependency_status"], "missing")
            text = format_status(status)
            for message in ("Unsupported fingerprint", "ABI 1", "Missing or incompatible components",
                            "vise_core.dll", "--repair-runtime", "Native add-on readiness · Blocked"):
                self.assertIn(message, text)
            with self.assertRaisesRegex(ValueError, "Unknown game"):
                runners.require(self.key)
            with patch.object(runners, "TITLE", project.digest(title)):
                self.assertEqual(runners.inspect(self.key, display=True)["game"], runners.BUILD)
                with self.assertRaisesRegex(ValueError, "components"):
                    runners.require(self.key)
                component.write_bytes(b"component")
                status = runners.inspect(self.key, display=True)
                self.assertEqual(status["pairing_status"], "verified")
                self.assertEqual(status["dependency_status"], "missing")
                self.assertIn("--repair-runtime", format_status(status))
                with self.assertRaisesRegex(ValueError, "runtime dependencies"):
                    runners.require(self.key)
                shader.parent.mkdir()
                shader.write_bytes(b"DXBC fixture")
                agility.parent.mkdir()
                agility.write_bytes(b"runtime")
                status = runners.inspect(self.key, display=True)
                self.assertEqual(status["dependency_status"], "available")
                self.assertIn("Native add-on readiness · Ready", format_status(status))
                self.assertEqual(runners.require(self.key), self.root)
                with patch.object(runner_dependencies, "requirements", side_effect=ValueError("Invalid runtime profile")):
                    status = runners.inspect(self.key, display=True)
                    self.assertEqual(status["pairing_status"], "verified")
                    self.assertEqual(status["dependency_status"], "unavailable")
                    self.assertIn("Native add-on readiness · Blocked", format_status(status))
                    with self.assertRaisesRegex(ValueError, "Invalid runtime profile"):
                        runners.require(self.key)
                title.unlink()
                status = runners.inspect(self.key, display=True)
                self.assertTrue(status["recognized"])
                self.assertEqual(status["game"], "unavailable")
                self.assertEqual(status["pairing_status"], "verified")
                self.assertEqual(status["dependency_status"], "available")
                self.assertIn("Native add-on readiness · Blocked", format_status(status))
                with self.assertRaises(FileNotFoundError):
                    runners.require(self.key)

    def test_profile_isolation(self):
        self.assertEqual(runners.active(),"reference")
        (self.home/"Installed").mkdir()
        (self.home/"addons.tsv").write_text("unchanged")
        library.refresh(self.root)
        self.assertEqual((self.root/"addons.tsv").read_text(),"")
        self.assertEqual((self.home/"addons.tsv").read_text(),"unchanged")
        for key in ["../other","C:/tmp","", "a"*25]:
            with self.assertRaises(ValueError):
                runners.directory(key)

    def test_known_host_requires_components_and_game(self):
        with patch.dict(runners.HOSTS,{project.digest(self.exe):("fixture",1)}):
            with self.assertRaisesRegex(ValueError,"components"):
                runners.require(self.key)
            source=self.home/"source"/"packs.rpf"
            source.parent.mkdir()
            source.write_bytes(b"fixture")
            with patch.object(runners,"COMPONENTS",{}), patch.object(runners,"environment",return_value={"archive":str(source)}):
                with self.assertRaisesRegex(ValueError,"modded game environment"):
                    runners.require(self.key)
                base=self.root.parent/"session"
                base.mkdir()
                pack=self.home/"packs.rpf"
                pack.write_bytes(b"fixture")
                project.save(self.home/"multi-host.json",dict(privateArchive=str(self.exe),provider=runners.PROVIDER))
                project.save(self.root/"multi-host.json",dict(root=str(base),provider=runners.PROVIDER,
                    privateArchive=str(pack),process=self.exe.name,arguments=["run",str(self.exe),"--execute","--","-skipToIIS"],
                    environment=dict(VISE_NOTIFY_ONLY="1",LARP_DATA_DIR=str(base/"data"),LARP_CACHE_DIR=str(base/"cache"))))
                with self.assertRaisesRegex(ValueError,"Unknown game"):
                    runners.require(self.key)
                with patch.object(runners,"TITLE",project.digest(self.exe)):
                    self.assertEqual(runners.require(self.key),self.root)
                    self.exe.write_bytes(b"updated version")
                    with self.assertRaises(ValueError):runners.require(self.key)

    def test_isolated_archive_can_live_in_a_separate_tree(self):
        source=self.home/"reference"/"packs.rpf"
        candidate=self.home/"another"/"session"/"packs.rpf"
        for path in (source,candidate):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"same bytes")
        self.assertEqual(runners.isolated_archive(candidate,source),candidate)
        with self.assertRaisesRegex(ValueError,"separate writable test copy"):
            runners.isolated_archive(source,source)
        candidate.unlink()
        candidate.hardlink_to(source)
        with self.assertRaisesRegex(ValueError,"separate writable test copy"):
            runners.isolated_archive(candidate,source)

    def test_manifest_versions_and_capabilities(self):
        from vehicle_runtime.compatibility import Manifest
        from dataclasses import replace
        m=Manifest("test",1,"synthetic")
        m.validate(1)
        self.assertIn("startup-v1",m.capabilities)
        self.assertNotIn("startup-v1",replace(m,adapter=0).capabilities)
        for field,value in (("adapter",2),("runtime","mismatch"),("vise","old"),
                            ("game","unknown"),("packages",(2,)),("schema",2)):
            with self.subTest(field=field),self.assertRaises(ValueError):
                replace(m,**{field:value}).validate(1)

    def test_retire_and_restore(self):
        runners.rename(self.key,"Development")
        marker=self.root/"Installed"/"keep"
        marker.parent.mkdir(exist_ok=True)
        marker.write_bytes(b"keep")
        runners.retire(self.key)
        self.assertNotIn(self.key,runners.profiles())
        self.assertEqual(self.key,runners.add(self.exe))
        self.assertEqual(runners.label(self.key),"Development")
        self.assertEqual(marker.read_bytes(),b"keep")

    def test_duplicate_identity(self):
        for name in ("left","right"):
            folder=self.root/"Installed"/name
            folder.mkdir(parents=True)
            (folder/"package.json").touch()
        def fake(folder):
            return dict(modelId=folder.name,modelHash="0"*16)
        with patch.object(library,"check_build",side_effect=fake),self.assertRaisesRegex(ValueError,"Duplicate"):
            list(library.discover(self.root))

    def test_second_reviewed_pair_is_atomic_and_host_specific(self):
        old={name:hashlib.sha256(("previous "+name).encode()).hexdigest()
             for name in ("core.dll","runtime.asi")}
        newer={}
        paths={}
        for name in old:
            paths[name]=self.home/name
            paths[name].write_bytes(name.encode())
            newer[name]=project.digest(paths[name])
        with patch.object(runners,"COMPONENTS",old), patch.object(runners,"VODKA_NATIVE_PAIR",newer), \
                patch.object(runners,"VODKA_NATIVE_HOST","vodka"):
            self.assertEqual(runners.component_pair("vodka",paths),(newer,[]))
            self.assertTrue(runners.component_pair("larp",paths)[1])
            paths["runtime.asi"].write_bytes(b"previous runtime.asi")
            self.assertTrue(runners.component_pair("vodka",paths)[1])

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_verified_local_component_set_without_reference_host(self):
        from vehicle_runtime import integration

        source=self.home/"pair"
        source.mkdir()
        component=source/"component.dll"
        component.write_bytes(b"verified fixture")
        installed=self.home/"component.dll"
        components={component.name:project.digest(component)}
        with patch.dict(runners.HOSTS,{project.digest(self.exe):("fixture",1)}), \
                patch.object(runners,"COMPONENTS",components), patch("vehicle_runtime.reference_host.idle"):
            component.write_bytes(b"unverified fixture")
            with self.assertRaisesRegex(ValueError,"incompatible source component"):
                integration.change(self.key,component_source=source)
            self.assertFalse(installed.exists())
            component.write_bytes(b"verified fixture")
            integration.change(self.key,component_source=source)
            self.assertEqual(installed.read_bytes(),component.read_bytes())
            integration.change(self.key,restore=True)
            self.assertFalse(installed.exists())

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_repair_rollback_and_restore(self):
        from vehicle_runtime import integration
        source=self.home/"source"/"bin"
        source.mkdir(parents=True)
        (source/"reference.exe").touch()
        project.save(self.home/"multi-host.json",dict(root=str(source.parent),process="reference.exe"))
        files={}
        for name in ("first.dll","second.dll"):
            (source/name).write_bytes(b"new")
            files[name]=project.digest(source/name)
        old=self.home/"first.dll"
        old.write_bytes(b"original")
        real=integration._copy
        def fail(src,dst,h):
            if dst==self.home/"second.dll":raise OSError("disk failure")
            real(src,dst,h)
        with patch.dict(runners.HOSTS,{project.digest(self.exe):("fixture",1)}),patch.object(runners,"COMPONENTS",files),patch("vehicle_runtime.reference_host.idle"):
            with patch.object(integration,"_copy",side_effect=fail),self.assertRaises(OSError):
                integration.change(self.key)
            self.assertEqual(old.read_bytes(),b"original")
            integration.change(self.key)
            self.assertEqual(old.read_bytes(),b"new")
            integration.change(self.key,restore=True)
            self.assertEqual(old.read_bytes(),b"original")
            self.assertFalse((self.home/"second.dll").exists())
