"""Consent, selection and game-data gates for the two original-runner modes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

import main  # Configure the same imports as Studio.
import runner_setup as setup
from project import load, save
from vehicle_runtime import managed_player, player, runners, stock_player


class LayeredSetupTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.host = QWidget()
        self.host.runner_key = runners.REFERENCE
        self.addCleanup(self.host.deleteLater)
        self.rows = {}
        self.inspect = runners.inspect
        for context in (
            patch("vehicle_runtime.platform_support.IS_WINDOWS", True),
            patch.object(runners, "HOME", self.root),
            patch.object(runners, "inspect", side_effect=lambda key, **kw: self.rows[key]),
            patch.object(setup.Work, "start"),
        ):
            context.start()
            self.addCleanup(context.stop)

    def install(self, target, *, private=False, layered=False):
        family, version = target.split("-")
        exe = self.root / target / ("larp.exe" if family == "lmb" else "vodka.exe")
        exe.parent.mkdir()
        exe.write_bytes(b"fixture")
        key = runners.add(exe)
        self.rows[key] = dict(self.inspect(key, display=True),
            name=family, version=version, profile_id=target, sha256=stock_player.PINS[target][0],
            stock_target=None if private else target, abi=0, game="1.0.2.1",
            support_available=True, prepare_original=not private, recognized=private,
            original_vfs=private, layered_vfs=layered, error="",
            provider=stock_player.FORGE_NAME if layered else "Original VISE 0.9.7",
            pairing_status="verified" if private else "not-authorized", dependency_status="available")
        return key

    def dialog(self, key):
        self.host.runner_key = key
        dialog = setup.RunnerSetup(self.host, self.root, automatic=True)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_native_install_offers_exact_scope_without_an_adapter_prompt(self):
        from vehicle_runtime import mod_service
        target = "lmb-0.8.1"
        key = self.install(target)
        row = self.rows[key]
        pair = dict(path=row["path"], mods=str(self.root / "mods"), runner=target,
                    runtime="inventory", hostSha256=row["sha256"],
                    components={"VehicleForge.dll": "a" * 64}, archiveSha256="b" * 64)
        row.update(native_offer=pair, native_mod=False, native_approved=False)
        with patch.object(setup, "resources", return_value=("Game", "")):
            dialog = self.dialog(key)
            self.assertIn("mods", dialog.hint.text())

            def review(box):
                self.assertTrue(box.mod)
                self.assertTrue(box.choice.isHidden())
                self.assertTrue(box.extra.isHidden())
                self.assertTrue(box.warning.isHidden())
                self.assertTrue(box.details.isHidden())
                box.more.click()
                box.show_details.click()
                self.assertEqual(box.cancel.isDefault(), True)
                self.assertIn(pair["mods"], box.details.toPlainText())
                for value in (pair["hostSha256"], pair["archiveSha256"], pair["components"]["VehicleForge.dll"]):
                    self.assertIn(value, box.details.toPlainText())
                return setup.QDialog.Accepted

            with (patch.object(setup.RunnerInstall, "exec", review),
                  patch.object(mod_service, "setup") as install,
                  patch.object(managed_player, "prepare", side_effect=AssertionError)):
                dialog.begin_setup()
                dialog.worker.task()
                self.assertEqual(install.call_args.args, (key, Path(pair["path"]), target))
                self.assertEqual(install.call_args.kwargs["reviewed"], pair)
                self.assertFalse(install.call_args.kwargs["repair"])

    def test_selecting_the_alternative_changes_the_budget_and_never_asks_twice(self):
        from runner_space import compact
        from vehicle_runtime import mod_service, mod_bundle
        key = self.install("lmb-0.8.1")
        row = self.rows[key]
        row.update(origin_unverified=True, runner_payload=1048576, runner_space=129*1048576,
                   native_offer=dict(path=row["path"], mods=str(self.root/"mods"), runner=row["profile_id"],
                   runtime="runtime", hostSha256=row["sha256"], archiveSha256="b"*64, components={}))
        game = self.root / "Game"
        game.mkdir()
        (game/"packs.rpf").write_bytes(b"a"*4096)
        decisions = []
        def consent(box):
            decisions.append(box)
            self.assertTrue(box.mod)
            self.assertFalse(box.warning.isHidden())
            self.assertEqual(box.folder.toolTip(), str(Path(row["path"]).parent))
            self.assertTrue(box.cancel.isDefault())
            self.assertFalse(box.install.autoDefault())
            self.assertIn("Trust", box.install.text())
            floor = mod_bundle.space_budget([], None, links=False)["required"]
            self.assertEqual(box.amounts[0][1].text(), compact(floor))
            self.assertTrue(box.amounts[1][1].isHidden())
            self.assertFalse(box.details.toPlainText())
            box.more.click()
            box.method.setCurrentIndex(box.method.findData(False))
            self.assertFalse(box.mod)
            self.assertEqual(box.amounts[0][1].text(), compact(row["runner_space"]))
            self.assertEqual(box.amounts[1][1].text(), compact(4096))
            box.show_details.click()
            self.assertIn(player.LAYERED_PIN, box.details.toPlainText())
            self.assertNotIn("b"*64, box.details.toPlainText())
            box.method.setCurrentIndex(box.method.findData(True))
            self.assertIn("b"*64, box.details.toPlainText())
            box.method.setCurrentIndex(box.method.findData(False))
            return setup.QDialog.Accepted
        with (patch.object(setup, "resources", return_value=(str(game), "")),
              patch.object(setup.runner_space.game_environment,"destination_for",return_value=self.root/"private"),
              patch.object(setup.RunnerInstall,"exec",consent),
              patch.object(QMessageBox,"exec",side_effect=AssertionError),
              patch.object(mod_service,"setup",side_effect=AssertionError),
              patch.object(managed_player,"prepare") as prepare):
            dialog = self.dialog(key)
            dialog.begin_setup()
            dialog.worker.task()
            self.assertEqual(len(decisions), 1)
            prepare.assert_called_once()
            self.assertTrue(prepare.call_args.kwargs["layered"])

    def test_low_space_is_visible_only_on_the_affected_method(self):
        key = self.install("lmb-0.8.1")
        row = self.rows[key]
        row.update(runner_payload=4096, runner_space=129*1048576,
                   native_offer=dict(path=row["path"], mods=str(self.root/"mods")))
        with (patch.object(setup, "resources", return_value=("", "")),
              patch.object(setup.runner_space,"available",return_value=65536)):
            box = setup.RunnerInstall(self.dialog(key),row,mod=True)
            self.assertFalse(box.install.isEnabled())
            self.assertFalse(box.low.isHidden())
            self.assertTrue(box.warning.isHidden())
            with patch.object(setup.runner_space, "available", return_value=1<<40):
                box.refresh()
            self.assertTrue(box.install.isEnabled())
            self.assertTrue(box.low.isHidden())

    def test_mod_bind_on_game_volume_without_hardlinks_preserves_ready_ui(self):
        from vehicle_runtime import mod_service
        key = self.install("lmb-0.8.1", private=True, layered=True)
        row = self.rows[key]
        row.update(native_mod=True, native_bound=True, native_offer=dict(mods=str(self.root / "mods")),
                   game="unconfigured", error="No modded game environment configured")
        with (patch.object(setup, "resources", return_value=("Game", "")),
              patch.object(setup, "deployment_error", side_effect=AssertionError),
              patch.object(mod_service, "bind") as bind,
              patch.object(setup.RunnerInstall, "exec", side_effect=AssertionError)):
            dialog = self.dialog(key)
            self.assertEqual(dialog.task, "bind")
            self.assertTrue(dialog.manual_binding.isHidden())
            self.assertTrue(dialog.shortcut.isHidden())
            self.assertIn("managed", dialog.alternate.text())
            self.assertFalse(dialog.remove_integration.isHidden())
            dialog.begin_setup()
            dialog.worker.task()
            self.assertEqual(bind.call_args.args[0], key)

    def test_mod_repair_declined_must_not_fall_through_to_managed_install(self):
        key = self.install("vodka-0.9.0")
        row = self.rows[key]
        row.update(native_mod=False, native_repair=True, native_bound=True, native_approved=True,
                   error="Missing entry point", native_offer=dict(path=row["path"], mods="mods",
                   runner=row["profile_id"], runtime="runtime", hostSha256=row["sha256"],
                   archiveSha256="b" * 64, components={}))
        with (patch.object(setup, "resources", return_value=("Game", "")),
              patch.object(setup.RunnerInstall, "exec", return_value=setup.QDialog.Rejected),
              patch.object(managed_player, "prepare", side_effect=AssertionError)):
            dialog = self.dialog(key)
            self.assertIn("repair", dialog.next.text())
            dialog.begin_setup()
            self.assertIsNone(dialog.worker)
            self.assertFalse(dialog.maintenance["remove"].isEnabled())

    def test_new_original_defaults_to_forge_and_review_follows_selection(self):
        for target, opt_in in (("vodka-0.9.0", True), ("lmb-0.8.1", False)):
            with self.subTest(target=target), patch.object(setup, "resources", return_value=("GameData", "")):
                key = self.install(target)
                dialog = self.dialog(key)
                def review(box):
                    box.more.click()
                    box.show_details.click()
                    choice = box.choice
                    self.assertTrue(choice.isChecked())
                    self.assertIn("recommended", choice.text())
                    self.assertEqual(box.cancel.isDefault(), True)
                    for enabled in (False, True, opt_in):
                        choice.setChecked(enabled)
                        self.assertIn("0.9.10" if enabled else "0.9.7", box.runtime.text())
                        self.assertIn("No separate META/XML" if enabled else "readable startup",
                                      box.details.toPlainText())
                        self.assertIn(player.LAYERED_URL if enabled else player.URL, box.details.toPlainText())
                        self.assertIn(player.LAYERED_PIN if enabled else player.PIN, box.details.toPlainText())
                        self.assertNotIn(player.PIN if enabled else player.LAYERED_PIN, box.details.toPlainText())
                        components = stock_player.FORGE_0910 if enabled else player.UPSTREAM_097
                        self.assertEqual(len(components), 6)
                        for name, digest in components.items():
                            self.assertIn(f"{name}  {digest}", box.details.toPlainText())
                    return setup.QDialog.Accepted
                with (patch.object(setup.RunnerInstall, "exec", review),
                      patch.object(managed_player, "prepare") as prepare):
                    dialog.begin_setup()
                    dialog.worker.task()
                    prepare.assert_called_once()
                    options = prepare.call_args.kwargs
                    self.assertIs(options["consent"], True)
                    self.assertIs(options["original_vfs"], True)
                    if opt_in:
                        self.assertIs(options["layered"], True)
                    else:
                        self.assertNotIn("layered", options)

    def test_cancellation_and_recovery_do_not_change_pairing(self):
        key = self.install("vodka-0.9.0")
        with patch.object(setup, "resources", return_value=("", "Select files")):
            dialog = self.dialog(key)
            def cancel(box):
                box.choice.setChecked(True)
                return setup.QDialog.Rejected
            with patch.object(setup.RunnerInstall, "exec", cancel), patch.object(setup, "Work") as work:
                dialog.begin_setup()
                work.assert_not_called()
            # A missing private copy can leave the original executable selected.
            record = runners.directory(key) / "runner.json"
            for layered in (True, False):
                data = load(record)
                data.update(managedSourceSha256=self.rows[key]["sha256"], originalVfs=True, layeredVfs=layered)
                save(record, data)
                def check_repair(box):
                    self.assertTrue(box.choice.isHidden())
                    box.show_details.click()
                    self.assertIn(player.LAYERED_PIN if layered else player.PIN, box.details.toPlainText())
                    return setup.QDialog.Rejected
                with patch.object(setup.RunnerInstall, "exec", check_repair):
                    dialog.begin_setup()
                    self.assertIsNone(dialog.worker)

    def test_switch_restores_xml_gate_and_keeps_all_stock_checks(self):
        light = self.install("vodka-0.9.0", private=True, layered=True)
        regular = self.install("lmb-0.8.1", private=True)
        archive = self.root / "packs.rpf"
        archive.touch()
        resource = {"profiles": {"Game": {"directory": str(self.root)}}, "active": "Game"}
        with (patch.object(setup.game_resources, "read", return_value=resource),
              patch.object(setup.game_resources, "cache_path", return_value=archive),
              patch.object(setup.reference_data, "environment",
                           side_effect=[{"archive": archive}, ValueError("Missing XML"), {"archive": archive}]) as check,
              patch.object(setup.reference_data, "handling_ready") as handling,
              patch.object(setup.reference_data, "stock_ids", side_effect=[range(327), range(326)]),
              patch.object(setup, "deployment_error", return_value="")):
            dialog = self.dialog(light)
            self.assertEqual(dialog.data_error, "")
            dialog.select(regular)
            self.assertEqual(dialog.data_error, "Missing XML")
            dialog.select(light)
            self.assertIn("stock index", dialog.data_error)
            self.assertEqual(check.call_args_list, [call(self.root, layered=True), call(self.root),
                                                    call(self.root, layered=True)])
            self.assertEqual(handling.call_count, 2)

    def test_layered_scan_keeps_protected_processing_and_manual_export_off(self):
        key = self.install("lmb-0.8.1", private=True, layered=True)
        row = dict(title="game.exe", catalog="catalog", directory=str(self.root))
        resource = {"profiles": {"Game": row}, "active": "Game"}
        with (patch.object(setup, "resources", return_value=("", "Select game files")) as state,
              patch.object(setup.game_resources, "read", return_value=resource),
              patch.object(setup, "deployment_error", return_value=""),
              patch("resource_dialog.authorize_scan") as authorize,
              patch("resource_dialog.scan_resources", return_value=(row, [])) as scan):
            dialog = self.dialog(key)
            dialog.goto(setup.DATA)
            dialog.requested_folder = str(self.root)
            dialog.resource_manual_path = None
            dialog.worker = Mock(error=None, result=row["title"])
            dialog.original_detected()
            dialog.worker.run()
            authorize.assert_not_called()
            scan.assert_called_once()
            args = scan.call_args.kwargs
            self.assertIs(args["layered"], True)
            self.assertFalse(args["authorized_protected_read"])
            self.assertIsNone(args["authorized_provider_port"])
            state.return_value = (str(self.root), "")
            dialog.original_prepared()
            self.assertEqual(dialog.data_error, "")
            self.assertTrue(dialog.permission_controls.isHidden())
            self.assertTrue(dialog.resource_manual.isHidden())
            self.assertFalse(dialog.needs_export())
            state.assert_called_with(self.root, layered=True)

    def test_separate_profiles_keep_fixed_pairings_and_offer_escape_from_missing_xml(self):
        for target, required in (("vodka-0.9.0", True), ("lmb-0.8.1", False)):
            with self.subTest(target=target), patch.object(setup, "resources", return_value=("", setup.EXPORT_REQUIRED)):
                key = self.install(target, private=True, layered=not required)
                dialog = self.dialog(key)
                current = runners.directory(key) / "runner.json"
                before = current.read_bytes()
                other = key[1:] + key[0]
                pending = dict(self.rows[key], original_vfs=False, layered_vfs=False,
                               required_layered=required, stock_target=target, prepare_original=True,
                               pairing_status="not-authorized")
                def open_profile(original):
                    self.assertEqual(original, key)
                    self.rows[other] = pending
                    runners.directory(other).mkdir(parents=True)
                    save(runners.directory(other) / "runner.json", load(current))
                    return other

                if required:
                    dialog.requested_folder = str(self.root)
                    dialog.goto(setup.DATA)
                    self.assertTrue(dialog.needs_export())
                    control = dialog.resource_alternate
                else:
                    dialog.toggle()
                    control = dialog.alternate
                self.assertFalse(control.isHidden())
                expected = stock_player.FORGE_NAME if required else "VISE 0.9.7"
                self.assertIn(expected, control.text())
                with patch.object(runners, "add_alternate", side_effect=open_profile):
                    control.click()
                    dialog.worker.run()
                def review(box):
                    self.assertTrue(box.choice.isHidden())
                    box.show_details.click()
                    self.assertIn(expected, box.runtime.text())
                    self.assertIs(box.layered, required)
                    self.assertIn(player.LAYERED_PIN if required else player.PIN, box.details.toPlainText())
                    return setup.QDialog.Rejected
                with patch.object(setup.RunnerInstall, "exec", review):
                    dialog.alternate_opened()
                self.assertEqual(dialog.key, other)
                self.assertIn(expected, dialog.combo.currentText())
                self.assertEqual(dialog.page, setup.SELECT)
                self.assertIn(expected, dialog.hint.text())
                self.assertTrue(dialog.alternate.isHidden())
                self.assertIsNone(dialog.worker)
                self.assertEqual(self.host.runner_key, key)
                self.assertEqual(current.read_bytes(), before)

    def test_verified_forge_launch_reaches_the_job_queue(self):
        from build_console import BuildConsole
        for target in ("vodka-0.9.0", "lmb-0.8.1"):
            key = self.install(target, private=True, layered=True)
            window = Mock(proc=None, runner_key=key)
            with (patch.object(runners, "require"), patch.object(runners, "target_conflict", return_value=None),
                  patch.object(QMessageBox, "warning") as warn):
                # Stop at the first job dispatch step without creating a real process.
                window.console.setCurrentIndex.side_effect = StopIteration
                with self.assertRaises(StopIteration):
                    BuildConsole.start_job(window, "launch")
                warn.assert_not_called()
                window.console.setCurrentIndex.assert_called_once_with(0)
                window.runner_dialog.assert_not_called()

    def test_reuse_verified_alternate_does_not_repeat_pairing(self):
        key = self.install("vodka-0.9.0", private=True)
        other = key[1:] + key[0]
        runners.directory(other).mkdir(parents=True)
        save(runners.directory(other) / "runner.json", load(runners.directory(key) / "runner.json"))
        self.rows[other] = dict(self.rows[key], layered_vfs=True, provider=stock_player.FORGE_NAME)
        save(runners.directory(other) / "multi-host.json", dict(arguments=["run", "game.exe"]))
        with (patch.object(setup, "resources", return_value=("GameData", "")),
              patch.object(setup, "deployment_error", return_value=""),
              patch.object(runners, "require") as require,
              patch.object(runners, "add_alternate", return_value=other),
              patch.object(setup.RunnerInstall, "exec") as approve):
            dialog = self.dialog(key)
            dialog.open_alternate()
            dialog.worker.run()
            dialog.alternate_opened()
            self.assertEqual(dialog.key, other)
            self.assertTrue(dialog.layered)
            approve.assert_not_called()
            require.assert_called_once_with(other)
            self.assertEqual(dialog.result(), 2)
