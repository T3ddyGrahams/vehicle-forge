import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.runner_architecture import inspect_source
from vehicle_runtime import runners
from vehicle_runtime.local_pairing import RUNNER_PROFILES
from vehicle_runtime.runner_dependencies import requirements


class RunnerArchitecture(unittest.TestCase):
    def test_new_release_families_require_independent_startup_approval(self):
        from vehicle_runtime.runner_selection import versions, description
        from tools.runner_architecture import adapter
        for key, binary, count in (("lmb-0.8.1", "larp", 0), ("vodka-0.9.0", "vodka", 197)):
            revision, host, version = RUNNER_PROFILES[key]
            self.assertEqual(host, binary)
            self.assertIn(key, versions())
            self.assertIn("Gameplay validated (prepared host, controller)" if binary == "larp" else "Gameplay validated", description(key))
            self.assertTrue(adapter(key))
            spec = requirements(key, revision)
            self.assertEqual(len(spec["shaderFiles"]), count)
            self.assertTrue(spec["agilityFiles"])
            stocks = [(name, abi) for name, abi in runners.HOSTS.values()
                      if runners.PROFILES[name].profile_id == key]
            self.assertTrue(stocks)
            for name, abi in stocks:
                self.assertEqual(abi, 0)
                self.assertEqual(runners.PROFILES[name].version, version)
            with self.assertRaises(ValueError):
                requirements(key, RUNNER_PROFILES["vodka-0.8.1"][0])

    def test_encoder_launches_cargo_from_refreshed_environment(self):
        from tools import setup_sources
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            built_name = "vehicle-texture-dictionary.exe" if os.name == "nt" else "vehicle-texture-dictionary"
            helper = root/"tools"/built_name
            helper.parent.mkdir()
            other = helper.with_suffix("" if os.name == "nt" else ".exe")
            other.write_bytes(b"foreign fixture")
            manifest = root/"compiler/texture_dictionary/Cargo.toml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('[package]\nrust-version = "1.95"\n')
            output = root/"workspace/ToolBuilds/cargo/release"/built_name
            output.parent.mkdir(parents=True)
            output.write_bytes(b"fixture")
            cargo = str(root/"new-tools/cargo.exe")
            def resolve(name, *, path):
                self.assertEqual(path, str(root/"new-tools"))
                return cargo if name == "cargo" else None
            with patch.object(setup_sources,"__file__",str(helper.parent/"setup_sources.py")), \
                    patch.object(setup_sources,"encoder_ready",return_value=False), \
                    patch.object(setup_sources,"build_environment",return_value={"PATH":str(root/"new-tools")}), \
                    patch.object(setup_sources.shutil,"which",side_effect=resolve), \
                    patch("vehicle_runtime.helper_status.capabilities",return_value={"protectedReader":True}), \
                    patch.object(setup_sources.subprocess,"run",return_value=CompletedProcess([],0,b"")) as run:
                self.assertEqual(setup_sources.prepare_encoder(workspace=root/"workspace"),helper)
            self.assertEqual(run.call_args_list[-1].args[0][0],cargo)
            self.assertEqual(helper.read_bytes(),b"fixture")
            self.assertEqual(other.read_bytes(),b"foreign fixture")

    def test_build_tool_imports_without_studio_paths(self):
        import subprocess
        import sys
        root=Path(__file__).resolve().parents[1]
        script=("import sys; sys.path.insert(0,sys.argv[1]); "
                "from tools.setup_sources import verified_profiles; "
                "from tools.build_runner import source_state; "
                "assert 'project' not in sys.modules")
        with tempfile.TemporaryDirectory() as work:
            subprocess.run([sys.executable,"-I","-c",script,str(root)],cwd=work,check=True)
            result=subprocess.run([sys.executable,"-I",str(root/"tools/build_runner.py"),"--help"],
                                  cwd=work,capture_output=True,text=True,check=True)
            self.assertIn("--check-patch",result.stdout)

    def test_source_zip_provenance_without_git(self):
        from tools.build_runner import source_state
        root=Path(__file__).resolve().parents[1]
        expected=("CMakeLists.txt","runtime.cpp","registry.cpp","probe.cpp",
                  "vehicle_lifecycle.hpp","vehicle_lifecycle_test.cpp",
                  "tools/build_runner.py","tools/build_preflight.py",
                  "tools/runner_architecture.py","tools/runner_dependencies.py",
                  "tools/setup_sources.py","tools/managed_git.py","vehicle_runtime/filesystem.py",
                  "vehicle_runtime/platform_support.py")
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            for name in expected:
                target=folder/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((root/name).read_bytes())
            state=source_state(folder,source_snapshot=True)
            self.assertIsNone(state["commit"])
            self.assertEqual(set(state["nativeInputSha256"]),set(expected))
            (folder/"runtime.cpp").write_text("changed")
            self.assertNotEqual(source_state(folder,source_snapshot=True),state)

    def test_helper_capabilities_distinguish_old_reader_and_unsupported_cpu(self):
        from vehicle_runtime.helper_status import capabilities
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as work:
            exe=Path(work)/"helper.exe"
            self.assertIsNone(capabilities(exe))
            exe.touch()
            with patch("vehicle_runtime.helper_status.subprocess.run",return_value=SimpleNamespace(returncode=1,stdout=b"usage")):
                self.assertIsNone(capabilities(exe))
            with patch("vehicle_runtime.helper_status.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=b"vehicle-forge-helper-v1 stock-reader-v1 avx2=0\n")):
                self.assertEqual(capabilities(exe),{"protectedReader":False})
            with patch("vehicle_runtime.helper_status.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=b"vehicle-forge-helper-v1 stock-reader-v1 avx2=1\n")):
                self.assertEqual(capabilities(exe),{"protectedReader":True})

    def test_builder_preserves_inherited_empty_git_config_values(self):
        import os
        import subprocess
        import sys
        root=Path(__file__).resolve().parents[1]
        script=("import sys,os,subprocess; sys.path.insert(0,sys.argv[1]); "
                "from tools.managed_git import apply_process_environment; "
                "apply_process_environment(dict(os.environ)); "
                "subprocess.run(['git','config','--get','credential.helper'],check=True)")
        env=dict(os.environ,GIT_CONFIG_COUNT="1",GIT_CONFIG_KEY_0="credential.helper",GIT_CONFIG_VALUE_0="")
        with tempfile.TemporaryDirectory() as work:
            subprocess.run([sys.executable,"-I","-c",script,str(root)],cwd=work,env=env,check=True,capture_output=True)

    def test_filesystem_prerequisites(self):
        from vehicle_runtime import filesystem as fs
        with patch.object(fs,"volume_info",return_value=("exFAT",0)):
            fs.require_build_volume(Path("D:/workspace"))
            with self.assertRaisesRegex(ValueError,"hardlink support"):
                fs.require_shared_game_volume(Path("D:/games"))
        with patch.object(fs,"volume_info",return_value=("FAT32",0)):
            with self.assertRaisesRegex(ValueError,"FAT32"):
                fs.require_build_volume(Path("D:/workspace"))

    def test_scoped_trust_for_managed_clone_with_git_ownership_simulation(self):
        import os
        import subprocess
        from tools import managed_git,setup_sources
        with tempfile.TemporaryDirectory() as work:
            root=Path(work).resolve()
            origin=root/"origin"
            origin.mkdir()
            env=dict(os.environ)
            # Hosted Windows images can have a globally trusted wildcard.
            # Use a private fixture configuration so the negative ownership
            # assertion actually exercises the authorization boundary.
            config=root/"gitconfig"
            config.touch()
            env["GIT_CONFIG_GLOBAL"]=str(config)
            env["GIT_CONFIG_NOSYSTEM"]="1"
            for name in tuple(env):
                if name in ("GIT_CONFIG_COUNT","GIT_CONFIG_PARAMETERS") or name.startswith(("GIT_CONFIG_KEY_","GIT_CONFIG_VALUE_")):
                    env.pop(name)
            subprocess.run(["git","init",str(origin)],check=True,capture_output=True,env=env)
            (origin/"README.md").write_text("fixture")
            subprocess.run(["git","-C",str(origin),"add","README.md"],check=True,env=env)
            subprocess.run(["git","-C",str(origin),"-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-m","fixture"],check=True,capture_output=True,env=env)
            revision=subprocess.check_output(["git","-C",str(origin),"rev-parse","HEAD"],text=True,env=env).strip()
            parent=root/"sources"
            parent.mkdir()
            env["GIT_TEST_ASSUME_DIFFERENT_OWNER"]="1"
            # The file:// upload-pack process can drop per-command configuration.
            # Trust only the fixture origin in this temporary Git config. Keep the
            # new checkout untrusted until the managed approval below.
            for folder in (origin, origin/".git"):
                subprocess.run(["git", "config", "--file", str(config), "--add", "safe.directory",
                                folder.as_posix()], check=True, env=env)
            with patch.dict(os.environ,LOCALAPPDATA=str(root/"appdata")), \
                    patch.object(managed_git,"ownership_required",return_value=True), \
                    patch.object(setup_sources,"build_environment",return_value=env):
                target=setup_sources.checkout(parent,"fixture",origin.as_uri(),revision)
                denied=subprocess.run(["git","-C",str(target),"rev-parse","HEAD"],env=env,capture_output=True,text=True)
                self.assertNotEqual(denied.returncode,0)
                self.assertIn("dubious ownership",denied.stderr)
                scoped=managed_git.managed_environment((target,),env)
                self.assertEqual(subprocess.check_output(["git","-C",str(target),"rev-parse","HEAD"],env=scoped,text=True).strip(),revision)
                self.assertEqual(setup_sources.checkout(parent,"fixture",origin.as_uri(),revision),target)
                self.assertNotIn("*",scoped.values())
                self.assertIn("safe.directory",scoped.values())
                self.assertIn(target.as_posix(),scoped.values())
                (target/".git/hooks/pre-commit").write_text("unexpected")
                with self.assertRaisesRegex(ValueError,"hooks"):
                    managed_git.managed_environment((target,),env)

    def test_cached_source_checkout_must_match_requested_revision(self):
        from tools.setup_sources import checkout
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)/"vodka-072"
            folder.mkdir()
            with patch("tools.setup_sources.git",return_value="wrong"):
                with self.assertRaisesRegex(ValueError,"does not match"):
                    checkout(Path(work),"vodka-072","unused","expected")
            with patch("tools.setup_sources.git",return_value="expected"):
                self.assertEqual(checkout(Path(work),"vodka-072","unused","expected"),folder)

    def test_prepared_title_profiles_are_fingerprint_checked(self):
        import hashlib
        from tools.setup_sources import verified_profiles
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            data=b"fixture"
            (folder/"profile.json").write_bytes(data)
            expected={"profiles/profile.json":hashlib.sha256(data).hexdigest()}
            with patch("tools.setup_sources.COMPONENTS",expected):
                self.assertTrue(verified_profiles(folder))
                (folder/"profile.json").write_bytes(b"modified")
                self.assertFalse(verified_profiles(folder))

    def test_inventory_and_family(self):
        for name, (revision, binary, _) in RUNNER_PROFILES.items():
            if binary == "vodka":
                spec = requirements(name, revision)
                self.assertEqual(name, spec["runner"])
                self.assertEqual(len(spec["shaderFiles"]), len(set(spec["shaderFiles"])))
                self.assertTrue(all(".." not in Path(f).parts and not Path(f).is_absolute()
                                    for f in spec["shaderFiles"]))
        with self.assertRaises(ValueError):
            requirements("pascalvodka-0.8.1", RUNNER_PROFILES["vodka-0.8.1"][0])

    def test_pascal_variants_follow_upstream_build(self):
        for name, count, od in (("pascalvodka-0.7.8", 182, False),
                                ("pascalvodka-0.8.1", 183, True),
                                ("pascalvodka-0.9.10", 201, True),
                                ("vodka-0.8.1", 197, True)):
            files = requirements(name, RUNNER_PROFILES[name][0])["shaderFiles"]
            self.assertEqual(len(files), count)
            self.assertEqual(any(f.startswith("nvidia-od/") for f in files), od)
            self.assertEqual(any(f.endswith(".miss.dxil") for f in files), name.startswith("pascal"))

    def test_source_callback_must_precede_dll_attachment(self):
        rev = RUNNER_PROFILES["vodka-0.8.1"][0]
        run = "spawn_main(dlls, larp_hle::modules::placement::title_thread)"
        loader = 'pub unsafe fn spawn_main( .name("title-main".into()).spawn(move || { on_start(); dll.attach() self.run_tls_callbacks entry('
        with patch("tools.runner_architecture.git", side_effect=[rev, loader, run, "", ""]):
            self.assertEqual(inspect_source("."), ("vodka-0.8.1", rev, False))
        with patch("tools.runner_architecture.git", side_effect=[rev, loader.replace("on_start();", ""), run]):
            with self.assertRaisesRegex(ValueError, "callback"):
                inspect_source(".")

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_update_preserves_cache_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            first, second = folder / "first.exe", folder / "second.exe"
            first.touch()
            second.touch()
            with patch.object(runners, "HOME", folder), patch("vehicle_runtime.library.locked"), \
                    patch("vehicle_runtime.reference_host.idle"), patch.object(runners, "approval") as policy:
                key = runners.add(first)
                root = runners.directory(key)
                (root/"multi-host.json").write_text("{}")
                cache = root.parent/"session/cache/shaders/test"
                cache.parent.mkdir(parents=True)
                cache.write_bytes(b"keep")
                policy.side_effect = [{"runner":"vodka-072"}, {"runner":"pascalvodka-0.9.10"}]
                with self.assertRaisesRegex(ValueError, "same family"):
                    runners.update_host(key, second)
                policy.side_effect = None
                policy.return_value = {"runner":"vodka-0.8.1"}
                with patch.object(runners, "require", side_effect=ValueError("broken")):
                    with self.assertRaisesRegex(ValueError, "broken"):
                        runners.update_host(key, second)
                self.assertEqual(runners.executable(key), first)
                with patch.object(runners, "require"):
                    runners.update_host(key, second)
                self.assertEqual(runners.executable(key), second)
                self.assertEqual(cache.read_bytes(), b"keep")
