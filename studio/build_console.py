"""Studio's shared asynchronous build console."""
import codecs
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)
from project import workspace_paths, HOME, save, load, package_storage
from vehicle_runtime import platform_support

TITLES = {"requirements":"Build readiness", "copy":"Install existing package", "validate":"Validation", "compile":"Compile", "install":"Compile + install",
          "remove":"Uninstall", "stage":"Startup build", "launch":"Build + launch"}
COLORS = {"info":"#b9ccdf", "success":"#67dba2", "warning":"#ffc66b", "error":"#ff8585"}


def start_worker(command, **kwargs):
    # A dedicated POSIX session lets Cancel stop the worker and its encoder together.
    return subprocess.Popen(command, start_new_session=not platform_support.IS_WINDOWS,
                            creationflags=platform_support.no_window_flags(), **kwargs)


class BuildConsole:
    def output_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(5, 3, 5, 3)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.stage_label = QLabel("Ready")
        self.stage_label.setWordWrap(True)
        self.stage_label.setMinimumWidth(94)
        self.elapsed = QLabel("00:00")
        self.overall = QProgressBar()
        self.overall.setFixedWidth(140)
        self.overall.setValue(0)
        self.overall.setFormat("Idle")
        self.pause = QCheckBox("Pause scroll")
        self.pause.toggled.connect(lambda paused: None if paused else self.follow())
        row.addWidget(self.stage_label, 1)
        for widget in (self.overall, self.elapsed, self.pause):
            row.addWidget(widget)
        for title, action in [("Copy", lambda: QApplication.clipboard().setText(self.log.toPlainText())),
                              ("Clear", self.log.clear), ("Export", self.export_log),
                              ("Cancel", self.cancel_job)]:
            button = QPushButton(title)
            button.clicked.connect(action)
            row.addWidget(button)
        self.cancel_button = button
        button.setEnabled(False)
        layout.addWidget(self.log)
        return panel

    def export_log(self):
        name = QFileDialog.getSaveFileName(self, "Export build output", str(workspace_paths.location(HOME)/"build.log"),
                                           "Log files (*.log *.txt)")[0]
        if name:
            Path(name).write_text(self.log.toPlainText(), encoding="utf8")

    def follow(self):
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def say(self, text, level="info"):
        bar = self.log.verticalScrollBar()
        position = bar.value()
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.End)
        if not self.log.document().isEmpty():
            cursor.insertBlock()
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(COLORS[level]))
        cursor.insertText(time.strftime("[%H:%M:%S] ") + level.upper() + "  " + str(text), fmt)
        if self.pause.isChecked():
            bar.setValue(position)
        else:
            self.follow()

    def build(self, install):
        self.start_job("install" if install else "compile")

    def validate_async(self):
        self.start_job("validate")

    def start_job(self, action, data=None):
        if action in platform_support.RUNNER_JOBS and not platform_support.IS_WINDOWS:
            QMessageBox.information(self, "Offline mode",
                                    "Runner jobs require Windows. Use Compile to build a package offline.")
            return
        if action in ("install","launch") and not self.proc:
            from vehicle_runtime import runners
            try:
                runners.require(self.runner_key)
                info=runners.inspect(self.runner_key,display=True)
                conflict=runners.target_conflict(self.runner_key,info)
                if conflict:
                    raise ValueError(conflict)
            except (OSError,ValueError,KeyError) as exc:
                if QMessageBox.question(self,"Runner setup",
                        str(exc)+"\n\nOpen Runner setup to prepare the game environment or resolve prerequisites?",
                        QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
                    self.runner_dialog()
                    try:
                        runners.require(self.runner_key)
                        if runners.target_conflict(self.runner_key,runners.inspect(self.runner_key,display=True)):
                            return
                    except (OSError,ValueError,KeyError):
                        return
                else:
                    return
        self.console.show()
        self.console.setCurrentIndex(0)
        if self.proc:
            raise ValueError("A job is already running")
        if action in ("compile", "install", "validate", "requirements"):
            self.sync()
            data = self.p
        self.last_error = ""
        if action=="requirements":
            self.ready_snapshot=None
            self.requirements.setText("Checking project and compiler inputs…")
        self.snapshot = json.dumps(data, sort_keys=True)
        try:
            if action in ("compile","install"):
                root=package_storage.builds(HOME,write=True)
            else:
                root=workspace_paths.root(HOME)/"Jobs"
                root.mkdir(exist_ok=True)
            self.work = Path(tempfile.mkdtemp(dir=root))
        except (OSError,ValueError) as exc:
            self.say(str(exc),"error")
            QMessageBox.warning(self,"Build directory",str(exc))
            return
        save(self.work/"job.json", dict(action=action, data=data, runner=self.runner_key))
        self.output = self.work/"build.log"
        self.action = action
        self.started = time.monotonic()
        self.cancelled = False
        self.partial = ""
        self.pending_lines = []
        self.decoder = codecs.getincrementaldecoder("utf8")("replace")
        self.offset = self.steps = 0
        self.total = {"compile":12, "install":13}.get(action)
        self.overall.setFormat("")
        self.say(TITLES[action] + " started  /  " + str(self.work))
        args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("main.py").resolve())]
        try:
            with self.output.open("ab", buffering=0) as log:
                self.proc = start_worker([sys.executable, *args, "--worker", str(self.work)],
                    stdin=subprocess.PIPE if action in ("install","copy") else subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT,
                    env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8"))
        except OSError as exc:
            self.overall.setValue(0)
            self.say("Worker failed to start: " + str(exc), "error")
            self.stage_label.setText("Start failed")
            return
        self.stage_label.setObjectName("")
        self.stage_label.style().polish(self.stage_label)
        self.stage_label.setText("Starting " + TITLES[action])
        self.elapsed.setText("00:00")
        self.cancel_button.setEnabled(action in ("compile","install","validate","requirements"))
        self.progress.show()
        self.set_steps(0)
        self.timer.start(60)

    def set_steps(self, done):
        for bar in (self.overall, self.progress):
            bar.setRange(0, self.total or 0)
            bar.setValue(done)
            bar.setFormat("%v / %m stages" if self.total else "")

    def cancel_job(self):
        if not self.proc or self.proc.poll() is not None:
            return
        self.cancel_button.setEnabled(False)
        try:
            (self.work/"commit").touch(exist_ok=False)
        except FileExistsError:
            self.say("Installation is committing. Waiting for completion.", "warning")
            return
        try:
            if platform_support.IS_WINDOWS:
                self.proc.terminate()
            else:
                os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError as exc:
            self.say("Cancellation failed: " + str(exc), "error")
            self.cancel_button.setEnabled(True)
            return
        self.cancelled = True
        self.say("Cancelling build and child processes…", "warning")

    def output_line(self, line):
        if line.startswith("Error:"):
            self.last_error = line[6:].strip()
        if line.startswith("@@stage "):
            self.set_steps(self.steps)
            self.steps += 1
            line = line[8:]
            self.stage_label.setText(line)
            if line == "Installation":
                self.cancel_button.setEnabled(False)
        level = "info"
        if re.search(r"error\b|exception\b|traceback|failed|fatal", line, re.I):
            level = "error"
        elif re.search("warning|unavailable", line, re.I):
            level = "warning"
        self.say(line, level)

    def drain_lines(self):
        # Bound work per UI tick even when a tool writes thousands of lines.
        for line in self.pending_lines[:120]:
            if line:
                self.output_line(line)
        del self.pending_lines[:120]

    def review_install(self, path):
        report = load(path)
        blocked = bool(report["errors"])
        parts = ["Package preflight · "+report["operation"], *report["notes"]]
        for field,title in (("errors","Blocking conflicts"),("warnings","Warnings")):
            if report[field]:
                parts.extend(["",title,*report[field]])
        box = QMessageBox(self)
        box.setWindowTitle("Package preflight")
        box.setTextFormat(Qt.PlainText)
        if len(parts)>14:
            box.setText("\n".join(parts[:12])+"\nSee details for the full report.")
            box.setDetailedText("\n".join(parts))
        else:
            box.setText("\n".join(parts))
        if blocked:
            box.setIcon(QMessageBox.Warning)
            box.setStandardButtons(QMessageBox.Ok)
        else:
            box.setInformativeText("Apply this change to the selected library? Startup will need rebuilding.")
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            box.setDefaultButton(QMessageBox.Cancel)
        link = None
        if not blocked and report.get("launcherLink"):
            link = QCheckBox("Link VODKA Play to this profile (backs up the current runner path)")
            link.setChecked(True)
            box.setCheckBox(link)
            box.setInformativeText("Close the VODKA launcher before installing. Its Play button can use this profile with Studio closed.")
        self.timer.stop()
        try:
            accept = box.exec()==QMessageBox.Yes and not blocked
            if not accept and not blocked:
                self.cancelled = True
            command = b"install-link\n" if link and link.isChecked() else b"install\n"
            self.proc.stdin.write(command if accept else b"cancel\n")
            self.proc.stdin.close()
        except (BrokenPipeError,OSError) as exc:
            self.say("Installer stopped: "+str(exc),"error")
        finally:
            self.timer.start(60)

    def poll(self):
        if self.proc.poll() is None and self.proc.stdin and not self.proc.stdin.closed and (self.work/"preflight.json").is_file():
            self.review_install(self.work/"preflight.json")
        seconds = int(time.monotonic() - self.started)
        self.elapsed.setText("%02d:%02d" % divmod(seconds, 60))
        if self.pending_lines:
            self.drain_lines()
            return
        code = self.proc.poll()
        with self.output.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read(32768)
            self.offset = stream.tell()
        end = code is not None and len(chunk) < 32768
        text = self.partial + self.decoder.decode(chunk, final=end)
        lines = re.split(r"\r\n?|\n", text)
        self.partial = lines.pop()
        if end and self.partial:
            lines.append(self.partial)
        self.pending_lines = lines
        self.drain_lines()
        if self.pending_lines or not end:
            return
        self.timer.stop()
        self.progress.hide()
        self.proc = None
        self.cancel_button.setEnabled(False)
        status, level = ("Cancelled", "warning") if self.cancelled else (
            ("Failed (exit %s)" % code, "error") if code else ("Succeeded", "success"))
        if not self.total:
            self.total = 1
        self.set_steps(self.total if level == "success" else max(0, self.steps-1))
        summary = TITLES[self.action] + " · " + status
        self.stage_label.setText(summary)
        self.stage_label.setObjectName(level)
        self.stage_label.style().polish(self.stage_label)
        if self.action=="requirements":
            self.requirements.setText("Ready to compile this revision." if level=="success"
                                      else self.last_error or summary)
            if level=="success":
                self.ready_snapshot=self.snapshot
        if self.stack.currentIndex()==1:
            if level=="error":
                QMessageBox.warning(self,summary,self.log.toPlainText()[-900:])
            else:
                self.statusBar().showMessage(summary,6000)
            self.refresh()
        self.say(summary + " in " + self.elapsed.text(), level)
        if self.action in ("validate","compile","install") and self.snapshot == json.dumps(self.p, sort_keys=True):
            self.validation_log.setPlainText(summary + "\n" + str(self.output))
            if level=="success":
                source_only=self.action=="validate"
                self.validation="Source checked" if source_only else "Structure checked"
                self.validation_log.appendPlainText("Source only. Compile to check native resources." if source_only else
                    "Structure checked · Experimental · Driving and gameplay have not been verified by this build.")
            else:
                self.validation=status
            self.clean_state = self.snapshot
            self.update_status()
        if self.action=="requirements" and self.snapshot!=json.dumps(self.p,sort_keys=True):
            self.requirements.setText("Project changed. Check prerequisites again.")
        if self.stack.currentIndex()!=1 and self.action in ("compile", "install", "copy", "remove", "stage", "launch"):
            self.refresh()
