# SPDX-License-Identifier: GPL-3.0-only
"""Separate launchers, private direct hosts and evidence from the running game."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vehicle_runtime import (mod_bundle, mod_evidence, mod_target, moonshot, runner_adapters,
                             runner_contract, runner_release, runner_selection, stock_vfs)


class DirectPlayers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = "moonshot-stock-" + "0" * 64
        self.host = self.root / "larp.exe"

    def test_related_forks_with_embedded_credits(self):
        matches = [(k, runner_adapters.ADAPTERS[k]) for k in ("tequila", "vodka")]
        self.assertEqual(runner_contract._classic_identity(b"recompdev/tequila;vodka build", matches, ""), "vodka")
        self.assertEqual(runner_contract._classic_identity(b"vodka.exe", matches, "Tequila"), "tequila")
        self.assertEqual(runner_contract._classic_identity(b"tequila.exe;vodka build", matches, ""), "tequila")

    def test_a_launcher_is_neither_a_classic_runner_nor_permission_to_execute(self):
        (self.root / "tools").mkdir()
        for name in (moonshot.LAUNCHER, moonshot.RELEASE, "tools/larp-convert.exe", "tools/larp_runtime.dll"):
            (self.root / name).write_bytes(b"partial")
        with patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(moonshot.pending(self.root / moonshot.LAUNCHER), self.root)
            self.assertEqual(moonshot.pending(self.root), self.root)
            self.assertEqual(runner_selection.folder_candidates(self.root), ([], []))
            with self.assertRaises(ValueError):
                moonshot.plan(self.root, lambda: False)
            with self.assertRaises(PermissionError):
                moonshot.prepare(None, None, consent=False, cancelled=lambda: False)
            self.host.touch()
            self.assertIsNone(moonshot.pending(self.root))
            with self.assertRaises(ValueError):
                moonshot.inspect(self.host)

    def test_changed_release_manifest_or_runtime_is_not_an_offline_fallback(self):
        name = moonshot.LAUNCHER
        data = {"version": "0.12.3", "schema_version": 1, "package_format": "moonshot-v1",
                "abi_version": "larp-abi-1", "components": {n: {"abi_version": "larp-abi-1"}
                for n in ("runtime", "launcher", "hal")}}
        data["files"] = {n: "0" * 64 for n in (name, "tools/larp-convert.exe",
                         "tools/larp_hal.dll", "tools/larp_runtime.dll", *moonshot.LIBRARIES)}
        path = self.root / moonshot.RELEASE
        path.write_text(json.dumps(data))
        self.assertEqual(moonshot.distribution(self.root)[0], "0.12.3")
        (self.root / name).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            moonshot.plan(self.root, lambda: False)
        data["files"]["../escape.exe"] = "0" * 64
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            moonshot.distribution(self.root)
        data["files"] = {name: "1" * 64}
        with self.assertRaises(ValueError):
            runner_release._publisher_inventory("lmb", [{"name": moonshot.RELEASE}],
                {name: "2" * 64}, lambda *_: json.dumps(data).encode(), program=name)

    def test_private_launch_uses_title_directly_and_no_inherited_cache(self):
        game = self.root / "game"
        (self.root / "larp-game-dir.txt").write_text(str(game), encoding="utf-8")
        pair = dict(runner=self.target, path=str(self.host), mods=str(self.root / "mods"))
        self.assertTrue(runner_adapters.direct_title(self.target))
        self.assertFalse(runner_adapters.direct_title("lmb-0.8.1"))
        self.assertEqual(mod_target.locations(self.host, self.target)[0], self.root / "mods")
        (self.root / "cache").mkdir()
        raw = runner_adapters.args(self.target, game / "game_scarlett_master.exe")
        env = dict(LARP_PC_DSTORAGE="1", LARP_GAME_DIR="stale", LARP_CACHE_DIR="stale", LARP_MODS_DIR="stale")
        options = runner_contract.direct_paths(pair, self.root, env, raw[3:])
        args = moonshot.launch_arguments(self.host, game, env, [*raw[:3], *options])
        self.assertEqual(args, ["-skipToIIS"])
        self.assertEqual(env["LARP_GAME_DIR"], str(game))
        self.assertEqual(env["LARP_CACHE_DIR"], str(self.root / "cache"))
        self.assertNotIn("LARP_MODS_DIR", env)
        self.assertNotIn("LARP_PC_DSTORAGE", env)
        with self.assertRaises(ValueError):
            moonshot.launch_arguments(self.host, self.root / "other", env, raw)
        with self.assertRaises(ValueError):
            moonshot.launch_arguments(self.host, game, env, raw[:3] + ["--config", "other"])

    def test_no_bakers_or_game_started_by_native_setup(self):
        with patch.dict("os.environ", {"SystemRoot": str(self.root)}), patch("subprocess.run") as run:
            moonshot._vendor_setup(self.root, self.root / "out", self.host, lambda: False)
        self.assertEqual([call.args[0][1] for call in run.call_args_list], ["convert", "verify"])
        for call in run.call_args_list:
            self.assertEqual(Path(call.args[0][0]).name, "larp-convert.exe")
        for flag in ("--readonly-text", "--skip-shaders", "--skip-textures"):
            self.assertIn(flag, run.call_args_list[0].args[0])

    def test_receipt_domains_are_distinct(self):
        for direct, marker in ((False, "VFSESSION2"), (True, "VFSESSION3-DIRECT")):
            root = self.root / marker
            (root / "VehicleForge/session").mkdir(parents=True)
            files = {"VehicleForge/addons.tsv": "0" * 64}
            mod_bundle._receipt(root, files, ("a", "b", "c", "d"), True, direct=direct)
            self.assertEqual((root / "VehicleForge/session/ready.txt").read_text().splitlines()[0], marker)


class NativeEvidence(unittest.TestCase):
    def setUp(self):
        self.runtime = Path("private/runtime")
        self.rows = ["vise_core bootstrap started; version=1; root=" + str(self.runtime),
                     "native map catalog load complete: files=1, entries=12",
                     "live native handler verification: verified=12, skipped=0",
                     "plugin directory load complete: loaded=2, failed=0, plain=0",
                     "xml patch common:/changesets/ccs_core_vehicle_nonrpf.meta base=stock xml_patch: applied=4 "
                     "skipped=0 missing=0 warnings=0 errors=0 conflicts=0",
                     "[stream:intercepted_at_mount] vehicle_metadata.zmt (verified vehicle catalogue bound at native mount)",
                     "redirect common:/sdk_addons/vehiclehandling.zmt -> " +
                     str(self.runtime / "mods/common/sdk_addons/vehiclehandling.zmt")]
        for n, file in enumerate(stock_vfs.stream_keys(["unit"], ["unit"]), 1):
            path = self.runtime / "mods/stream/addon" / file
            kind = 3 if file.endswith(".zft") else 11
            self.rows.extend([f"[stream:bound] {path} (rawIdx={n} typeId={kind} rsc=1)",
                              f"[stream:registered_addon] {path} (registered add-on: rawIdx={n} typeId={kind} strIdx={n})"])

    def status(self, rows):
        return mod_evidence.evaluate(rows, self.runtime, ["unit"], ["unit"])

    def test_incomplete_registration_is_not_gameplay(self):
        self.assertEqual(self.status(self.rows), mod_evidence.REGISTERED)
        for i in range(len(self.rows)):
            self.assertNotEqual(self.status(self.rows[:i] + self.rows[i+1:]), mod_evidence.REGISTERED)
        self.assertEqual(self.status(self.rows * 2), "")
        self.assertEqual(self.status([r.replace("verified=12", "verified=11") for r in self.rows]), "")
        self.assertEqual(self.status(self.rows + [self.rows[-1]]), mod_evidence.INITIALIZED)

    def test_stale_session_cannot_claim_current_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.runtime = root / "VehicleForge/runtime"
            self.runtime.mkdir(parents=True)
            log = self.runtime / "vise.log"
            log.write_text("\n".join(self.rows).replace(str(Path("private/runtime")), str(self.runtime)), encoding="utf8")
            manifest = dict(pairing=dict(hostSha256="a", archiveSha256="b", mods=str(root)), body="c",
                            revisions={"unit":"rev"}, files={"VehicleForge/session/ready.txt": "d"})
            data = dict(pid=1, stamp=3, native=mod_evidence.binding(manifest), revisions=manifest["revisions"],
                        models=["unit"], handling=["unit"], startedNs=log.stat().st_mtime_ns)
            (root/"studio-active.json").write_text(json.dumps(data))
            with patch("vehicle_runtime.package_status.process_stamp", return_value=3):
                self.assertEqual(mod_evidence.current(root, manifest), mod_evidence.REGISTERED)
                data["startedNs"] += 1
                (root/"studio-active.json").write_text(json.dumps(data))
                self.assertEqual(mod_evidence.current(root, manifest), "")
                data["startedNs"] = 1
                (root/"studio-active.json").write_text(json.dumps(data))
                manifest["body"] = "new"
                self.assertEqual(mod_evidence.current(root, manifest), "")
