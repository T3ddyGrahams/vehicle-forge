"""Offline checks for concise task labels and complete local diagnostics."""
import codecs
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QMessageBox, QPlainTextEdit,
                               QProgressBar, QWidget)

from activity import Activity
from build_console import BuildConsole


class TaskWindow(QWidget, BuildConsole):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_DontShowOnScreen)
        self.log = QPlainTextEdit(self)
        self.activity = Activity(self)
        self.panel = self.output_panel()
        self.panel.setParent(self)
        self.progress = QProgressBar(self)
        self.timer = Mock()
        self.action = "install"
        self.steps = 0
        self.total = None
        self.cancelled = False


class BuildFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ui = TaskWindow()
        self.addCleanup(self.ui.deleteLater)

    def test_activity_failure_summary_and_local_details(self):
        strip = self.ui.activity
        raw = r"ValueError: Unknown file D:\Local\work\packs.rpf with ABI v1"
        strip.failed("Could not import vehicle", ValueError(raw), Mock())
        self.assertIn("import vehicle", strip.label.text())
        self.assertNotIn("Local", strip.label.toolTip())
        self.assertNotIn("ABI", strip.label.text())
        self.assertIn(raw, strip.details)
        self.assertIn(raw, self.ui.log.toPlainText())
        self.assertFalse(strip.retry.isHidden())
        self.assertFalse(strip.more.isHidden())
        self.assertFalse(strip.expiry.isActive())
        strip.report("SHA-256 mismatch " + "f"*64, error=True)
        self.assertIn("verification failed", strip.label.text())
        self.assertIn("f"*64, strip.details)

    def test_stage_names_keep_diagnostics_and_install_boundary(self):
        w = self.ui
        w.activity.report("Compiling…", busy=True, cancel=Mock())
        w.activity.progress("Checking materials", 2, 8)
        self.assertEqual(w.activity.meter.value(), 2)
        self.assertEqual(w.activity.count.text(), "2 of 8")
        w.output_line("@@stage Native Compatibility Preflight")
        self.assertIn("Checking game compatibility", w.activity.label.text())
        self.assertIn("Native Compatibility Preflight", w.log.toPlainText())
        self.assertTrue(w.activity.count.isHidden())
        self.assertFalse(w.activity.cancel.isHidden())
        w.cancel_button.setEnabled(True)
        w.output_line("@@stage Installation")
        self.assertTrue(w.activity.cancel.isHidden())
        self.assertFalse(w.cancel_button.isEnabled())
        w.action = "remove"
        w.output_line("@@stage Uninstalling internal_id")
        self.assertNotIn("internal_id", w.activity.label.text())
        self.assertIn("internal_id", w.log.toPlainText())

    def test_success_reports_only_observed_readiness_without_dialog(self):
        w = self.ui
        w.p = {}
        w.snapshot = "stale"
        w.stack = Mock()
        w.stack.currentIndex.return_value = 1
        w.refresh = Mock()
        w._scratch = None
        w.started = time.monotonic()
        with tempfile.TemporaryDirectory() as root:
            w.work = Path(root)
            w.output = w.work/"build.log"
            for receipt, hint in (
                    ("Local library only. Connect a runner before playing.", "Set up a runner"),
                    ("Installed vehicles verified. Original VISE cannot start this profile.", "compatible runner"),
                    ("Installed vehicles verified. Ready to launch.", "Ready to launch"),
                    ("Package validation", "Vehicle installed")):
                with self.subTest(receipt=receipt):
                    w.log.clear()
                    w.output.write_text(receipt+"\n", encoding="utf-8")
                    w.proc = Mock(stdin=None)
                    w.proc.poll.return_value = 0
                    w.offset, w.play_note, w.pending_lines, w.partial = 0, "", [], ""
                    w.decoder = codecs.getincrementaldecoder("utf8")("replace")
                    with patch("build_storage.keep_latest_log",return_value=w.output), patch.object(QMessageBox, "exec") as dialog:
                        w.poll()
                        dialog.assert_not_called()
                    label = w.activity.label.text()
                    self.assertIn(hint, label)
                    self.assertEqual("Ready to launch" in label, "Ready to launch" in receipt)
                    self.assertIn(receipt, w.activity.details)
                    self.assertIn("Succeeded", w.activity.details)
                    self.assertTrue(w.activity.expiry.isActive())

    def test_replacement_retains_warning_and_defaults_to_cancel(self):
        w = self.ui
        report = dict(operation="Update", differentProject=True, errors=[], warnings=["Review the new paint."],
                      notes=["Runner profile: Street", "internal_id · Grand Tourer · 1.2 · 0123456789abcdef",
                             "Startup metadata · test only"])
        w.proc = Mock()

        def check(box):
            self.assertEqual(box.defaultButton(), box.button(QMessageBox.Cancel))
            self.assertIn("Replace", box.text())
            visible = box.informativeText()
            self.assertIn("another project", visible)
            self.assertIn("Grand Tourer", visible)
            self.assertIn("Street", visible)
            self.assertIn(report["warnings"][0], visible)
            self.assertNotIn("internal_id", visible)
            self.assertNotIn("Startup metadata", visible)
            for note in report["notes"]:
                self.assertIn(note, box.detailedText())
            return QMessageBox.Cancel

        with patch("build_console.load",return_value=report), patch.object(QMessageBox, "exec", new=check):
            w.review_install(Path("preflight.json"))
        w.proc.stdin.write.assert_called_once_with(b"cancel\n")
        self.assertTrue(w.cancelled)
