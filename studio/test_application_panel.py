"""UI and privacy boundaries. No telemetry or production profile is used."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QPlainTextEdit

import application_panel as panel
import studio_settings
import support_report
import test_desktop_ux as fixtures
from vehicle_runtime import app_release


class PrivateReport(unittest.TestCase):
    def test_path_words_cannot_override_the_reported_operation(self):
        for path in ("/home/runner/work/import/car.glb", r"C:\Users\RUNNER~1\Temp\car.glb"):
            self.assertEqual(list(support_report.events("compilation failed "+path)),
                             ["compilation operation failed"])

    def test_strict_projection(self):
        secrets = [r"C:\Users\Some Person\José\car.glb", "192.168.10.1", "Personal_车.ytd",
                   r"\\My-NAS\username", "someperson@example.test", "abcDEF.token9", "UNIT-21",
                   "https://private.example/path?q=key", "secret123", "%HOMEPATH%", "host.local"]
        try:
            raise OSError("missing texture "+str(secrets))
        except OSError as cause:
            failure = RuntimeError("installation failed " + str(secrets))
            failure.__cause__ = cause
        nested = {"profile":secrets,"signed":dict(user=secrets, extra=[failure]),"token":"secret123"}
        host = dict(name="VODKA "+str(secrets),version=secrets[1],dependency_status="missing",
                    compatibility="Experimental",native_bound=True,error=failure)
        text = support_report.summarize(host, ["shader error "+str(secrets), nested],
                                        [dict(severity="Warning",report=nested), nested])
        data = json.loads(text)
        for word in secrets:
            self.assertNotIn(word, text)
            self.assertNotIn(word, support_report.text_report(data))
        self.assertIn("shader error", data["recentEvents"])
        self.assertIn("installation operation failed",data["recentEvents"])
        self.assertIn("texture missing",data["recentEvents"])
        self.assertEqual(data["runner"],"VODKA")
        self.assertEqual(data["issues"][0],"Warning")
        with tempfile.TemporaryDirectory() as d:
            for suffix in (".json",".txt"):
                p=Path(d)/("report"+suffix)
                support_report.save_report(p,data)
                self.assertIn(app_release.VERSION,p.read_text("utf8"))
                self.assertRaises(FileExistsError,support_report.save_report,p,data)


class StudioPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.DesktopTests.setUp(self)
        self.ui.backup.stop()
        self.ui.resize(1366,768)
        self.ui.show()
        self.addCleanup(self.ui.hide)
        self.app.processEvents()

    def test_distribution_name_waits_for_signature_check(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(panel, "ROOT", Path(folder)):
            self.assertEqual(panel.initial_version(), app_release.VERSION+" · Development")
            (Path(folder)/app_release.INDEX).write_text("{}", encoding="utf-8")
            self.assertEqual(panel.initial_version(), app_release.VERSION+" · Verifying…")

    def test_version_settings_and_help(self):
        ui=self.ui
        self.assertIn(app_release.VERSION,ui.landing.version.text())
        help_labels=[a.text() for a in ui.menus["Help"].actions()]
        for label in ("Export Diagnostic Report","Check for Updates","About Vehicle Forge","Report a Bug"):
            self.assertIn(label,help_labels)
        prefs=studio_settings.Settings(ui,self.root)
        self.addCleanup(prefs.deleteLater)
        self.assertEqual(prefs.channel.currentData(),"Preview")
        self.assertFalse(prefs.startup_updates.isChecked())
        prefs.channel.setCurrentIndex(0)
        prefs.startup_updates.setChecked(True)
        prefs.commit()
        self.assertEqual(panel.channel(ui),"Stable")
        self.assertTrue(panel.auto_check(ui))
        self.assertTrue(any(c.text()=="Uninstall Vehicle Forge" for c in prefs.findChildren(QPushButton)))

    def test_sidebar_startup_offer_opens_existing_updater_once(self):
        from design import icon, COLORS, ICON
        from types import SimpleNamespace
        ui = self.ui
        button = ui.landing.update_button
        ui.prefs.setValue("updates/startup", True)
        ui.prefs.setValue("updates/channel", "Preview")
        release = dict(tag="v0.1.0-beta.2", date="2026-12-30", size=1048576, notes="Release notes")
        calls = []
        def schedule(owner, work, done, failed):
            calls.append((work, done, failed))
        with patch.object(panel, "os", SimpleNamespace(name="nt", environ={})), patch.object(panel, "run_task", schedule), \
             patch.object(panel, "ROOT", self.root):
            panel.startup(ui)
        self.assertEqual(len(calls), 1)
        self.assertEqual(button.text(), "Checking for Updates...")
        self.assertFalse(button.isEnabled())
        work, done, _ = calls[0]
        with patch.object(app_release, "check", return_value=release) as get:
            done(work(None))
            get.assert_called_once_with("Preview", True)
        self.assertEqual(button.text(), "New Update Available")
        self.assertTrue(button.isEnabled())
        self.assertEqual(button.objectName(), "primary")
        self.assertEqual(button.icon().cacheKey(), icon("import", COLORS["dark"], ICON).cacheKey())
        self.assertEqual(ui.landing.findChildren(QPushButton).count(button), 1)
        self.assertNotIn(button, ui.landing.toolbar.findChildren(QPushButton))
        opened = []
        def inspect(dialog):
            opened.append(dialog.info)
            self.assertEqual(dialog.notes.toPlainText(), "Release notes")
            self.assertIn(release["tag"], dialog.release.text())
            self.assertEqual(dialog.primary.text(), "Download && Install")
            dialog.reject()
        with patch.object(QDialog, "exec", inspect), patch.object(panel.QTimer, "singleShot") as check, \
             patch.object(panel.app_update, "install") as install:
            button.click()
            check.assert_not_called()
            install.assert_not_called()
        self.assertEqual(opened, [release])
        self.assertEqual(button.text(), "New Update Available")
        d = panel.UpdateDialog(ui)
        self.addCleanup(d.deleteLater)
        d.migration = False
        with patch.object(d, "finish"):
            d.installed(panel.ROOT)
        self.assertEqual(button.text(), "Check for Updates")
        self.assertEqual(button.objectName(), "ghost")
        self.assertEqual(button.icon().cacheKey(), icon("reset", COLORS["ink"], ICON).cacheKey())
        self.assertIsNone(ui.landing.update_info)

    def test_sidebar_manual_result_wins_and_channel_clears(self):
        ui = self.ui
        ui.prefs.setValue("updates/channel", "Preview")
        button = ui.landing.update_button
        data = dict(tag="v0.1.0-alpha.10",date="today",size=1024,notes="example")
        tasks = []
        with patch.object(panel, "run_task", lambda *args: tasks.append(args)):
            panel.check_releases(ui)
            d = panel.UpdateDialog(ui)
            self.addCleanup(d.deleteLater)
            with patch.object(panel.sys, "platform", "win32"):
                d.act()
        self.assertEqual(button.text(), "Checking for Updates...")
        self.assertEqual(len(tasks), 2)
        _, work, done, _ = tasks[-1]
        with patch.object(app_release, "check", return_value=data) as get:
            done(work(None))
            get.assert_called_once_with("Preview")
        tasks[0][2](None)
        self.assertEqual(ui.landing.update_info, data)
        self.assertEqual(d.info, data)
        prefs = studio_settings.Settings(ui, self.root)
        self.addCleanup(prefs.deleteLater)
        prefs.channel.setCurrentIndex(0)
        prefs.commit()
        self.assertEqual(button.text(), "Check for Updates")
        self.assertIsNone(ui.landing.update_info)
        for response in (None, data, {"tag":"bad"}, dict(data, tag=app_release.VERSION), OSError("offline")):
            with patch.object(panel, "run_task", lambda *args: tasks.append(args)):
                panel.check_releases(ui)
            tasks[-1][3 if isinstance(response, Exception) else 2](response)
            self.assertTrue(button.isEnabled())
            self.assertEqual(button.text(), "Check for Updates")
            self.assertIsNone(ui.landing.update_info)
        with patch.object(panel, "run_task", lambda *args: tasks.append(args)):
            panel.check_releases(ui)
        tasks[-1][2](dict(data, tag="v0.1.0"))
        self.assertEqual(button.text(), "New Update Available")

    def test_sidebar_startup_opt_out(self):
        self.ui.prefs.setValue("updates/startup", False)
        with patch.object(panel, "ROOT", self.root), patch.object(panel, "run_task") as task:
            panel.startup(self.ui)
            task.assert_not_called()
        self.assertEqual(self.ui.landing.update_button.text(), "Check for Updates")

    def test_report_preview_and_cancel(self):
        captured=[]
        def inspect(d):
            d.setAttribute(Qt.WA_DontShowOnScreen)
            captured.append(d)
            buttons={b.text():b for b in d.findChildren(QPushButton)}
            self.assertIn("Export Diagnostic Report",buttons)
            self.assertIn("Copy Diagnostic Summary",buttons)
            text=d.findChild(QPlainTextEdit).toPlainText()
            self.assertIn("Vehicle Forge Studio",text)
            self.assertNotIn("sensitive",text)
            self.assertNotIn(str(self.root),text)
            d.reject()
        def execute(owner,work,done,fail):
            done(work(None))
        self.ui.log.setPlainText("compilation failed "+str(self.root)+"/sensitive.obj")
        with patch.object(QDialog,"exec",inspect),patch.object(panel,"run_task",execute), \
             patch("support_report.hardware",return_value={}),patch("vehicle_runtime.runners.inspect",return_value={}):
            support_report.preview(self.ui)
        self.assertEqual(len(captured),1)

    def test_export_through_report_button(self):
        with tempfile.TemporaryDirectory() as d:
            output = Path(d)/"report.json"
            self.ui.log.setPlainText("compilation failed "+d+"/confidential.glb")
            def inspect(dialog):
                self.assertIn("compilation operation failed", dialog.findChild(QPlainTextEdit).toPlainText())
                next(b for b in dialog.findChildren(QPushButton) if b.text()=="Export Diagnostic Report").click()
            with patch.object(QDialog, "exec", inspect), patch("support_report.hardware", return_value={}), \
                 patch.object(panel, "run_task", lambda owner, job, done, failed: done(job(None))), \
                 patch("vehicle_runtime.runners.inspect", return_value={}), \
                 patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(output), "JSON (*.json)")):
                support_report.preview(self.ui)
            text = output.read_text("utf8")
            self.assertNotIn("confidential", text)
            self.assertNotIn(d, json.dumps(json.loads(text), ensure_ascii=False))
            self.assertIn("compilation operation failed", json.loads(text)["recentEvents"])

    def test_offline_retry_and_download_action(self):
        d=panel.UpdateDialog(self.ui)
        self.addCleanup(d.deleteLater)
        d.failed(OSError("offline"))
        self.assertEqual(d.primary.text(),"Retry")
        d.offer(dict(tag=app_release.VERSION,size=4096,notes="example",date="yesterday"))
        self.assertIn("up to date", d.status.text())
        candidate=dict(tag="v0.1.0-alpha.10",date="today",size=1024,notes="example")
        d.offer(candidate)
        self.assertEqual(d.info,candidate)
        self.assertIn("Download",d.primary.text())
        self.assertEqual(d.notes.toPlainText(),"example")
        with patch.object(panel,"guard",return_value=False),patch.object(panel,"run_task") as task:
            d.primary.click()
            task.assert_not_called()
