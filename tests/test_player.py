"""Synthetic players only. No downloads, real executables or approval records."""
from pathlib import Path
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from vehicle_runtime import player, runners, local_pairing as policy
from tools import reader_policy


class PlayerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.exe=self.root/"vodka.exe"
        # Folder discovery validates the PE machine before consulting the pairing policy.
        self.exe.write_bytes(b"MZ" + bytes(58) + struct.pack("<I4sH", 64, b"PE\0\0", 0x8664) + b"synthetic host")
        self.host=player.digest(self.exe)
        self.files={name:name.encode() for name in policy.UPSTREAM_097}
        self.pair={name:hashlib.sha256(data).hexdigest() for name,data in self.files.items()}
        for p in (patch.dict(os.environ,LOCALAPPDATA=str(self.root/"local")),
                  patch.object(policy,"UPSTREAM_097",self.pair),
                  patch.object(player,"UPSTREAM_097",self.pair),
                  patch.object(player,"HOSTS",{self.host:"vodka-0.9.0"}),
                  patch.object(player,"executable_architecture",return_value="x64"),
                  patch.object(player,"runtime_errors",return_value=[]),
                  patch("vehicle_runtime.reference_host.idle"),patch("vehicle_runtime.library.locked")):
            p.start()
            self.addCleanup(p.stop)
        self.archive=self.root/player.ASSET
        with zipfile.ZipFile(self.archive,"w") as z:
            for name in (*self.files,*player.NOTICES,"plugins/unrelated.asi","setup.cmd"):
                z.writestr(player.ASSET[:-4]+"/"+name,name.encode())
        self.pin=patch.object(player,"PIN",player.digest(self.archive))
        self.pin.start()
        self.addCleanup(self.pin.stop)

    def enable(self, **kw):
        opts=dict(consent=True,progress=lambda _:None,cancelled=lambda:False)
        with patch.object(player,"fetch",return_value=self.archive):
            player.activate(self.exe,self.host,**(opts|kw))

    def test_player_no_compiler_no_diagnostics_and_offline_reuse(self):
        with patch("subprocess.run") as compiler:
            self.enable()
            compiler.assert_not_called()
        self.assertEqual(len(self.pair),6)
        self.assertEqual(policy.approval(self.exe,self.host)["componentSha256"],self.pair)
        self.assertFalse((self.root/"plugins/vehicle_runtime.asi").exists())
        self.assertFalse((self.root/"plugins/unrelated.asi").exists())
        self.assertFalse((self.root/"setup.cmd").exists())
        with patch.object(player,"fetch") as network:
            player.activate(self.exe,self.host,consent=True,progress=lambda _:None,cancelled=lambda:False)
            network.assert_not_called()
        files={name:self.root/name for name in runners.COMPONENTS}
        def missing():
            return runners.component_pair(self.host,files,self.exe)[1]
        self.assertFalse(missing())
        for key in self.files:
            files[key].write_bytes(b"wrong")
            self.assertIn(key,missing())
            files[key].write_bytes(self.files[key])
        (self.root/"plugins/vehicle_runtime.asi").write_bytes(b"stale")
        self.assertTrue(missing())
        self.assertTrue(player.conflicts(self.root))

    def test_folder_selection_checks_exact_six_file_policy_before_game_setup(self):
        with patch.object(runners, "HOME", self.root/"profiles-home"), \
                patch("vehicle_runtime.runner_dependencies.runtime_errors", return_value=[]):
            key = runners.add(self.root)
            pending = runners.inspect(key, display=True)
            self.assertTrue(pending["player_eligible"])
            self.assertEqual(pending["pairing_status"], "not-authorized")
            self.enable()
            self.assertEqual(runners.add(self.root), key)
            checked = runners.inspect(key, display=True)
            self.assertEqual(checked["pairing_status"], "verified")
            self.assertEqual(checked["game"], "unconfigured")
            self.assertEqual(checked["runtime"], "Optional diagnostics off")
            with self.assertRaises(ValueError):
                runners.require(key)
            (self.root/"profiles/1.0.2.1.json").write_bytes(b"changed")
            self.assertEqual(runners.inspect(key, display=True)["pairing_status"], "mismatch")

    def test_diagnostics_need_distinct_approval(self):
        self.enable()
        path=policy.approval_path(self.exe)
        data=json.loads(path.read_text())
        data["startupArchiveOverlay"]=0
        path.write_text(json.dumps(data))
        self.assertIsNone(policy.approval(self.exe,self.host))
        data["startupArchiveOverlay"]=1
        data["componentSha256"]["plugins/vehicle_runtime.asi"]="a"*64
        path.write_text(json.dumps(data))
        self.assertIsNone(policy.approval(self.exe,self.host))
        data["scope"]="local-native-evaluation"
        path.write_text(json.dumps(data))
        self.assertIsNotNone(policy.approval(self.exe,self.host))
        self.assertIsNone(policy.approval(self.root/"second/vodka.exe",self.host))
        self.assertIsNone(policy.approval(self.exe,"0"*64))
        data["componentSha256"]["vise_core.dll"]="b"*64
        path.write_text(json.dumps(data))
        self.assertIsNone(policy.approval(self.exe,self.host))

    def test_rollback_consent_and_no_overwrite(self):
        with self.assertRaises(PermissionError):
            self.enable(consent=False)
        settings=self.root/"vise.ini"
        settings.write_bytes(b"user")
        with self.assertRaises(InterruptedError):
            self.enable(cancelled=lambda:any((self.root/key).exists() for key in self.pair))
        self.assertFalse(any((self.root/key).exists() for key in self.pair))
        self.assertFalse(policy.approval_path(self.exe).exists())
        self.assertEqual(settings.read_bytes(),b"user")
        other=self.root/"vise_core.dll"
        other.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.enable()
        self.assertEqual(other.read_bytes(),b"keep")

    def test_reject_paths_links_duplicates_and_bad_hash(self):
        root=player.ASSET[:-4]+"/"
        for bad in ("../escape","a:b","CON","trailing.","link","ABC"):
            with zipfile.ZipFile(io.BytesIO(),"w") as z:
                z.writestr(root+"abc",b"x")
                entry=zipfile.ZipInfo(root+bad)
                if bad=="link":
                    entry.external_attr=0o120777 << 16
                z.writestr(entry,b"y")
                with self.assertRaises(ValueError):
                    player.check_entries(z)
        self.archive.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError,"verification"):
            self.enable()
        self.assertFalse(policy.approval_path(self.exe).exists())

    def test_disabled_reader_never_runs_or_downloads(self):
        self.assertFalse(reader_policy.permitted())
        with patch("subprocess.run") as run, patch("urllib.request.urlopen") as network:
            with self.assertRaises(PermissionError):
                reader_policy.reader_command()
            run.assert_not_called()
            network.assert_not_called()
