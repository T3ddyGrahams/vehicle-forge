"""Settings must use Studio's own configuration, without opening a game or an audio device."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QToolButton

import main
import studio_settings as settings
from engine_sound import audition, player
from engine_panel import EngineDialog
from vehicle_runtime import runners


class StudioSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name).resolve()/"VehicleForge"
        (home/"Projects").mkdir(parents=True)
        for override in (patch("main._verify_offline", True), patch("workspace.HOME", home),
                         patch("studio_library.HOME", home), patch("main.HOME", home),
                         patch.object(runners, "HOME", home),
                         patch("activity.read_task", lambda owner, title, action: action())):
            override.start()
            self.addCleanup(override.stop)
        self.ui = ui = main.Studio()
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        ui.backup.stop()
        self.assertEqual(Path(ui.prefs.fileName()), home/"verify.ini")
        self.addCleanup(self.dispose)

    def dispose(self):
        self.ui.backup.stop()
        self.ui.prefs.sync()
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_six_categories_from_home_and_with_dirty_project(self):
        ui = self.ui
        action = next(a for a in ui.menus["Edit"].actions() if a.shortcut().toString() == "Ctrl+,")
        with patch.object(QDialog, "exec", return_value=QDialog.Rejected) as show:
            self.assertTrue(action.isEnabled())
            action.trigger()
            show.assert_called_once()
        self.assertTrue(ui.open(main.ROOT/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle"))
        ui.fields["name"].setText("Work in progress")
        ui.sync()
        before = (deepcopy(ui.p), ui.saved, ui.path, ui.stack.currentIndex(), ui.active_section)
        original = {key: ui.prefs.value(key) for key in ui.prefs.allKeys()}

        def review(dialog):
            self.assertEqual([dialog.nav.item(i).data(Qt.UserRole) for i in range(dialog.nav.count())],
                             ["general", "workspace", "runners", "viewport", "audio", "advanced"])
            self.assertTrue(dialog.findChild(QPushButton, "reviewStorage"))
            dialog.seconds.setValue(345)
            dialog.units.setCurrentIndex(1)
            dialog.language.setCurrentIndex(1)
            dialog.pause.toggle()
            dialog.samples.setCurrentIndex(0)
            dialog.options["glossy"].toggle()
            dialog.volume.setValue(70)
            return QDialog.Rejected

        with patch.object(QDialog, "exec", review), patch.object(ui, "confirm_leave",
                                                               side_effect=AssertionError):
            ui.settings_dialog()
        self.assertEqual(before, (ui.p, ui.saved, ui.path, ui.stack.currentIndex(), ui.active_section))
        self.assertEqual(original, {key: ui.prefs.value(key) for key in ui.prefs.allKeys()})

    def test_commit_and_reopen_use_existing_models_and_keys(self):
        ui = self.ui
        ui.prefs.setValue("previewDevice", "keep previous device")
        d = settings.Settings(ui, self.home, "viewport")
        self.assertEqual(d.pages.currentWidget().objectName(), "viewport")
        self.assertFalse(d.devices_loaded)
        d.seconds.setValue(90)
        d.samples.setCurrentIndex(d.samples.findData(2))
        d.camera.setCurrentIndex(2)
        d.units.setCurrentIndex(1)
        d.lift.setValue(2.)
        d.units.setCurrentIndex(0)
        self.assertAlmostEqual(d.lift.value(), 5.08)
        d.pause.setChecked(True)
        d.manual.setChecked(True)
        d.context.setChecked(False)
        d.options["glossy"].setChecked(False)
        d.quality.setCurrentIndex(0)
        d.language.setCurrentIndex(1)
        d.appearance.setCurrentIndex(1)
        d.commit()
        self.assertEqual(ui.menus["File"].title(), "Datei")
        self.assertEqual(ui.workspace_title.text(), "Arbeitsbereich")
        self.assertEqual(ui.scene_title.text(), "Szene")
        self.assertIn("Layout zurücksetzen", [a.text() for a in ui.menus["View"].actions()])
        self.assertEqual(ui.nav.item(0).text().strip(), "Übersicht")
        from project_sections import Page
        ui.navigate(Page.MATERIALS)
        self.assertEqual(ui.heading.text(), "Materialien")
        self.assertEqual(ui.section_picker.currentData(), Page.MATERIALS)
        self.assertTrue(ui.pause.isChecked())
        self.assertEqual(ui.backup.interval(), 90000)
        self.assertEqual(ui.environment_panel.world.quality, 0)
        self.assertFalse(ui.environment_panel.world.glossy)
        self.assertAlmostEqual(ui.environment_panel.world.height, 5.08)
        settings.apply_camera(ui)
        self.assertEqual(ui.camera_picker.currentIndex(), 2)
        self.assertEqual((ui.view.yaw, ui.view.pitch), (0, 0))
        ui.prefs.sync()
        stored = QSettings(str(self.home/"verify.ini"), QSettings.IniFormat)
        self.assertEqual(settings.antialias_samples(stored), 2)
        self.assertIn("previewWorld", stored.allKeys())
        self.assertTrue(stored.value("reviewImport", type=bool))
        self.assertFalse(stored.value("contextGuides", type=bool))
        self.assertEqual(stored.value("previewDevice"), "keep previous device")
        again = settings.Settings(ui, self.home)
        self.assertEqual(again.nav.item(0).text().strip(), "Allgemein")
        self.assertEqual(again.seconds.value(), 90)
        again.language.setCurrentIndex(0)
        again.appearance.setCurrentIndex(0)
        again.commit()
        self.assertEqual(ui.menus["File"].title(), "File")
        self.assertEqual(ui.workspace_title.text(), "Workspace")
        self.assertIn("Reset layout", [a.text() for a in ui.menus["View"].actions()])
        self.assertEqual(ui.nav.item(0).text().strip(), "Overview")
        self.assertEqual(ui.heading.text(), "Materials")
        self.assertEqual(ui.section_picker.currentData(), Page.MATERIALS)
        self.assertNotIn(settings._CONTRAST, ui.styleSheet())

    def test_unknown_units_remain_raw_and_conversions_never_modify_vehicle(self):
        ui = self.ui
        ui.p = {"donorSelection": {"mode": "auto", "score": 90, "id": "", "summary": "",
                                   "name": "", "confidence": "High", "metres": None}}
        ui.prefs.setValue("displayUnits", "imperial")
        self.assertIn("source units", settings.dimension_text(ui, (100,), fitted=False))
        ui.p["donorSelection"]["metres"] = .01
        before = deepcopy(ui.p)
        self.assertEqual(settings.dimension_text(ui, (100,), fitted=False), "3.28 ft")
        self.assertEqual(settings.dimension_text(ui, (1,), fitted=True), "3.28 ft")
        ui.prefs.setValue("displayUnits", "metric")
        self.assertEqual(settings.dimension_text(ui, (100,), fitted=False), "1.00 m")
        self.assertEqual(ui.p, before)

    def test_workspace_cancel_and_busy_do_not_switch_or_commit_other_preferences(self):
        ui = self.ui
        dest = self.home.parent/"new"
        def choose(dialog):
            dialog.folder.setEditText(str(dest))
            dialog.seconds.setValue(560)
            return QDialog.Accepted
        with patch.object(QDialog, "exec", choose), patch("workspace.workspace_choice", return_value=None), \
                patch("workspace_storage.activate") as activate:
            ui.settings_dialog("workspace")
            activate.assert_not_called()
        self.assertFalse(ui.prefs.contains("autosave"))
        dialog = settings.Settings(ui, self.home)
        dialog.folder.setEditText(str(self.home/"Projects"))
        self.assertFalse(dialog.save.isEnabled())
        dialog.folder.setEditText(str(dest))
        self.assertTrue(dialog.save.isEnabled())
        with patch.object(ui, "proc", object()):
            with self.assertRaises(ValueError):
                dialog.activate_workspace()
        self.assertFalse(dest.exists())

    def test_first_run_actions_stay_with_existing_runner_owner(self):
        d = settings.Settings(self.ui, self.home)
        with patch.object(d, "_inspect") as inspect, patch.object(self.ui, "runner_dialog") as setup, \
                patch.object(self.ui, "prepare_references") as resources:
            d._configure(browse=True)
            setup.assert_called_once_with(True, saved=False)
            d._configure(saved=True)
            setup.assert_called_with(False, saved=True)
            d._configure(game=True)
            resources.assert_called_once_with()
            self.assertEqual(inspect.call_count, 3)
        info = dict(path=str(self.home/"private"/"run.exe"), original_path=str(self.home/"original"/"run.exe"),
                    error="", version="next")
        with patch("game_resources.read", return_value={"profiles": {"p": {"directory": "local"}}, "active": "p"}), \
                patch("workspace.saved_runner_labels", return_value=["profile"]), \
                patch.object(runners, "inspect", return_value=info) as inspect, \
                patch.object(runners, "target_conflict", return_value="conflict"), \
                patch("runner_status.format_status", side_effect=lambda row: row["error"]):
            result = settings.runner_snapshot(self.home, "chosen")
            inspect.assert_called_once_with("chosen", display=True)
        self.assertEqual(result["runner"], str(self.home/"original"))
        self.assertEqual(result["game"], "local")
        self.assertEqual(result["status"], "conflict")
        d._checked(0, result)
        d._checked(-1, {"status": "stale"})
        self.assertEqual(d.status.text(), "conflict")

    def test_runner_warning_is_visible_without_opening_the_full_report(self):
        d = settings.Settings(self.ui, self.home)
        self.addCleanup(d.deleteLater)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.probed = True
        d.go("runners")
        d.show()
        info = dict(path=str(self.home/"example"/"test.exe"), name="Example", version="next",
                    error="", origin_unverified=True, original_vfs=True, pairing_status="verified",
                    dependency_status="available", game="test")
        with patch("game_resources.read", return_value={"profiles": {}, "active": ""}), \
                patch("workspace.saved_runner_labels", return_value=["Example"]), \
                patch.object(runners, "inspect", return_value=info), \
                patch.object(runners, "target_conflict", return_value=""), \
                patch("runner_status.format_status", return_value="Diagnostic report"):
            result = settings.runner_snapshot(self.home, "test")
        d._checked(0, result)
        self.assertIn("Example", d.runner_summary.text())
        self.assertIn("unverified", d.runner_notice.text())
        self.assertTrue(d.runner_notice.isVisibleTo(d))
        self.assertFalse(d.status.isVisibleTo(d))
        d._checked(0, dict(result, problem="File mismatch"))
        self.assertIn("File mismatch", d.runner_notice.text())
        self.assertIn("unverified", d.runner_notice.text())
        link = next(b for b in d.pages.currentWidget().findChildren(QToolButton, "disclosure")
                    if not b.isChecked())
        link.click()
        self.assertEqual(d.status.text(), "Diagnostic report")
        self.assertTrue(d.status.isVisibleTo(d))
        self.assertEqual(d.paths["runner"].text(), str(self.home/"example"))
        d._checked(0, dict(result, unverified=False))
        self.assertFalse(d.runner_notice.isVisibleTo(d))

    def test_long_workspace_text_keeps_exact_path_and_old_location_when_changing(self):
        d = settings.Settings(self.ui, self.home, "workspace")
        self.addCleanup(d.deleteLater)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.show()
        self.assertFalse(d.active_folder.isVisibleTo(d))
        target = self.home.parent/("new-folder-"*13)
        d._pick(target)
        self.assertEqual(d._target(), target)
        self.assertEqual(d.folder.lineEdit().text(), str(target))
        self.assertEqual(d.folder.toolTip(), str(target))
        self.assertTrue(d.active_folder.isVisibleTo(d))
        self.assertEqual(d.active_folder.toolTip(), str(d.current))
        d._pick(d.current)
        self.assertFalse(d.active_folder.isVisibleTo(d))
        self.assertFalse(target.exists())

    def test_component_list_keeps_failed_actions_and_full_diagnostics(self):
        import system_page
        with patch.object(system_page.SystemPage, "refresh"):
            page = system_page.SystemPage(self.ui)
        rows = [(0,"Local library","Requires 1.0","core","1.0","Installed",""),
                (0,"Failed library","Requires 2.0","core","","Check failed","Check traceback"),
                (1,"Vehicle compiler","Texture encoding","build","","Missing","")]
        with patch.object(page, "finished", return_value=Mock(error=None, result=rows)), \
                patch.object(system_page.setup_sources, "build_id", return_value="test"):
            page.checked()
        shown = [i.text() for i in page.scroll.widget().findChildren(QLabel)]
        self.assertNotIn("Local library", shown)
        self.assertIn("Failed library", shown)
        self.assertTrue(any("Microsoft" in t and "GB" in t for t in shown))
        self.assertTrue(page.detail.isHidden())
        for data in ("Local library", "Requires 1.0", "Check traceback", system_page.COST, system_page.DETAILS):
            self.assertIn(data, page.detail.toPlainText())
        with patch.object(page, "install") as install:
            page.install_selected()
            install.assert_called_once_with(["core"])
            page.build.setChecked(True)
            page.install_selected()
            install.assert_called_with(["build", "core"])

    def test_startup_is_opt_in_and_never_preempts_an_open_project(self):
        ui = self.ui
        recent = self.home/"Projects"/"saved.vehicle"
        recent.touch()
        ui.prefs.setValue("recent", [str(recent)])
        with patch.object(ui, "open") as launch:
            settings.restore_startup(ui)
            launch.assert_not_called()
            ui.prefs.setValue("startupPage", "recent")
            settings.restore_startup(ui)
            launch.assert_called_once_with(recent)
            with patch.object(ui, "p", {"name":"unsaved"}):
                settings.restore_startup(ui)
            launch.assert_called_once()

    def test_local_decoder_consent_is_bound_to_the_file_and_the_saved_preferences(self):
        with patch.object(player, "preview_devices", return_value={}):
            dialog = settings.Settings(self.ui, self.home, "audio")
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.show()
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.reject)
            tool = str(self.home/"audio"/"ffmpeg.exe")
            digest = "d"*64
            def reject(box):
                self.assertEqual(box.defaultButton(), box.button(settings.QMessageBox.No))
                self.assertEqual(box.informativeText(),tool)
                self.assertIn(digest,box.detailedText())
                self.assertNotIn(digest,box.informativeText())
                return settings.QMessageBox.No
            with patch.object(settings.QMessageBox,"exec",reject):
                dialog._decoder_identified(0,(tool,digest,""))
                self.assertFalse(dialog.decoder_path)
            with patch.object(settings.QMessageBox,"exec",return_value=settings.QMessageBox.Yes) as accepted:
                dialog._decoder_identified(0,(tool,digest,""))
                self.assertFalse(self.ui.prefs.value("engineDecoderDigest",""))
                self.assertIn(tool,dialog.decoder_text.toolTip())
                self.assertEqual(dialog.decoder_text.text(),"ffmpeg.exe")
                dialog.commit()
                self.assertEqual(self.ui.prefs.value("engineDecoderDigest"),digest)
                dialog.decoder_clear.click()
                dialog._decoder_identified(0,(tool,digest,""))
                self.assertFalse(dialog.decoder_path)
                self.assertEqual(accepted.call_count,1)
                dialog.commit()
                self.assertFalse(self.ui.prefs.value("engineDecoderDigest"))

    def test_audio_draft_controls_preview_only_and_preserves_a_disconnected_device(self):
        ui = self.ui
        with patch.object(player, "preview_devices", return_value={"stable": (3, "Monitor")}):
            dialog = settings.Settings(ui, self.home, "audio")
            dialog.device.setCurrentIndex(1)
            dialog.volume.setValue(21)
            dialog.response.setValue(140)
            dialog.interior.setChecked(True)
            dialog.commit()
        with patch.object(player, "preview_devices", return_value={}):
            dialog = settings.Settings(ui, self.home, "audio")
            self.assertEqual(dialog.device.currentData(), "stable")
            self.assertTrue(dialog.missing_device)
            dialog.commit()
        from engine_sound.settings import automatic
        raw = automatic({"cylinders": 6})
        before = deepcopy(raw)
        dlg = EngineDialog(ui, "example", raw, {})
        settings_used = dlg.controls()
        self.assertEqual((settings_used.device, settings_used.gain, settings_used.response,
                          settings_used.interior), ("stable", .21, 1.4, True))
        dlg.reject()
        self.assertEqual(raw, before)
        self.assertIsNone(ui.p)


class AudioRouting(unittest.TestCase):
    def test_winmm_reenumerates_and_never_silently_substitutes_an_ambiguous_output(self):
        winmm = Mock()
        labels = ["First", "Second"]
        def describe(index, caps, size):
            caps._obj.name = labels[index]
            return 0
        winmm.waveOutGetNumDevs.side_effect = lambda: len(labels)
        winmm.waveOutGetDevCapsW.side_effect = describe
        winmm.waveOutOpen.return_value = 0
        key = next(iter(player.preview_devices(winmm)))
        labels.reverse()
        with patch.object(player.c, "WinDLL", create=True, return_value=winmm):
            out = player.Output(most=0, preview_device=key)
            self.assertEqual(winmm.waveOutOpen.call_args.args[1], 1)
            out.close()
            labels.append("First")
            with self.assertRaises(OSError):
                player.Output(most=0, preview_device=key)
            winmm.waveOutOpen.assert_called_once()
            player.Output(most=0).close()
            self.assertEqual(winmm.waveOutOpen.call_args.args[1], -1)

    def test_preview_response_changes_only_audition_rpm(self):
        def step(rate):
            controls = audition.Controls(4000, 1, .2, device="test", response=rate)
            live = audition.Audition("example", {}, controls)
            cfg = {"engine": {"idle_rpm": 750, "redline_rpm": 7000}}
            with patch.object(audition, "draft", return_value=cfg), patch.object(audition, "check"), \
                    patch.object(audition, "Output") as output, patch.object(audition, "Engine") as engine:
                output.return_value.write.side_effect = lambda samples: live.stop_event.set()
                engine.return_value.step.return_value = np.zeros(2)
                live._play()
                output.assert_called_once_with(preview_device="test")
                output.return_value.close.assert_called_once()
                self.assertIsNone(live.error)
                return live.rpm
        self.assertGreater(step(1.5), step(.5))
