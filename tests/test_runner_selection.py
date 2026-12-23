import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vehicle_runtime import runners
from vehicle_runtime.runner_selection import preferred, versions, version_hint


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "VehicleForge"
        self.home.mkdir()
        for stub in (patch.object(runners, "HOME", self.home),
                     patch.object(Path, "home", return_value=self.home.parent),
                     patch.dict("os.environ", {"APPDATA": str(self.home.parent)})):
            stub.start()
            self.addCleanup(stub.stop)

    def test_official_stock_081_has_identity_without_startup_abi(self):
        from vehicle_runtime.compatibility import HOSTS, PROFILES
        name, abi = HOSTS["f48d913f99a127c7f398f8f8f375a77fc6ed1d9192754c05b188052cdefda0a5"]
        manifest = PROFILES[name]
        manifest.validate(abi)
        self.assertEqual(manifest.profile_id, "vodka-0.8.1")
        self.assertEqual(abi, 0)
        self.assertNotIn("startup-v1", manifest.capabilities)

    def test_folder_discovery_uses_pe_and_fingerprint_not_name(self):
        import struct
        from vehicle_runtime.runner_selection import folder_candidates, executable_architecture
        root=self.home/"installation"
        folder=root/"unusual"/"nested"
        folder.mkdir(parents=True)
        def pe(path, machine):
            data=bytearray(70)
            data[:2]=b"MZ"
            struct.pack_into("<I",data,60,64)
            data[64:68]=b"PE\0\0"
            struct.pack_into("<H",data,68,machine)
            path.write_bytes(data)
        exe=folder/"custom-runner.exe"
        pe(exe,0x8664)
        other=root/"vodka.exe"
        pe(other,0x14c)
        bogus=root/"larp.exe"
        bogus.write_text("not a PE")
        with patch.dict(runners.HOSTS,{runners.digest(exe):("Vodka 0.7.2 stock",0)}):
            found,hints=folder_candidates(root)
            self.assertEqual(found,[exe])
            self.assertEqual(hints,[])
        self.assertEqual(executable_architecture(other),"x86")
        self.assertIsNone(executable_architecture(bogus))

    def test_folder_choice_prioritizes_verified_version_and_manual_target(self):
        from vehicle_runtime.runner_selection import preferred_in_folder
        def row(profile,abi=1):
            return dict(profile_id=profile,abi=abi,pairing_status="verified",
                        dependency_status="available",error="")
        rows={"old":row("vodka-072"),"new":row("vodka-0.8.1"),
              "pascal":row("pascalvodka-0.9.10"),"stock":row("vodka-0.8.1",0)}
        self.assertEqual(preferred_in_folder(rows),"new")
        self.assertEqual(preferred_in_folder(rows,"pascalvodka-0.9.10"),"pascal")

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_prefer_complete_standard_release_and_preserve_manual_choice(self):
        installs = {}
        for profile in ("vodka-072", "vodka-0.8.1", "pascalvodka-0.9.10"):
            exe = self.home/"RunnerBuilds"/profile/"evaluation-pair/vodka.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(profile.encode())
            installs[profile] = exe
        def status(key, **kwargs):
            if key == runners.REFERENCE:
                raise FileNotFoundError
            return dict(profile_id=runners.executable(key).read_text(), abi=1,
                        pairing_status="verified", dependency_status="available", error="")
        with patch.object(runners, "inspect", side_effect=status):
            runners.detect()
            self.assertEqual(runners.executable(runners.active()), installs["vodka-0.8.1"])
            old = runners.add(installs["vodka-072"])
            runners.save(self.home/"active-runner.json", {"profile": old})
            runners.detect()
            self.assertEqual(runners.active(), old)
            self.assertEqual(len(runners.profiles()), 4)
            self.assertIsNone(preferred({"broken": dict(status(old), dependency_status="missing")}))
            self.assertIsNone(preferred({"bad": dict(status(old), pairing_status="mismatch")}))

    def test_raw_build_and_staged_fork_have_different_trust(self):
        from vehicle_runtime.local_pairing import approval_path
        from vehicle_runtime.compatibility import BUILD
        target = "pascalvodka-0.9.10"
        root = self.home/"build"
        raw = root/"target/release/vodka.exe"
        staged = root/"evaluation-pair/vodka.exe"
        for path in (raw, staged):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"fixture without version metadata")
        fingerprint = runners.digest(raw)
        runners.save(root/"pairing-report.json",{"runner":"vodka-0.8.1"})
        components = {}
        for name in runners.COMPONENTS:
            file = staged.parent/name
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(name.encode())
            components[name] = runners.digest(file)
        with patch.dict("os.environ",{"LOCALAPPDATA":str(self.home.parent)}), patch.dict(runners.COMPONENTS,components):
            policy = approval_path(staged)
            policy.parent.mkdir(parents=True)
            runners.save(policy,dict(schema=1,runner=target,titleBuild=BUILD,startupAbi=1,
                         upstreamRevision=runners.RUNNER_PROFILES[target][0],hostSha256=fingerprint,
                         componentSha256=components,scope="local-native-evaluation"))
            unknown = runners.inspect(runners.add(raw),display=True)
            self.assertIsNone(unknown["profile_id"])
            self.assertIn("No verified runner identity",runners.target_error(target,unknown))
            self.assertEqual(runners.staged_match(raw,fingerprint,target),staged)
            self.assertIsNone(runners.staged_match(raw,fingerprint,"vodka-0.8.1"))
            verified = runners.inspect(runners.add(staged),display=True)
            self.assertEqual(verified["profile_id"],target)
            self.assertFalse(runners.target_error(target,verified))
            self.assertIn(target,runners.target_error("vodka-0.8.1",verified))
            (staged.parent/"vise_core.dll").write_bytes(b"changed")
            self.assertIsNone(runners.staged_match(raw,fingerprint,target))

    def test_untrusted_report_is_only_a_hint(self):
        self.assertEqual(versions()[0], "vodka-0.9.0")
        exe = self.home/"evaluation-pair/vodka.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"unknown")
        key = runners.add(exe)
        fingerprint = runners.digest(exe)
        self.assertIn("unverified", version_hint(exe, fingerprint))
        runners.save(self.home/"pairing-report.json", dict(hostSha256=fingerprint,
                     runner="vodka-0.8.1", upstreamRevision=runners.RUNNER_PROFILES["vodka-0.8.1"][0]))
        self.assertIn("Unverified build report", version_hint(exe, fingerprint))
        self.assertIsNone(runners.inspect(key)["profile_id"])
        self.assertEqual(runners.inspect(key)["abi"], 0)

    def test_redetection_after_in_place_profile_upgrade(self):
        old = self.home/"vodka.exe"
        new = self.home/"another.exe"
        old.touch()
        new.touch()
        key = runners.add(old)
        runners.save(runners.directory(key)/"runner.json", dict(executable=str(new)))
        other = runners.add(old)
        self.assertNotEqual(other, key)
        self.assertEqual(runners.executable(key), new)
        self.assertEqual(runners.add(old), other)
