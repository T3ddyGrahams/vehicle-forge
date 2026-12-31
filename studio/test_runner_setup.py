import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget, QMessageBox
from PySide6.QtTest import QTest
import main
import runner_setup as setup
from project import save
from vehicle_runtime import runners


class RunnerSetupTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host = QWidget()
        self.host.runner_key = runners.REFERENCE
        self.addCleanup(self.host.deleteLater)
        self.rows = {}
        self.inspect = runners.inspect
        for p in (patch("vehicle_runtime.platform_support.IS_WINDOWS", True),
                  patch.object(runners, "HOME", self.root),
                  patch.object(runners, "inspect", side_effect=lambda key, **kw: self.rows[key]),
                  patch.object(setup, "resources", return_value=("GameData", ""))):
            p.start()
            self.addCleanup(p.stop)

    def install(self, version="0.8.1", **changes):
        exe = self.root/version/"evaluation-pair"/"vodka.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fixture")
        key = runners.add(exe)
        row = dict(self.inspect(key, display=True), name="VODKA", version=version,
                   profile_id="vodka-"+version, abi=1, recognized=True, game="1.0.2.1",
                   error="", pairing_status="verified", dependency_status="available", missing=[])
        row.update(changes)
        self.rows[key] = row
        save(runners.directory(key)/"multi-host.json", dict(arguments=["run", "game.exe"]))
        return key

    def dialog(self):
        d = setup.RunnerSetup(self.host, self.root)
        self.addCleanup(d.deleteLater)
        return d

    def test_direct_setup_can_choose_game_before_a_runner_profile_exists(self):
        dialog = self.dialog()
        with setup.QSignalBlocker(dialog.combo):
            dialog.combo.setCurrentIndex(-1)
        self.assertFalse(dialog.key)
        with patch.object(setup, "resources", return_value=("", "Select the original game folder.")):
            dialog._native_pending = (self.root, "0" * 64, "1.2.3", 621, False, 12000)
            dialog.goto(setup.DATA)
            self.assertEqual(dialog.page, setup.DATA)
            self.assertTrue(dialog.layered)
            self.assertTrue(dialog.next.isEnabled())
            self.assertTrue(dialog.permission_controls.isHidden())
            with patch.object(dialog, "choose_original") as choose:
                dialog.next.click()
                choose.assert_called_once()
            dialog.previous()
            self.assertIsNone(dialog._native_pending)
            self.assertEqual(dialog.page, setup.SELECT)

    def test_darner_selection_preserves_the_native_mode_and_game_hint(self):
        key = self.install("2026.12.26.01", name="Darner", profile_id="darner-2026.12.26.01",
                           abi=0, original_vfs=True, layered_vfs=True, compatibility="Compatible")
        row = self.rows[key]
        title = Path(row["path"]).with_name("game_scarlett_master.exe")
        title.touch()
        self.assertEqual(setup.game_location(row), title.parent)
        dialog = self.dialog()
        dialog.select(key)
        self.assertTrue(dialog.alternate.isHidden())
        self.assertTrue(dialog.layered)
        self.assertIn("Darner", dialog.combo.currentText())
        self.assertIn("Compatible", dialog.details.text())

    def test_failed_rescan_cannot_activate_an_unavailable_installation(self):
        key = self.install()
        dialog = self.dialog()
        dialog.select(key)
        dialog.rows.pop(key)
        dialog.render()
        self.assertFalse(dialog.active.isEnabled())
        dialog.set_busy("Scanning")
        dialog.set_busy("")
        self.assertFalse(dialog.active.isEnabled())

    def test_new_release_requires_review_before_preparing(self):
        from vehicle_runtime.runner_identity import Evidence
        key = self.install("10.2.0", name="Darner", profile_id=None, abi=0, recognized=False,
                           identity=Evidence("darner"), reviewable=True, compatibility="Untrusted")
        dialog = self.dialog()
        dialog.select(key)
        self.assertEqual(dialog.next.text(), "Verify installation")
        with patch.object(dialog, "prepare_player") as prepare, patch.object(dialog, "verify_release") as verify:
            dialog.advance()
            verify.assert_called_once_with(self.rows[key])
            prepare.assert_not_called()

    def test_offline_resources_do_not_need_runner_setup(self):
        with patch("vehicle_runtime.platform_support.IS_WINDOWS", False), \
                patch("tools.setup_sources.encoder_ready", return_value=True), \
                patch("runner_setup.RunnerSetup") as dialog:
            self.assertTrue(setup.check_build_tools(self.host, encoder_only=True))
            dialog.assert_not_called()

    def test_known_stock_selection_offers_private_setup_without_marking_it_ready(self):
        key = self.install("0.9.0", stock_target="vodka-0.9.0", support_available=True, abi=0,
                           pairing_status="not-authorized", dependency_status="missing",
                           error="No startup adapter", game="unconfigured")
        dialog = self.dialog()
        dialog.select(key)
        self.assertEqual(dialog.next.text(), "Check and prepare")
        self.assertTrue(dialog.next.isEnabled())
        self.assertFalse(dialog.ready)
        self.assertIn("private player", dialog.hint.text())
        with patch.object(dialog, "prepare_player") as prepare:
            dialog.advance()
            prepare.assert_called_once_with(self.rows[key])

    def test_precompiled_choice_uses_one_pairing_prompt_and_no_build(self):
        from vehicle_runtime import player_component
        target = "vodka-0.9.0"
        pin = player_component.review(target)
        key = self.install("0.9.0", stock_target=target, support_available=True,
                           runner_component=pin.archive, abi=0, pairing_status="not-authorized",
                           dependency_status="missing", game="unconfigured")
        dialog = self.dialog()
        dialog.select(key)
        self.assertIn("verify", dialog.hint.text())
        with (patch.object(player_component, "available", return_value=pin),
              patch.object(dialog, "prepare_source") as build,
              patch.object(QMessageBox, "exec", return_value=QMessageBox.Cancel) as ask):
            dialog.advance()
            ask.assert_called_once()
            build.assert_not_called()
            self.assertIsNone(dialog.worker)
            self.assertFalse(dialog.ready)

    def test_developer_build_offers_preparation_but_keeps_abi_zero(self):
        key = self.install("0.8.1", profile_id="lmb-0.8.1", stock_target="lmb-0.8.1",
                           support_available=False, source_build=True, source_cached=False, abi=0,
                           pairing_status="not-authorized", dependency_status="missing", game="unconfigured")
        dialog = self.dialog()
        dialog.select(key)
        self.assertIn("verified source", dialog.hint.text())
        self.assertEqual(dialog.next.text(), "Check and prepare")
        self.assertFalse(dialog.ready)
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Cancel) as ask:
            dialog.advance()
            ask.assert_called_once()
            self.assertIsNone(dialog.worker)
            self.assertFalse(dialog.ready)
        self.rows[key]["source_cached"] = True
        dialog.select(key)
        self.assertIn("reuse", dialog.hint.text())
        self.assertFalse(dialog.ready)

    def test_missing_original_file_can_retry_without_offline_or_legacy_loop(self):
        target = "lmb-0.8.1"
        key = self.install(profile_id=target, stock_target=target, support_available=False,
                           abi=0, pairing_status="not-authorized", dependency_status="missing",
                           installation_issue="Missing runner file: SDL3.dll. Restore the matching original files.",
                           game="unconfigured")
        dialog = self.dialog()
        dialog.select(key)
        self.assertEqual(dialog.next.text(), "Retry setup")
        self.assertIn("SDL3.dll", dialog.warning.text())
        self.assertNotIn("player package", dialog.details.text())
        self.assertNotIn("adapter", dialog.details.text())
        with patch.object(dialog, "prepare_player") as prepare, patch.object(dialog, "browse_folder") as browse:
            dialog.advance()
            prepare.assert_not_called()
            self.rows[key] = dict(self.rows[key], support_available=True, prepare_original=True,
                                  dependency_status="available", installation_issue=None)
            dialog.advance()
            prepare.assert_called_once_with(self.rows[key])
            browse.assert_not_called()

    def test_compile_install_stops_once_after_unsuccessful_setup(self):
        from unittest.mock import Mock
        from build_console import BuildConsole
        window = Mock(proc=None, runner_key=self.install())
        window.runner_dialog.return_value = True
        with patch.object(runners, "require", side_effect=ValueError("Missing runner file: SDL3.dll")):
            BuildConsole.start_job(window, "install")
        window.runner_dialog.assert_called_once_with()
        self.assertEqual(window.activity.report.call_args.args[0], "Missing runner file: SDL3.dll")
        self.assertEqual(window.activity.report.call_args.kwargs["action"], "Retry setup")
        window.console.setCurrentIndex.assert_not_called()

    def test_nested_runner_uses_only_the_matching_launcher_reference(self):
        game = self.root / "Game (test) [A] ä"
        game.mkdir()
        root = self.root / "Launcher"
        (root / "bin").mkdir(parents=True)
        runner = root / "bin" / "vodka.exe"
        runner.touch()
        settings = root / "launcher-config.json"
        row = dict(profile_id="vodka-0.9.0", path=str(runner))
        with patch("vehicle_runtime.launcher_link.stock_path", return_value=None):
            save(settings, dict(paths=dict(larpExe=str(runner), gameDir=str(game))))
            self.assertEqual(setup.game_location(row), game)
            save(settings, dict(paths=dict(larpExe=str(settings), gameDir=str(game))))
            self.assertIsNone(setup.game_location(row))
            for folder in (root, root / "bin"):
                exe = folder / "larp.exe"
                exe.touch()
                row = dict(profile_id="lmb-0.8.1", path=str(exe))
                (root / "game-dir.txt").write_text(str(game), encoding="utf-8")
                self.assertEqual(setup.game_location(row), game)

    def test_incomplete_lmb_toml_keeps_legacy_title_hint_and_prior_selection(self):
        root = self.root / "LMB"
        (root / "bin").mkdir(parents=True)
        stock = root / "bin/larp.exe"
        stock.touch()
        game = self.root / "original game"
        game.mkdir()
        title = game / "game.exe"
        title.touch()
        row = dict(profile_id="lmb-0.8.1", path=str(stock))
        with patch("vehicle_runtime.launcher_link.stock_path", return_value=stock):
            (root / "lmb.toml").write_text("[meta]\nconsole = 'series-x'\n")
            self.assertIsNone(setup.game_location(row))
            (root / "game-dir.txt").write_text(str(title), encoding="utf-8-sig")
            self.assertEqual(setup.game_location(row), game)
            self.assertEqual(setup.game_location(row, str(self.root)), self.root)

    def test_source_zip_shows_offline_action_for_original_without_startup_support(self):
        key = self.install("0.9.0", stock_target="vodka-0.9.0", support_available=False,
                           abi=0, pairing_status="not-authorized", dependency_status="missing",
                           error="No startup adapter", game="unconfigured")
        dialog = self.dialog()
        dialog.select(key)
        with patch.object(dialog, "prepare_player") as prepare, patch.object(dialog, "browse_folder") as browse:
            dialog.begin_setup()
            self.assertIn("edit projects offline", dialog.hint.text())
            self.assertNotIn("ABI", dialog.hint.text())
            self.assertEqual(dialog.next.text(), "Choose another folder")
            dialog.advance()
            prepare.assert_not_called()
            browse.assert_called_once()

    def test_settings_do_not_advertise_the_offline_reference_as_an_installation(self):
        from workspace import saved_runner_labels
        self.assertEqual(saved_runner_labels(runners.REFERENCE), [])
        key = self.install()
        self.assertEqual(saved_runner_labels(key), [runners.label(key)+"  ·  Selected"])
        ref = runners.directory(runners.REFERENCE)
        ref.mkdir(parents=True,exist_ok=True)
        save(ref/"multi-host.json",{})
        self.assertEqual(len(saved_runner_labels(key)),2)

    def test_settings_offer_readable_saved_choices_and_switch_back(self):
        from PySide6.QtWidgets import QDialog
        from workspace import saved_runner_labels
        first=self.install()
        other=self.install("0.9.0")
        labels=saved_runner_labels(first)
        self.assertTrue(any("vodka.exe" in name and "0.8.1" in name for name in labels))
        self.assertFalse(any(first[:8] in name for name in labels))
        runners.rename(other, "Test installation")
        self.assertIn("Test installation",saved_runner_labels(first))
        save(self.root/"active-runner.json",dict(profile=first))
        def pick(dialog):
            self.assertEqual(dialog.page,setup.SELECT)
            self.assertFalse(dialog.picker.isHidden())
            index=dialog.combo.findData(target)
            self.assertGreaterEqual(index,0)
            dialog.combo.setCurrentIndex(index)
            dialog.combo.activated.emit(index)
            return dialog.result()
        with patch("workspace.HOME",self.root), patch.object(runners,"detect"), \
                patch.object(QDialog,"exec",pick), patch.object(main.Studio,"start_job") as job:
            host=main.Studio()
            self.addCleanup(host.deleteLater)
            for target in (other,first):
                self.assertTrue(host.runner_dialog(saved=True))
                self.assertEqual(runners.active(),target)
            job.assert_not_called()

    def test_disconnected_saved_runner_has_location_and_recovery(self):
        key=self.install()
        self.rows.clear()
        self.host.runner_key=key
        d=setup.RunnerSetup(self.host,self.root,automatic=True)
        self.addCleanup(d.deleteLater)
        self.assertFalse(d.combo.isHidden())
        self.assertIn("Unavailable",d.combo.currentText())
        self.assertIn("vodka.exe",d.combo.currentText())
        self.assertIn("Reconnect",d.hint.text())
        self.assertEqual(d.next.text(),"Select runner folder…")
        self.assertFalse(d.finish.isEnabled())
        with patch.object(d,"browse_folder") as browse:
            d.next.click()
            browse.assert_called_once()

    def test_pending_player_is_distinct_from_stock_and_does_not_skip_consent(self):
        for eligible, version in ((False, "0.8.1"), (True, "0.9.0")):
            key = self.install(version, abi=0, player_eligible=eligible, pairing_status="not-authorized",
                               error="No verified synchronous startup adapter for this executable")
            d = setup.RunnerSetup(self.host, self.root, automatic=True)
            self.addCleanup(d.deleteLater)
            d.select(key)
            d.goto(setup.SELECT)
            self.assertFalse(d.finish.isEnabled())
            self.assertIn("Blocked", d.details.text())
            with patch.object(d, "prepare_player") as prepare, patch.object(d, "browse_folder") as browse:
                if eligible:
                    self.assertIn("activation pending", d.details.text())
                    self.assertNotIn("ABI 0", d.details.text())
                    self.assertNotIn("No verified synchronous", d.details.text())
                    self.assertEqual(d.next.text(), "Check and prepare")
                    d.next.click()
                    prepare.assert_called_once_with(self.rows[key])
                    browse.assert_not_called()
                else:
                    self.assertIn("ABI 0", d.details.text())
                    self.assertIn("VISE alone", d.warning.text())
                    self.assertEqual(d.next.text(), "Choose another folder")
                    d.next.click()
                    browse.assert_called_once()
                    prepare.assert_not_called()

    def test_folder_selection_defers_abi_preparation(self):
        from PySide6.QtWidgets import QFileDialog
        key=self.install(abi=0,pairing_status="not-authorized")
        (runners.directory(key)/"multi-host.json").unlink()
        exe=Path(self.rows[key]["path"])
        d=self.dialog()
        d.goto(setup.SELECT)
        with patch.object(QFileDialog,"getExistingDirectory",return_value=str(exe.parent)), \
                patch.object(setup,"folder_candidates",return_value=([exe],[])):
            d.next.click()
            for _ in range(100):
                if d.worker is None:break
                QTest.qWait(20)
        self.assertEqual(d.key,key)
        self.assertEqual(d.next.text(),"Choose another folder")
        self.assertEqual(d.page,setup.SELECT)
        self.assertFalse(d.finish.isEnabled())

    def test_readable_source_without_hardlinks_keeps_resource_work_separate(self):
        key = self.install(abi=0,pairing_status="not-authorized")
        (runners.directory(key)/"multi-host.json").unlink()
        self.host.runner_key = key
        with patch.object(setup,"deployment_error",return_value="The shared filesystem has no hardlinks."):
            d = self.dialog()
            d.goto(setup.DATA)
            self.assertIn("Resources ready",d.resource_status.text())
            self.assertTrue(d.needs_overlay)
            self.assertTrue(d.next.isEnabled())
            d.advance()
            self.assertEqual(d.page,setup.PREPARE)
            self.assertEqual(d.task,"source")
            d.goto(setup.DATA)
            d.data_error = "Select original game files"
            d.render()
            self.assertTrue(d.next.isEnabled())

    def test_missing_runner_never_offers_download_or_build(self):
        key=self.install(abi=0,pairing_status="not-authorized")
        d=self.dialog()
        d.select(key)
        d.begin_setup()
        self.assertIsNone(d.worker)
        self.assertFalse(d.ready)
        self.assertEqual(d.next.text(),"Choose another folder")
        self.assertFalse(set(d.maintenance) & {"source","build","repair","update"})
        self.assertFalse(hasattr(d,"version"))

    def test_fresh_rescan_switch_and_recheck(self):
        d = self.dialog()
        self.assertEqual(d.page, setup.SELECT)
        self.assertFalse(d.finish.isEnabled())
        old = self.install("0.8.0")
        latest = self.install()
        with patch.object(runners, "detect") as detect:
            d.rescan()
            for _ in range(100):
                if d.worker is None:break
                QTest.qWait(20)
            detect.assert_not_called()
        self.assertEqual(d.key, latest)
        d.combo.setCurrentIndex(d.combo.findData(old))
        self.assertTrue(d.ready)
        self.assertEqual((d.key, d.page), (old, setup.SELECT))
        with patch.object(runners, "require", side_effect=ValueError("changed")), \
                patch.object(QMessageBox, "warning") as warn:
            d.advance()
            self.assertEqual((d.key,d.page), (old,setup.READY))
            warn.assert_called_once()
            self.assertEqual(d.result(), 0)

    def test_finish_activates_without_launch(self):
        from PySide6.QtWidgets import QDialog
        key = self.install()
        def finish(dialog):
            self.assertEqual(dialog.page,setup.READY)
            self.assertTrue(dialog.active.isHidden())
            self.assertEqual(dialog.finish.text(),"Finish")
            dialog.finish.click()
            return dialog.result()
        with patch("workspace.HOME",self.root), patch.object(runners,"detect"), \
                patch.object(QDialog,"exec",finish), patch.object(main.Studio,"start_job") as job:
            host = main.Studio()
            self.addCleanup(host.deleteLater)
            self.assertTrue(host.runner_dialog())
            self.assertEqual(runners.active(),key)
            job.assert_not_called()
            restarted = main.Studio()
            self.addCleanup(restarted.deleteLater)
            self.assertEqual(restarted.runner_key,key)
            next(a for a in restarted.menus["Build"].actions() if a.text()=="Launch Game").trigger()
            job.assert_called_once_with("launch")

    def test_prepare_environment_action(self):
        from vehicle_runtime import game_environment
        key=self.install()
        (runners.directory(key)/"multi-host.json").unlink()
        self.rows[key]["error"]="No isolated native game profile"
        self.host.runner_key=key
        d=self.dialog()
        self.assertEqual(d.task,"bind")
        def bind(*args, **kwargs):
            save(runners.directory(key)/"multi-host.json",dict(arguments=["run","game.exe"]))
            self.rows[key]["error"]=""
        with patch.object(game_environment,"plan",return_value=(self.root/"game.exe",self.root/"copy",0)), \
                patch.object(game_environment,"prepare",side_effect=bind) as prep, \
                patch.object(QMessageBox,"exec",return_value=QMessageBox.Yes):
            d.next.click()
            for _ in range(100):
                if d.worker is None:break
                QTest.qWait(20)
            prep.assert_called_once()
            self.assertEqual(d.page,setup.READY)
            self.assertTrue(d.finish.isEnabled())

    def test_ready_skips_setup_and_missing_resources_return_to_data(self):
        self.host.runner_key = self.install()
        d = self.dialog()
        self.assertEqual(d.page, setup.READY)
        self.assertTrue(d.advanced.isHidden())
        setup.resources.return_value = ("", "Reconnect drive")
        d.refresh_status()
        self.assertEqual(d.page, setup.DATA)
        self.assertIn("Reconnect", d.warning.text())
        self.assertFalse(d.finish.isEnabled())

    def test_local_runtime_failure_precedes_player_consent_and_download(self):
        for version, state, abi in (("0.9.0", "missing", 0), ("0.8.1", "unavailable", 1)):
            key = self.install(version, abi=abi, player_eligible=True, pairing_status="not-authorized",
                               error="No verified synchronous startup adapter for this executable",
                               dependency_status=state, runtime_missing=["shader-replace/a"],
                               runtime_recovery="Verify local shader-replace/a")
            d = setup.RunnerSetup(self.host, self.root, automatic=True)
            self.addCleanup(d.deleteLater)
            d.select(key)
            d.goto(setup.SELECT)
            with patch.object(d, "prepare_player") as prepare, patch.object(d, "browse_folder") as browse:
                d.begin_setup()
                self.assertIn("local runner files", d.warning.text())
                self.assertIn("shader-replace/a", d.details.text())
                self.assertNotIn("No verified synchronous", d.details.text())
                self.assertNotIn("Choose Check and prepare", d.details.text())
                self.assertEqual(d.next.text(), "Choose another folder")
                self.assertFalse(d.finish.isEnabled())
                d.next.click()
                browse.assert_called_once()
                prepare.assert_not_called()

    def test_incomplete_runtime_cannot_be_repaired_by_studio(self):
        key=self.install(dependency_status="missing")
        d=self.dialog()
        d.select(key)
        d.begin_setup()
        self.assertEqual(d.page,setup.SELECT)
        self.assertIsNone(d.worker)
        self.assertEqual(d.next.text(),"Choose another folder")
        self.assertFalse(d.finish.isEnabled())

    def test_reuse_requires_destination_match(self):
        target = self.rows[self.install(pairing_status="missing")]
        source = self.rows[self.install("0.8.0")]
        with patch.object(runners, "component_pair", return_value=({}, ["missing"])) as check:
            self.assertIsNone(setup.matching_components(target, self.rows))
            self.assertEqual(check.call_args.args[2], Path(target["path"]))
            check.return_value = ({}, [])
            self.assertEqual(setup.matching_components(target, self.rows), Path(source["path"]).parent)

    def test_automatic_existing_profile_finishes_after_strict_check(self):
        key = self.install()
        d = setup.RunnerSetup(self.host,self.root,automatic=True)
        self.addCleanup(d.deleteLater)
        d.goto(setup.SELECT)
        d.select(key)
        with patch.object(runners,"require") as require:
            d.begin_setup()
        require.assert_called_once_with(key)
        self.assertEqual(d.result(),2)

    def test_prepared_resources_without_encoder_or_diagnostics_do_not_start_build(self):
        key = self.install(runtime="Optional diagnostics off", player_eligible=True)
        d = self.dialog()
        d.select(key)
        d.goto(setup.SELECT)
        with patch("tools.setup_sources.encoder_path",return_value=self.root/"missing.exe"), \
                patch("tools.setup_sources.prepare_encoder") as build, \
                patch("resource_dialog.authorize_scan") as scan, patch.object(d,"prepare_player") as activation, \
                patch.object(runners,"require"):
            d.begin_setup()
            build.assert_not_called()
            scan.assert_not_called()
            activation.assert_not_called()
            self.assertTrue(d.ready)
            self.assertEqual(d.page,setup.READY)

    def test_automatic_setup_pauses_for_missing_game_and_unknown_profile(self):
        key = self.install()
        d = setup.RunnerSetup(self.host,self.root,automatic=True)
        self.addCleanup(d.deleteLater)
        d.goto(setup.SELECT)
        d.select(key)
        d.data_error = "Missing files"
        with patch.object(setup,"game_location",return_value=self.root), patch.object(d,"prepare_original") as prepare:
            d.begin_setup()
            self.assertEqual(d.page,setup.DATA)
            self.assertEqual(d.requested_folder,str(self.root))
            prepare.assert_not_called()
        d.previous()
        d.rows[key]["profile_id"]=None
        d.begin_setup()
        self.assertEqual(d.page,setup.SELECT)
        self.assertEqual(d.result(),0)

    def test_manual_game_location_replaces_stale_warnings_until_scanned(self):
        key = self.install()
        d = self.dialog()
        d.select(key)
        d.goto(setup.DATA)
        d.folder = ""
        d.data_error = "Select your original game folder to prepare resources."
        d.authorization.setEnabled(False)
        with patch("resource_dialog.set_authorization_scope", return_value=False), \
                patch("resource_dialog.authorize_scan") as scan:
            d.prepare_original(self.root)
            d.render()
            self.assertEqual(d.requested_folder, str(self.root.resolve()))
            self.assertEqual(d.warning.text(), "")
            self.assertIn("META/XML", d.resource_status.text())
            self.assertEqual(d.next.text(), "Use clear files only")
            self.assertIsNone(d.worker)
            scan.assert_not_called()
            d.resource_failure("Missing game files", "Details for the previous folder")
            self.assertIn("Missing game files", d.warning.text())
            d.prepare_original(self.root / "other")
            self.assertTrue(d.resource_details.isHidden())
            self.assertEqual(d.warning.text(), "")
            self.assertNotIn("previous folder", d.resource_notes)
            with patch.object(d, "prepare_original") as prepare:
                d.advance()
                prepare.assert_called_once_with(d.requested_folder)

    def test_protected_startup_offers_export_instead_of_repeating_scan(self):
        from unittest.mock import Mock
        key=self.install()
        d=self.dialog()
        d.select(key)
        d.goto(setup.DATA)
        d.requested_folder=str(self.root)
        d.authorization.setEnabled(False)
        d.worker=Mock(error="",result=({"title":"game.exe","catalog":"catalog"},[setup.EXPORT_REQUIRED]))
        d.original_prepared()
        self.assertIn("ccs_core_vehicle_nonrpf.meta",d.warning.text())
        self.assertEqual(d.next.text(),"Select META/XML file…")
        self.assertTrue(d.next.isEnabled())
        self.assertTrue(d.resource_manual.isHidden())
        with patch.object(setup.QFileDialog,"getOpenFileName",return_value=("","")) as pick, \
                patch.object(d,"prepare_original") as prepare:
            d.next.click()
            pick.assert_called_once()
            prepare.assert_not_called()
            self.assertTrue(d.needs_export())
            pick.return_value=("verified.xml","")
            d.next.click()
            prepare.assert_called_once_with(d.requested_folder,manual="verified.xml")
        d.choose_resource_source()
        self.assertFalse(d.needs_export())
        self.assertFalse(d.resource_manual.isHidden())
        self.assertEqual(d.next.text(),"Use clear files only")

    def test_launcher_reference_requires_same_executable(self):
        key = self.install()
        row = self.rows[key]
        runner = Path(row["path"])
        settings = runner.parent/"launcher-config.json"
        with patch("vehicle_runtime.launcher_link.stock_path",return_value=None):
            save(settings,dict(paths=dict(larpExe=str(runner),gameDir=str(self.root))))
            self.assertEqual(setup.game_location(row),self.root)
            save(settings,dict(paths=dict(larpExe=str(settings),gameDir=str(self.root))))
            self.assertIsNone(setup.game_location(row))

    def test_multiple_executables_require_a_choice_before_registering_one(self):
        first = self.root / "First.exe"
        second = self.root / "bin" / "Second.exe"
        dialog = self.dialog()
        dialog.end_scan = lambda: (type("Result", (), dict(error="", result=([first], [second], [])))(), False)
        with patch.object(setup.QInputDialog, "getItem", return_value=("", False)) as ask, \
                patch.object(dialog, "scan_folder") as scan, patch.object(runners, "add") as add:
            dialog.folder_scanned(str(self.root))
            self.assertEqual(ask.call_args.args[3], [str(first), str(second)])
            scan.assert_not_called()
            add.assert_not_called()
            ask.return_value = (str(second), True)
            dialog.folder_scanned(str(self.root))
            scan.assert_called_once_with(str(second))
            add.assert_not_called()

    def test_direct_executable_selection_uses_the_same_scan(self):
        dialog = self.dialog()
        dialog.resize(640, 480)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.choose_exe.isVisible())
        self.assertTrue(dialog.choose_exe.accessibleName())
        exe = str(self.root / "Unlisted engine.exe")
        with patch.object(setup.QFileDialog, "getOpenFileName", return_value=(exe, "")), \
                patch.object(dialog, "scan_folder") as scan:
            dialog.choose_exe.click()
            scan.assert_called_once_with(exe)

    def test_cancel_does_not_authorize_mod_or_fall_back_to_a_player(self):
        from runner_status import origin_status
        from vehicle_runtime import mod_service
        key = self.install("0.9.0", origin_unverified=True, pairing_status="not-authorized",
                           native_approved=False, native_bound=False, abi=0,
                           prepare_original=True, support_available=True)
        row = self.rows[key]
        row["native_offer"] = dict(path=row["path"], hostSha256="a"*64, runtime="b"*64,
                                   archiveSha256="c"*64, components={}, mods=str(self.root/"mods"))
        dialog = self.dialog()
        dialog.select(key)
        with patch.object(setup.RunnerInstall, "exec", return_value=setup.QDialog.Rejected) as ask, \
                patch.object(mod_service, "setup") as setup_mod, patch.object(dialog, "prepare_player") as separate:
            dialog.begin_setup()
            ask.assert_called_once()
            setup_mod.assert_not_called()
            separate.assert_not_called()
            self.assertIsNone(dialog.worker)
            self.assertIn("local trust required", origin_status(row))
            bound = dict(row, pairing_status="verified", native_mod=True, native_approved=True)
            self.assertIn("Trusted locally", origin_status(bound))
            self.assertNotIn("Official", origin_status(bound))
            self.assertEqual(origin_status(dict(bound, origin_unverified=False, origin_source="official release")),
                             "Official release matched")

    def test_new_folder_requires_one_local_confirmation_without_zip_or_manual_hash(self):
        from vehicle_runtime import runner_identity, runner_release, managed_player
        key = self.install("10.2.0", name="VODKA", profile_id="vodka-0.9.0", abi=0,
                           prepare_original=True, stock_target="vodka-0.9.0", support_available=True,
                           origin_unverified=True, compatibility="Experimental", pairing_status="not-authorized")
        path = Path(self.rows[key]["path"])
        dialog = setup.RunnerSetup(self.host, self.root, automatic=True)
        self.addCleanup(dialog.deleteLater)
        dialog.resize(640, 480)
        dialog.show()
        def finished():
            dialog.end_scan()
        approvals = []
        def consent(box):
            approvals.append((box.title.text(), box.warning.text(), box.cancel.isDefault(),
                              box.install.text()))
            return setup.QDialog.Accepted
        with patch.object(setup, "folder_candidates", return_value=([],[path],[])), \
                patch.object(runner_identity, "identify", return_value=runner_identity.Evidence("vodka")), \
                patch.object(runner_release, "inspect_selected", return_value=("vodka-0.9.0","1"*64)) as inspect, \
                patch.object(runners, "add", return_value=key), \
                patch.object(managed_player, "prepare") as prepare, \
                patch.object(setup.RunnerInstall, "exec", consent), \
                patch.object(setup.QFileDialog, "getOpenFileName", side_effect=AssertionError("unexpected ZIP")), \
                patch.object(setup.QInputDialog, "getText", side_effect=AssertionError("unexpected hash")), \
                patch.object(dialog, "player_finished", side_effect=finished):
            dialog.scan_folder(str(path.parent))
            for _ in range(250):
                QTest.qWait(10)
                if dialog.worker is None:
                    break
            self.assertIsNone(dialog.worker)
            inspect.assert_called_once()
            self.assertEqual(len(approvals), 1)
            prompt, warning, safe_default, action = approvals[0]
            self.assertTrue(safe_default)
            self.assertIn("VODKA", prompt)
            self.assertIn("trust its source", warning)
            self.assertEqual(action, "Trust && Install")
            prepare.assert_called_once()
            self.assertTrue(prepare.call_args.kwargs["layered"])
            self.assertIn("origin unverified", dialog.warning.text())
            self.assertIn("unconfirmed", dialog.warning.text())
            from runner_status import format_status
            self.assertIn("origin unverified", format_status(self.rows[key]))

    def test_setup_refresh_only_rechecks_the_current_program_but_rescan_checks_all(self):
        other = self.install("0.8.1")
        key = self.install("0.9.0")
        dialog = self.dialog()
        dialog.select(key)
        with patch.object(runners, "inspect", wraps=runners.inspect) as inspect:
            dialog.select(key, current_only=True)
            self.assertIn(key, [c.args[0] for c in inspect.call_args_list])
            self.assertNotIn(other, [c.args[0] for c in inspect.call_args_list])
            self.assertIn(other, dialog.rows)
            inspect.reset_mock()
            dialog.rescan()
            self.assertIn(other, [c.args[0] for c in inspect.call_args_list])

    def test_bad_release_digest_does_not_prepare_or_ask_for_a_bypass(self):
        from vehicle_runtime import runner_identity, runner_release
        key = self.install("10.2.0", profile_id=None, identity=runner_identity.Evidence("vodka"),
                           recognized=False, abi=0, reviewable=True, compatibility="Untrusted")
        dialog = self.dialog()
        dialog.select(key)
        with patch.object(runner_release, "verify", side_effect=ValueError("Invalid publisher SHA-256")), \
                patch.object(dialog, "prepare_player") as prepare, patch.object(setup.QMessageBox, "exec") as question:
            dialog.advance()
            for _ in range(250):
                QTest.qWait(10)
                if dialog.worker is None:
                    break
            self.assertIn("Invalid publisher SHA-256", dialog.warning.text())
            prepare.assert_not_called()
            question.assert_not_called()
