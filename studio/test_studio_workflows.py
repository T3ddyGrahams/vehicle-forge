"""UI routing, project discovery and small-window regressions with local fixtures."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit

import main
from gta5_import import select_vehicle
from import_dialog import auto_import
from studio_library import describe, project_paths


class StudioWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_keeps_file_diagnostics_out_of_the_status(self):
        import io
        from contextlib import redirect_stdout
        from build_worker import report_failure
        from build_console import BuildConsole
        for error, clue in ((PermissionError(13, "Denied", "private.glb"), "permissions"),
                            (FileNotFoundError(2, "Missing", "private.glb"), "reconnect")):
            stream = io.StringIO()
            with redirect_stdout(stream):
                report_failure(error)
            ui = Mock(action="compile")
            ui.log.toPlainText.return_value = stream.getvalue()
            for line in stream.getvalue().splitlines():
                BuildConsole.output_line(ui, line)
            BuildConsole.report_build_error(ui, ui.last_error)
            message = ui.activity.report.call_args
            self.assertIn(clue, message.args[0])
            self.assertNotIn("private.glb", message.args[0])
            self.assertIn("private.glb", message.kwargs["details"])
            self.assertEqual(message.kwargs["action"], "Compile again")
            message.kwargs["recovery"]()
            ui.build.assert_called_once_with(False)

    def test_file_retry_does_not_repeat_a_library_operation(self):
        from build_console import BuildConsole
        for action in ("install", "copy", "remove", "restore", "launch"):
            ui = Mock(action=action)
            BuildConsole.report_build_error(ui, "File access blocked.")
            retry = ui.activity.report.call_args.kwargs["recovery"]
            self.assertEqual(retry, ui.runner_dialog if action == "launch" else None)
        ui = Mock(action="install")
        BuildConsole.report_build_error(ui, "Library saved. Game startup needs attention.")
        ui.activity.report.call_args.kwargs["recovery"]()
        ui.start_job.assert_called_once_with("stage")

    def test_removal_keeps_identity_separate_from_display_name(self):
        from workspace import installed_item, confirm_removal
        from PySide6.QtWidgets import QMessageBox
        from types import SimpleNamespace
        identity = dict(name="Red <GT> Coupe", manufacturer="Forge", version="1.0.0")
        a, b = [installed_item(dict(identity=identity, modelId=key), "Installed")
                for key in ("first_model", "other_model")]
        self.assertEqual(a.text(), b.text())
        self.assertIn("Forge Red <GT> Coupe", a.text())
        shown = []
        def answer(role):
            dialog = self.app.activeModalWidget()
            shown.append((dialog.text(), dialog.informativeText(), dialog.textFormat(),
                          dialog.standardButton(dialog.defaultButton())))
            next(button for button in dialog.buttons() if dialog.buttonRole(button) == role).click()
        for role, expected in ((QMessageBox.RejectRole, False), (QMessageBox.DestructiveRole, True)):
            QTimer.singleShot(0, lambda selected=role: answer(selected))
            self.assertEqual(confirm_removal(None, b), expected)
        for text, info, fmt, default in shown:
            self.assertIn("Forge Red <GT> Coupe", text)
            self.assertIn("other_model", info)
            self.assertEqual((fmt, default), (Qt.PlainText, QMessageBox.Cancel))
        b.setText("renamed row")
        ui = SimpleNamespace(installed=Mock(), proc=None, start_job=Mock(), runner_available=lambda: True,
                             package_library=lambda: Path("store"))
        ui.installed.currentItem.return_value = b
        self.assertEqual(main.Studio.package_root(ui), Path("store/other_model"))
        with patch("main.confirm_removal", side_effect=[False, True]):
            main.Studio.uninstall(ui)
            ui.start_job.assert_not_called()
            main.Studio.uninstall(ui)
            ui.start_job.assert_called_once_with("remove", "other_model")
    def test_posix_toolbar_icons_do_not_need_windows_fonts(self):
        from PySide6.QtGui import QFont
        from workspace import icon, GLYPHS
        with patch("vehicle_runtime.platform_support.IS_WINDOWS", False), \
                patch("design.QFont", wraps=QFont) as font:
            for code in (*GLYPHS, 0xe710, 0xe8e5, 0xe74e, 0xe7a7, 0xe7a6, 0xe70d):
                with self.subTest(code=code):
                    self.assertFalse(icon(code).pixmap(19, 19).isNull())
            font.assert_not_called()

    def test_posix_runner_actions_stop_before_changes(self):
        with tempfile.TemporaryDirectory() as temp, patch("main._verify_offline", True), \
                patch("workspace.HOME", Path(temp)), patch("studio_library.HOME", Path(temp)), \
                patch("vehicle_runtime.platform_support.IS_WINDOWS", False):
            ui = main.Studio()
            self.addCleanup(ui.deleteLater)
            with patch("workspace.QMessageBox.information") as notice, \
                    patch("runner_setup.RunnerSetup") as setup, patch("workspace.save") as save, \
                    patch("workspace.runners.inspect") as inspect, patch.object(ui, "start_job") as start, \
                    patch.object(ui, "sync") as sync:
                ui.p = {"model": "unsaved"}
                self.assertFalse(ui.runner_dialog())
                ui.launch_game()
                ui.stage(False)
                ui.stage(True)
                self.assertEqual(notice.call_count, 4)
                self.assertTrue(all("Windows" in call.args[2] for call in notice.call_args_list))
                for action in (setup, save, inspect, start, sync):
                    action.assert_not_called()

    def test_missing_desktop_opener_reports_the_failure(self):
        from studio_library import StudioLibrary
        from workspace import Workspace
        with tempfile.TemporaryDirectory() as folder, \
                patch("workspace.open_path", side_effect=ValueError("xdg-open unavailable")) as opener, \
                patch("studio_library.open_path", opener), patch("workspace.QMessageBox.warning") as warning:
            ui = Mock()
            ui.package_root.return_value = Path(folder)
            ui.list.currentItem.return_value.data.return_value = (
                None, "model", None, Path(folder)/"car.vehicle", None, False)
            Workspace.import_guide(ui)
            Workspace.open_package_directory(ui)
            StudioLibrary.show_files(ui)
            self.assertEqual(opener.call_count, 3)
            self.assertEqual(warning.call_count, 3)
            self.assertTrue(all("xdg-open" in call.args[2] for call in warning.call_args_list))

    def test_import_routes(self):
        ui = Mock()
        with patch("gta5_import.import_vehicle") as gta, patch("import_dialog.open_source") as glb, \
                patch("import_dialog.diagnostics") as review, tempfile.TemporaryDirectory() as folder:
            for path in (Path("a.zip"), Path("a.RAR"), Path("a.7z"), Path("dlc.rpf"), Path(folder)):
                auto_import(ui, path)
                gta.assert_called_with(ui, path)
            glb.assert_not_called()
            for source in ("a.GLB", "a.gltf"):
                auto_import(ui, source)
                glb.assert_called_with(ui, Path(source))
                review.assert_not_called()  # Optional from the Vehicle menu.
            self.assertEqual(gta.call_count, 5)

    def test_filtered_choice_preserves_full_path_and_edition(self):
        choices = [("one/a.yft","Legacy"),("two/a.yft","Enhanced")]
        def select():
            dlg = self.app.activeModalWidget()
            dlg.findChild(QLineEdit).setText("Enhanced")
            dlg.accept()
        QTimer.singleShot(0, select)
        self.assertEqual(select_vehicle(None, choices, {}), choices[1])

    def test_nested_imports_and_identity(self):
        with tempfile.TemporaryDirectory() as temp, patch("studio_library.HOME",Path(temp)):
            path = Path(temp)/"Projects"/"gta5-new"/"import.vehicle"
            path.parent.mkdir(parents=True)
            path.touch()
            self.assertEqual(list(project_paths([])), [path])
            self.assertEqual(list(project_paths([path])), [path])
        data = dict(name="import", model="roadster", source="vehicle.glb", gta5={})
        self.assertEqual(describe(data), ("roadster","GTA V"))
        data["gta5"]["edition"]="Enhanced"
        self.assertEqual(describe(data)[1], "GTA V Enhanced")
        del data["gta5"]
        self.assertEqual(describe(data)[1], "GLB")

    def test_editor_and_library(self):
        with tempfile.TemporaryDirectory() as temp, patch("main._verify_offline", True), \
                patch("workspace.HOME", Path(temp)), patch("studio_library.HOME", Path(temp)):
            ui = main.Studio()
            ui.setAttribute(Qt.WA_DontShowOnScreen)
            try:
                ui.resize(1024, 640)
                self.assertTrue(ui.tools.isHidden())
                source = Path(__file__).resolve().parents[1]/"examples/kiri86/kiri86.vehicle"
                self.assertTrue(ui.open(source))
                self.assertEqual(main.json.dumps(ui.p, sort_keys=True), ui.saved)
                ui.fields["author"].setText("Example")
                ui.home()
                ui.landing.query.setText("kiri_86_low_poly_model")
                self.assertEqual(ui.landing.list.topLevelItemCount(), 1)
                ui.landing.filter.setCurrentIndex(4)
                self.assertFalse(ui.landing.open.isEnabled())
                ui.landing.resume.click()
                self.assertFalse(ui.tools.isHidden())
                self.assertEqual(ui.fields["author"].text(), "Example")
                for index in range(ui.nav.count()):
                    ui.navigate(index)
                    self.assertGreaterEqual(ui.tabs.currentIndex(), 0)
                self.assertLessEqual(ui.minimumSizeHint().width(),1024)
            finally:
                ui.hide()
                ui.deleteLater()
