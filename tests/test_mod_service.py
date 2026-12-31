# SPDX-License-Identifier: GPL-3.0-only
"""Cross-module tests. Never load a plugin or run a runner."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

from tests import test_layered_player as helpers
from vehicle_runtime import (library, mod_service as service, mod_target, mod_transaction,
                             player, reference_host, runners, stock_player)
from vehicle_runtime.core import load

LMB = "lmb-0.8.1"
VODKA = "vodka-0.9.0"


class NativeModService(unittest.TestCase):
    original = helpers.LayeredPlayer.original
    reviewed_original = helpers.LayeredPlayer.reviewed_original

    def setUp(self):
        helpers.LayeredPlayer.setUp(self)
        self.home = library.HOME
        for module in (service, reference_host, mod_target, mod_transaction):
            self.enterContext(patch.object(module, "HOME", self.home))
        self.game = self.root / "Game"
        self.game.mkdir()
        self.title = self.game / "fixture.exe"
        self.title.write_bytes(helpers.payload("fixture"))
        self.archive = self.game / "packs.rpf"
        self.archive.write_bytes(b"untouched")
        self.enterContext(patch("vehicle_runtime.game_environment.source_title", return_value=self.title))
        self.enterContext(patch.object(reference_host, "game_inputs", return_value={"archive": str(self.archive)}))
        folder = self.root / "Components"
        folder.mkdir()
        self.enterContext(patch.object(player, "OFFLINE", folder))
        archive = folder / player.LAYERED_ASSET
        hashes = dict(player.FORGE_0910)
        with zipfile.ZipFile(archive, "x") as z:
            for name in (*hashes, player.MOD_ENTRY, *player.FORGE_NOTICES, *player.MOD_NOTICES):
                data = helpers.payload(name if name.startswith("profiles/") else archive.stem + name)
                z.writestr(archive.stem + "/" + name, data)
                if name == player.MOD_ENTRY:
                    hashes[name] = helpers.sha256(data).hexdigest()
            z.writestr(archive.stem + "/manifest.json", json.dumps(dict(
                schema=1, version=player.FORGE_VERSION, source=player.FORGE_SOURCE,
                upstream=player.FORGE_UPSTREAM, components=hashes)))
        self.enterContext(patch.object(player, "MOD_PIN", hashes[player.MOD_ENTRY]))
        self.enterContext(patch.object(player, "LAYERED_PIN", player.digest(archive)))
        self.enterContext(patch.object(player, "LAYERED_SIZE", archive.stat().st_size))
        self.enterContext(patch.object(service, "_stream_ready", return_value=True))
        self.args = dict(progress=lambda _: None, cancelled=lambda: False)

    def plan(self, family=LMB):
        self.family = family
        self.key, self.host, self.original_sha = self.reviewed_original(family)
        self.base = runners.directory(self.key)
        root = self.host.parent.parent if family == LMB else self.host.parent
        self.mods = root / "mods"
        self.pair = mod_target.pairing(self.host, family)
        self.entry = self.mods / player.MOD_ENTRY
        self.vfs = self.mods / "VehicleForge/runtime/plugins/vise-vfs.asi"
        self.assertEqual(self.pair["mods"], str(self.mods))
        self.assertFalse(self.mods.exists())
        self.assertFalse((root / "lmb.toml").exists())
        self.assertFalse(mod_target.approved(self.pair))

    def apply(self, **kw):
        return service.setup(self.key, self.host, self.family, **{**self.args, "reviewed": self.pair, **kw})

    def ready(self):
        self.apply()
        self.assertTrue(mod_target.approved(self.pair))
        self.assertTrue(self.vfs.is_file())
        self.assertFalse((self.mods / "VehicleForge/runtime/xinput1_4.dll").exists())
        self.assertEqual(service.bind(self.key, lambda msg: None), self.mods)
        self.assertTrue(service.current(self.base))
        self.assertEqual(service.staged(self.base), {})
        self.assertEqual(player.digest(self.host), self.original_sha)
        self.assertEqual(self.archive.read_bytes(), b"untouched")
        self.assertNotIn("privateArchive", load(self.base / "multi-host.json"))
        self.network.assert_not_called()

    def nonempty(self):
        from body_attachments import ATTACHMENT_POLICY
        from startup_family import PLATE_POLICY
        from tests.test_layered_vfs import write_provider
        from vehicle_runtime import catalogue, startup
        rows = [dict(modelId="example", modelHash="0000000000000001",
                     identity=dict(manufacturer="", name="Example", version="1"))]
        self.enterContext(patch.object(service, "_rows", return_value=rows))

        def compile_set(scratch, base):
            self.assertEqual(self.base, base)
            index = write_provider(scratch, ["example"], [])
            index.update(revisions=service._revisions(rows), platePolicy=PLATE_POLICY,
                         attachmentPolicy=ATTACHMENT_POLICY, importedMounts=[], nativeAudio={},
                         packageStore=service.storage_id(base))
            service.save(scratch / "index.json", index)

        def nested(archive, session, packed, body):
            self.assertEqual((archive, packed, body), (self.archive, b"private", "verified"))
            file = session / catalogue.NAME
            file.write_bytes(packed)
            return player.digest(file)

        self.enterContext(patch.object(catalogue, "create", side_effect=nested))
        compiler = self.enterContext(patch.object(startup, "compile_set", side_effect=compile_set))
        return rows, compiler

    def test_catalogue_capacity_requires_approved_config_and_actual_entry_export(self):
        from vehicle_runtime import runtime_capability
        self.plan()
        self.ready()
        self.assertFalse(service.stream_catalogue(self.base))
        with patch.object(player, "STREAM_CATALOGUE", True), patch.object(
                runtime_capability, "exported_function", side_effect=lambda image, name:
                name in ("VehicleForgeSession2", "VehicleForgeStreamCatalogue1")):
            self.assertTrue(service.stream_catalogue(self.base))
            self.assertTrue(service.current(self.base))
            self.assertFalse(list(self.mods.rglob("vehicle_metadata.*")))
            with patch.object(mod_target, "approved", return_value=False), self.assertRaises(ValueError):
                service.stream_catalogue(self.base)
            file = self.base / "multi-host.json"
            service.save(file, dict(load(file), mods=str(self.mods.parent)))
            with self.assertRaisesRegex(ValueError, "changed"):
                service.stream_catalogue(self.base)

    def test_catalogue_update_uses_only_exact_pending_pair(self):
        from vehicle_runtime import runtime_capability
        self.plan()
        self.ready()
        pending = self.mods / (".vf-install-" + "0"*32) / "next"
        scratch = pending / ".compiled"
        scratch.mkdir(parents=True)
        runtime = pending / "VehicleForge/runtime"
        runtime.mkdir(parents=True)
        (pending / player.MOD_ENTRY).write_bytes(self.entry.read_bytes())
        self.entry.write_bytes(b"old adapter")
        with patch.object(player, "STREAM_CATALOGUE", True), patch.object(
                runtime_capability, "exported_function", side_effect=lambda image, name:
                name in ("VehicleForgeSession2", "VehicleForgeStreamCatalogue1")):
            with runtime_capability.assembling(self.base, self.pair, runtime):
                self.assertTrue(service.stream_catalogue(self.base, scratch))
                with self.assertRaises(ValueError):
                    service.stream_catalogue(self.base, self.root / ".compiled")
            self.assertFalse(service.stream_catalogue(self.base, scratch))
            with runtime_capability.assembling(self.base, dict(self.pair, runner="other"), runtime):
                self.assertFalse(service.stream_catalogue(self.base, scratch))
            with self.assertRaises(ValueError):
                service.stream_catalogue(self.base)

    def test_stream_mode_does_not_reuse_an_old_archive_or_leftover_after_removal(self):
        from vehicle_runtime import catalogue
        self.plan()
        self.ready()
        original = service._installed(self.pair, full=False)
        with patch.object(player, "STREAM_CATALOGUE", True):
            self.assertTrue(service._matches(self.base, original, [], None))
            for filename in (catalogue.NAME, catalogue.STREAM_NAME):
                extra = dict(original["files"])
                extra["VehicleForge/runtime/mods/" + filename] = "b" * 64
                self.assertFalse(service._matches(self.base, dict(original, files=extra), [], None))

    def test_direct_capacity_and_transaction_share_the_uncompressed_catalogue(self):
        import struct
        from vehicle_runtime import catalogue, runtime_capability, startup, stock_vfs
        self.plan()
        self.enterContext(patch.object(player, "STREAM_CATALOGUE", True))
        self.enterContext(patch.object(runtime_capability, "exported_function", side_effect=lambda image, name:
            name in ("VehicleForgeSession2", "VehicleForgeStreamCatalogue1")))
        self.ready()
        model = "example"
        source = library.installation_folder(self.base) / model
        source.mkdir(parents=True)
        payload = b"synthetic vehicle catalogue"
        key = catalogue._sha(payload)
        resources = stock_vfs.stream_keys([model], [])
        row = dict(modelId=model, modelHash=startup.model_hash(model), build="1.0.2.1", version=1,
                   donor="phoenix", componentCatalog=dict(binding="startup", profile="phoenix", variants=1),
                   infoKey=resources[model+"_vehicleinfostr.zmt"], startupBody=key, files={},
                   identity=dict(manufacturer="", name="Example", version="1"))
        for name in resources:
            section = bytearray(512)
            stem = Path(name).stem.encode()
            for field, offset in ((16, 48), (24, 96), (168, 320), (72, 320), (264, 384)):
                struct.pack_into("<Q", section, field, 0x50000000 + offset)
            section[320:320+len(stem)] = stem
            section[384:388+len(stem)] = stem + b".#ft"
            version = 98 if name.endswith(".zft") else 3
            data = struct.pack("<4sIII", b"RSC8", version, len(section), 0) + section
            (source/name).write_bytes(data)
            row["files"][name] = catalogue._sha(data)
        rows = [row]
        self.enterContext(patch.object(service, "_rows", return_value=rows))
        self.enterContext(patch.object(startup, "discover", return_value=rows))
        self.enterContext(patch.object(startup, "environment", return_value=dict(
            archive=str(self.archive), catalog=str(self.archive))))
        self.enterContext(patch.object(startup, "original", return_value=(b"stock", b"original block")))
        self.enterContext(patch.object(startup, "stock_ids", return_value=[str(i) for i in range(327)]))
        self.enterContext(patch.object(startup, "link_donor_info", return_value=b"linked"))
        self.enterContext(patch.object(startup, "extend", return_value=payload))
        self.enterContext(patch("component_catalog.donor_catalog", return_value={}))
        self.enterContext(patch("handling_info.validate_binding"))
        preflight = self.enterContext(patch("native_preflight.check_package"))
        self.enterContext(patch.multiple(catalogue, START=0, SIZE=self.archive.stat().st_size,
                                        ORIGINAL=player.digest(self.archive), PLAIN=len(payload)))
        with patch.object(service, "_stream_ready", return_value=False), patch.object(
                startup, "_fit_catalogue", return_value=(payload, key, b"fixed")) as fixed:
            estimate = startup.check_capacity(self.base, [], source, row)
            fixed.assert_called_once()
            self.assertEqual(estimate["verifiedBlockBytes"], 5)
            self.assertNotIn("verifiedStreamBytes", estimate)
        with patch.object(startup, "_fit_catalogue", side_effect=AssertionError):
            estimate = startup.check_capacity(self.base, [], source, row)
            self.assertEqual(estimate["verifiedStreamBytes"], len(payload)+16)
            self.assertNotIn("verifiedBlockBytes", estimate)
            service.stage(self.base)
        preflight.assert_called_once_with(source, model)
        target = self.mods / "VehicleForge/runtime/mods" / catalogue.STREAM_NAME
        self.assertEqual(target.read_bytes()[16:], payload)
        self.assertTrue(service.current(self.base))
        self.assertFalse(list(self.mods.rglob("startup.deflate")))
        self.assertFalse(list(self.mods.rglob(catalogue.NAME)))
        original = player.digest(target)
        row["identity"]["name"] = "New label"
        preflight.side_effect = ValueError("broken fragment")
        with self.assertRaisesRegex(ValueError, "broken fragment"):
            service.stage(self.base)
        self.assertEqual(player.digest(target), original)
        rows.clear()
        service.stage(self.base)
        self.assertTrue(service.current(self.base))
        self.assertFalse(target.exists())

    def test_receipt_v1_for_earlier_pinned_component(self):
        self.plan()
        self.ready()
        folder = self.mods / "VehicleForge"
        receipt = (folder / "session/ready.txt").read_bytes()
        self.assertEqual(receipt, ("VFSESSION1\n" + self.original_sha + "\n"
                           + player.digest(folder / "session/resources.tsv") + "\n-\n-\n").encode("ascii"))

    def test_session_receipt_binds_actual_menu_and_both_resource_names(self):
        from vehicle_runtime import runtime_capability
        self.plan()
        def supports_entry(data, name):
            return name == "VehicleForgeSession2" and helpers.sha256(data).hexdigest() == player.MOD_PIN
        self.enterContext(patch.object(runtime_capability, "exported_function", side_effect=supports_entry))
        self.ready()
        base = self.mods / "VehicleForge"
        receipt = base / "session/ready.txt"
        def check_files():
            lines = receipt.read_text("ascii").splitlines()
            self.assertEqual(lines[0], "VFSESSION2")
            self.assertEqual(len(lines), 6)
            self.assertEqual(lines[1:3], [self.original_sha, player.digest(base / "session/resources.tsv")])
            names = ["addons.tsv"] + [p.relative_to(base).as_posix()
                                     for p in (base / "runtime/mods").rglob("*") if p.is_file()]
            canonical = "".join(name + "\t" + player.digest(base / name) + "\n" for name in sorted(names))
            self.assertEqual(lines[5], helpers.sha256(canonical.encode("ascii")).hexdigest())
            return lines[5]
        empty = check_files()
        rows, _ = self.nonempty()
        service.stage(self.base)
        first = check_files()
        from vehicle_runtime import catalogue
        self.assertTrue((base/"session"/catalogue.NAME).is_file())
        self.assertFalse((base/"runtime/mods"/catalogue.NAME).exists())
        self.assertNotEqual(first, empty)
        rows[0]["identity"]["name"] = "New label"
        service.stage(self.base)
        self.assertNotEqual(check_files(), first)
        rows.clear()
        service.stage(self.base)
        self.assertEqual(check_files(), empty)
        self.network.assert_not_called()

    def test_catalogue_in_authorized_mount_and_covered_by_both_digests(self):
        from vehicle_runtime import catalogue, mod_bundle, runtime_capability
        self.plan()
        def supports_entry(data, name):
            return name in ("VehicleForgeSession2","VehicleForgeMountedCatalogue1") and (
                helpers.sha256(data).hexdigest() == player.MOD_PIN)
        self.enterContext(patch.object(runtime_capability,"exported_function",side_effect=supports_entry))
        self.ready()
        self.nonempty()
        service.stage(self.base)
        root = self.mods / mod_bundle.OWNER
        catalog = root / "runtime/mods" / catalogue.NAME
        self.assertTrue(catalog.is_file())
        self.assertFalse((root / "session" / catalogue.NAME).exists())
        self.assertEqual(catalog.stat().st_nlink,1)
        receipt = (root / "session/ready.txt").read_text("ascii").splitlines()
        manifest,missing,damaged = mod_transaction.assess(self.mods)
        self.assertFalse(missing or damaged)
        self.assertEqual(receipt[4],player.digest(catalog))
        self.assertEqual(receipt[5],mod_bundle._session_fingerprint(manifest["files"]))
        after = dict(manifest["files"])
        del after[catalog.relative_to(self.mods).as_posix()]
        self.assertNotEqual(receipt[5],mod_bundle._session_fingerprint(after))
        catalog.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Repair the native mod.*vehicle_metadata"):
            service.current(self.base)

    def test_session_digest_rejects_missing_menu_and_tracks_only_static_inputs(self):
        from vehicle_runtime import mod_bundle
        digest = helpers.sha256(b"test").hexdigest()
        prefix = "VehicleForge/runtime/mods/"
        files = {prefix + sub + "/a.zft": digest for sub in ("stream/addon", "common/sdk_addons")}
        with self.assertRaises(ValueError):
            mod_bundle._session_fingerprint(files)
        files["VehicleForge/addons.tsv"] = digest
        calculate = mod_bundle._session_fingerprint
        before = calculate(files)
        for key in ("VehicleForge/runtime/vise.log", prefix + ".vise_cache/generated.meta",
                    "VehicleForge/session/resources.tsv", "VehicleForge/LICENSE"):
            self.assertEqual(calculate({**files, key: digest}), before)
        for key in files:
            if key.startswith(prefix):
                self.assertNotEqual(calculate({k: v for k, v in files.items() if k != key}), before)
            self.assertNotEqual(calculate({**files, key: helpers.sha256(b"swap").hexdigest()}), before)
        for key in ("patches/example.json", "audio/config/stock.rel", "common/sdk_addons/vehiclehandling"):
            self.assertNotEqual(calculate({**files, prefix + key: digest}), before)

    def test_nonempty_transaction_updates_and_reuses_without_compiler_leftovers(self):
        self.plan()
        self.ready()
        rows, compiler = self.nonempty()
        for version in ("1", "2"):
            rows[0]["identity"]["version"] = version
            result = service.stage(self.base)
            self.assertEqual(result["revisions"], service._revisions(rows))
            self.assertFalse(any(self.mods.glob(".vf-*")))
            self.assertTrue(service.current(self.base))
            self.assertEqual(result, service.stage(self.base))
            self.assertEqual(compiler.call_count, int(version))
            for folder in ("common/sdk_addons", "stream/addon"):
                resource = self.mods / "VehicleForge/runtime/mods" / folder / "example.zft"
                self.assertEqual(resource.read_bytes(), b"example.zft")
            self.assertFalse(mod_transaction._paths(self.mods)[1].exists())
        rows.clear()
        service.stage(self.base)
        self.assertTrue(service.current(self.base))
        self.assertEqual(compiler.call_count, 2)
        self.assertFalse(any(self.mods.glob(".vf-*")))
        self.network.assert_not_called()

    def test_live_mod_path_budget_does_not_depend_on_journal_name(self):
        from vehicle_runtime import stock_vfs
        self.plan()
        self.ready()
        self.nonempty()
        maximum = len(str(self.mods).encode("utf-8")) + 92
        with patch.object(stock_vfs, "_MAX_PATH_BYTES", maximum):
            service.stage(self.base)
            self.assertTrue(service.current(self.base))
            moved = self.root / ("ä" * 61)
            self.move_host(moved)
            with self.assertRaisesRegex(ValueError, "shorter runner"):
                mod_transaction.relocated_manifest(load(self.mods / mod_transaction.MARK)["pairing"],
                                                   self.pair, full=False)
        self.assertTrue(self.entry.is_file())

    def test_select_lmb_root_bin_and_file_without_toml_and_bind_once(self):
        self.plan()
        for path in (self.host.parent.parent, self.host.parent, self.host):
            self.assertEqual(runners.add(path), self.key)
        offer = runners.inspect(self.key, display=True)
        self.assertEqual(offer.get("native_offer"), self.pair, offer)
        with self.assertRaises(PermissionError):
            service.setup(self.key, self.host, self.family, reviewed=None, **self.args)
        self.assertFalse(self.mods.exists())
        self.ready()
        self.assertFalse((self.host.parent / "mods").exists())
        row = runners.inspect(self.key, display=True)
        self.assertTrue(row["native_mod"], row)
        self.assertFalse(row["error"], row)
        self.assertEqual(runners.require(self.key), self.base)
        mtime = self.entry.stat().st_mtime_ns
        with patch.object(player, "fetch", side_effect=AssertionError):
            self.ready()
            service.stage(self.base)
        self.assertEqual(self.entry.stat().st_mtime_ns, mtime)

    def test_graphics_rechecked_on_folder_setup_binding_staging_and_play(self):
        from vehicle_runtime import graphics_runtime as dx
        self.plan(VODKA)
        pending = dx.Repair(self.host.parent/"D3D12", 620, "Missing runtime.")
        with patch.object(dx, "inspect", return_value=pending), patch.object(dx, "cache_ready", return_value=False), \
                patch.object(dx, "prepare") as prep:
            row = runners.inspect(self.key, display=True)
            self.assertTrue(row["graphics_download"])
            self.assertEqual(row["graphics_version"], 620)
            prep.assert_not_called()
            self.apply()
            self.assertTrue(prep.call_args.kwargs["allow_download"])
            self.assertEqual(prep.call_args.args[:2], (self.host, self.original_sha))
            service.bind(self.key, lambda msg: None)
            self.assertFalse(prep.call_args.kwargs["allow_download"])
            service.stage(self.base)
            self.assertEqual(prep.call_count, 3)
            prep.side_effect = ValueError("Direct3D preflight")
            with patch.object(service.subprocess, "Popen", side_effect=AssertionError("unexpected process")):
                with self.assertRaisesRegex(ValueError, "Direct3D preflight"):
                    service.launch(self.base)
            self.assertEqual(prep.call_count, 4)
            self.assertFalse(prep.call_args.kwargs["allow_download"])

    def test_vodka_existing_mod_is_preserved_including_removal_and_reinstall(self):
        self.plan(VODKA)
        self.mods.mkdir()
        other = self.mods / "existing.dll"
        other.write_bytes(b"other")
        self.ready()
        service.remove(self.key)
        self.assertFalse(self.entry.exists())
        self.assertEqual(list(self.mods.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b"other")
        self.ready()

    def test_cancellation_restores_fresh_binding(self):
        self.plan()
        record = load(self.base / "runner.json")
        with self.assertRaises(InterruptedError):
            service.setup(self.key, self.host, self.family, reviewed=self.pair,
                          **{**self.args, "cancelled": lambda: True})
        self.assertEqual(record, load(self.base / "runner.json"))
        self.assertFalse(self.entry.exists())

    def test_failed_activation_restores_profile_and_configuration(self):
        self.plan()
        self.nonempty()
        before = load(self.base / "runner.json")
        current, _ = mod_transaction._paths(self.mods)
        save = mod_transaction.save

        def fail_activation(path, data):
            if path == current:
                raise OSError("activation failed")
            save(path, data)

        with patch.object(mod_transaction, "save", fail_activation):
            with self.assertRaisesRegex(OSError, "activation failed"):
                self.apply()
        self.assertEqual(load(self.base / "runner.json"), before)
        self.assertFalse((self.base / "multi-host.json").exists())
        self.assertFalse(self.entry.exists())

    def test_postcommit_failure_preserves_profile_and_configuration(self):
        self.plan()
        _, compiler = self.nonempty()
        save = mod_transaction.save

        def fail_cleanup(path, data):
            if path.suffix == ".pending" and data["phase"] == "done":
                raise OSError("journal unavailable")
            save(path, data)

        with patch.object(mod_transaction, "save", fail_cleanup):
            with self.assertRaisesRegex(OSError, "journal unavailable"):
                self.apply()
        self.assertEqual(service.target(self.base), self.pair)
        self.assertTrue(service.current(self.base))
        self.apply()
        compiler.assert_called_once()
        self.network.assert_not_called()

    def test_content_changes_require_review_but_missing_file_is_repaired_offline(self):
        self.plan()
        self.ready()
        original = self.vfs.read_bytes()
        self.vfs.unlink()
        self.assertTrue(runners.inspect(self.key, display=True)["native_repair"])
        self.ready()
        self.assertEqual(self.vfs.read_bytes(), original)
        self.vfs.write_bytes(original[::-1])
        self.assertTrue(runners.inspect(self.key, display=True)["native_repair"])
        with self.assertRaisesRegex(ValueError, "Changed native mod"):
            self.apply()
        self.assertEqual(self.vfs.read_bytes(), original[::-1])
        self.apply(repair=True)
        self.assertEqual(self.vfs.read_bytes(), original)
        self.network.assert_not_called()

    def test_unrelated_foreign_entry_does_not_get_overwritten(self):
        self.plan()
        self.mods.mkdir()
        self.entry.write_bytes(b"unowned")
        with self.assertRaisesRegex(ValueError, "Unknown Vehicle Forge"):
            self.apply(repair=True)
        self.assertEqual(self.entry.read_bytes(), b"unowned")

    def test_external_mod_search_root_is_checked_and_never_chosen_for_installation(self):
        self.plan(VODKA)
        other = self.root / "Existing Mods"
        other.mkdir()
        foreign = other / "unrelated.dll"
        foreign.write_bytes(b"untouched")
        with patch.dict(mod_target.os.environ, {"LARP_MODS_DIR": str(other)}):
            self.assertEqual(self.pair, mod_target.pairing(self.host, self.family))
            self.ready()
            self.assertEqual(list(other.iterdir()), [foreign])
            conflict = other / "vise_core.dll"
            conflict.write_bytes(b"foreign")
            with self.assertRaisesRegex(ValueError, "Another Vehicle Forge"):
                service.current(self.base)
            self.assertEqual(conflict.read_bytes(), b"foreign")
            self.assertEqual(foreign.read_bytes(), b"untouched")
        with patch.dict(mod_target.os.environ, {"LARP_MODS_DIR": str(self.mods)}):
            self.assertTrue(service.current(self.base))

    def test_mod_search_does_not_visit_ambiguous_or_remote_locations(self):
        self.plan(VODKA)
        for value in ("relative", "//server/share/remote", str(self.root / ".." / "outside")):
            with self.subTest(path=value), patch.dict(mod_target.os.environ, {"LARP_MODS_DIR": value}):
                with self.assertRaisesRegex(ValueError, "LARP_MODS_DIR"):
                    mod_target.locations(self.host, self.family)
        self.assertFalse(self.mods.exists())

    def test_over_budget_rejected_before_producing_any_large_resources(self):
        from vehicle_runtime import stock_vfs
        self.plan()
        self.ready()
        rows, compiler = self.nonempty()
        with patch.object(stock_vfs, "_MAX_PATH_BYTES", len(str(self.mods).encode("utf-8")) + 20):
            with self.assertRaisesRegex(ValueError, "shorter runner"):
                service.stage(self.base)
        compiler.assert_not_called()
        self.assertFalse(any(self.mods.glob(".vf-*")))
        self.assertTrue(self.entry.is_file())

    def test_cancellation_after_compilation_leaves_no_large_staging_tree(self):
        self.plan()
        self.ready()
        rows, compiler = self.nonempty()
        saved = (self.mods / mod_transaction.MARK).read_bytes()
        with self.assertRaises(InterruptedError):
            service._update(self.base, self.pair, service.configured(self.base,self.pair),
                            self.args["progress"], lambda: compiler.called)
        self.assertFalse(any(self.mods.glob(".vf-*")))
        self.assertEqual(saved, (self.mods / mod_transaction.MARK).read_bytes())
        self.assertEqual(service.staged(self.base), {})

    def test_second_loader_root_or_new_host_must_be_rechecked(self):
        self.plan()
        self.ready()
        alternate = self.host.parent / "mods"
        alternate.mkdir()
        other = alternate / player.MOD_ENTRY
        other.write_bytes(b"conflict")
        with self.assertRaisesRegex(ValueError, "Another Vehicle Forge"):
            service.stage(self.base)
        other.unlink()
        self.host.write_bytes(helpers.payload("unknown update"))
        with self.assertRaises((ValueError, PermissionError)):
            service.stage(self.base)
        self.assertEqual(player.digest(self.entry), player.MOD_PIN)

    def test_unvalidated_distribution_cannot_request_native_setup(self):
        self.plan()
        with patch.object(service, "_stream_ready", return_value=False):
            self.assertNotIn("native_offer", runners.inspect(self.key, display=True))
            with self.assertRaisesRegex(ValueError, "native play"):
                self.apply()
        self.assertFalse(self.entry.exists())
        self.assertFalse(mod_target.approved(self.pair))

    def test_separate_managed_profile_can_switch_back(self):
        from vehicle_runtime import managed_player
        self.plan()
        self.ready()
        original = self.entry.read_bytes()
        with self.assertRaisesRegex(ValueError, "separate managed"):
            managed_player.prepare(self.key, self.host, self.original_sha, **self.options, layered=True)
        other = runners.add_alternate(self.key)
        self.assertNotEqual(other, self.key)
        self.assertTrue(runners.inspect(other)["required_layered"])
        managed_player.prepare(other, self.host, self.original_sha, **self.options, layered=True)
        self.assertTrue(runners.inspect(other)["native_primary"])
        self.assertEqual(self.key, runners.add_alternate(other))
        self.assertEqual(self.entry.read_bytes(), original)
        self.assertTrue(service.current(self.base))

    def test_separate_workspace_does_not_need_preexisting_session(self):
        self.plan()
        folder = self.root / "External"
        folder.mkdir()
        with patch("workspace_paths.root", return_value=folder):
            self.ready()
            path = folder / "RunnerSessions" / self.key
            self.assertTrue((path / "VehicleForge").is_dir())
            self.assertTrue((path / "session/data").is_dir())

    def move_host(self, destination=None):
        old = self.host
        folder = self.mods.parent
        target = destination or self.root / "Verschoben mit Leerzeichen ä"
        folder.rename(target)
        self.host = target / old.relative_to(folder)
        self.mods = target / "mods"
        self.entry = self.mods / player.MOD_ENTRY
        self.vfs = self.mods / "VehicleForge/runtime/plugins/vise-vfs.asi"
        self.pair = mod_target.pairing(self.host, self.family)
        return old

    def test_return_to_original_location_retires_only_old_receipt(self):
        self.plan()
        self.ready()
        original=self.mods.parent
        number=self.entry.stat().st_ino
        for location in (None,original):
            previous=self.mods
            self.move_host(location)
            self.assertEqual(runners.add(self.host),self.key)
            with patch.object(service.mod_bundle,"prepare",side_effect=AssertionError):
                self.apply()
            self.assertTrue(service.current(self.base))
            self.assertFalse(mod_transaction._paths(previous)[0].exists())
            self.assertEqual(self.entry.stat().st_ino,number)
            self.assertEqual(mod_transaction.assess(self.mods)[0]["pairing"],self.pair)
        self.network.assert_not_called()

    def test_move_recovers_same_library_without_transfer_or_download(self):
        self.plan()
        self.ready()
        entry_id = self.entry.stat().st_ino
        old = self.move_host()
        previous = load(self.base / "runner.json")
        self.assertEqual(runners.add(self.host.parent.parent), self.key)
        self.assertEqual(runners.add(self.host.parent), self.key)
        self.assertEqual(runners.add(self.host), self.key)
        status = runners.inspect(self.key, display=True)
        self.assertEqual(status["native_offer"], self.pair)
        self.assertTrue(status["native_repair"])
        self.assertFalse(status["native_approved"])
        self.assertEqual(previous, load(self.base / "runner.json"))
        with self.assertRaises((ValueError, OSError)):
            runners.require(self.key)
        with self.assertRaises(PermissionError):
            self.apply(reviewed=None)
        self.assertFalse(mod_target.approved(self.pair))
        with patch.object(service.mod_bundle, "prepare", side_effect=AssertionError):
            self.apply()
        self.assertEqual(load(self.base / "runner.json")["executable"], str(self.host))
        self.assertEqual(service.target(self.base), self.pair)
        self.assertTrue(service.current(self.base))
        self.assertEqual(mod_transaction.assess(self.mods)[0]["pairing"], self.pair)
        self.assertEqual(self.entry.stat().st_ino, entry_id)
        self.assertFalse(old.exists())
        self.network.assert_not_called()

    def test_move_hint_cleanup_failure_keeps_new_binding(self):
        self.plan()
        self.ready()
        self.move_host()
        self.assertEqual(runners.add(self.host), self.key)
        hint = self.base / service._REDIRECT
        unlink = Path.unlink

        def fail_cleanup(path, *args, **kwargs):
            if path == hint:
                raise PermissionError("locked hint")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_cleanup):
            with self.assertRaisesRegex(PermissionError, "locked hint"):
                self.apply()
        self.assertEqual(service.target(self.base), self.pair)
        self.assertTrue(service.current(self.base))
        self.network.assert_not_called()

    def test_interrupted_move_restores_receipt_and_resumes_without_copying(self):
        self.plan(VODKA)
        self.ready()
        self.move_host()
        self.assertEqual(runners.add(self.host), self.key)
        save = mod_transaction.save
        def fail_receipt(path, data):
            if path.parent.name == "RunnerModBindings" and path.suffix == ".json":
                raise OSError("interrupted receipt")
            save(path, data)
        with patch.object(mod_transaction, "save", side_effect=fail_receipt):
            with self.assertRaisesRegex(OSError, "interrupted receipt"):
                self.apply()
        self.assertEqual(runners.add(self.host.parent), self.key)
        with patch.object(service.mod_bundle, "prepare", side_effect=AssertionError):
            self.apply(reviewed=None)
        self.assertTrue(service.current(self.base))
        self.assertFalse((self.base / service._REDIRECT).exists())

    def test_damaged_move_cannot_take_ownership(self):
        self.plan()
        self.ready()
        self.move_host()
        self.assertEqual(runners.add(self.host), self.key)
        previous = load(self.base / "runner.json")
        self.vfs.write_bytes(b"foreign")
        with self.assertRaisesRegex(ValueError, "moved mod"):
            self.apply(repair=True)
        self.assertEqual(load(self.base / "runner.json"), previous)
        self.assertEqual(self.vfs.read_bytes(), b"foreign")

    def test_cancel_move_does_not_change_the_manifest(self):
        self.plan()
        self.ready()
        self.move_host()
        self.assertEqual(runners.add(self.host), self.key)
        marker = self.mods / mod_transaction.MARK
        before = marker.read_bytes()
        with self.assertRaises(InterruptedError):
            self.apply(cancelled=lambda: True)
        self.assertEqual(before, marker.read_bytes())

    def test_live_original_cannot_be_taken_over_by_a_duplicate(self):
        import shutil
        self.plan()
        self.ready()
        copied = self.root / "independent"
        shutil.copytree(self.mods.parent, copied)
        other = runners.add(copied)
        self.assertNotEqual(other, self.key)
        self.assertFalse((runners.directory(self.key) / service._REDIRECT).exists())
        self.assertTrue(service.current(self.base))

    def test_managed_profile_never_changes_mode(self):
        self.plan()
        file = self.base / "multi-host.json"
        file.write_text('{"managed":true}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "managed"):
            self.apply()
        self.assertEqual(load(file), {"managed": True})
        self.assertFalse(self.mods.exists())
