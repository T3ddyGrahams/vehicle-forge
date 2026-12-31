"""Studio's shared asynchronous build console."""
import codecs
import json
import os
from pathlib import Path
import re
import signal
import subprocess
from vehicle_runtime import platform_support
import sys
import tempfile
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)
from project import workspace_paths, HOME, save, load, package_storage
from activity import failure_text, shareable, status_text
from vehicle_runtime.studio_history import key_for

def start_worker(command, **kwargs):
    # A dedicated POSIX session lets Cancel stop the worker and its encoder together.
    return subprocess.Popen(command, start_new_session=not platform_support.IS_WINDOWS,
                            creationflags=platform_support.no_window_flags(), **kwargs)


TITLES = {"restore":"Install saved vehicle","requirements":"Build readiness", "copy":"Install existing package", "validate":"Validation", "compile":"Compile", "install":"Compile & Install",
          "remove":"Uninstall", "stage":"Startup build", "launch":"Build + launch"}
COLORS = {"info":"#b9ccdf", "success":"#67dba2", "warning":"#ffc66b", "error":"#ff8585"}


START = {
    "restore":"Restoring vehicle…", "requirements":"Checking build requirements…",
    "copy":"Preparing installation…", "validate":"Checking your model…",
    "compile":"Compiling vehicle…", "install":"Compiling vehicle…", "remove":"Removing vehicle…",
    "stage":"Checking game startup…", "launch":"Preparing game…",
}
STAGES = {
    "Native build prerequisites":"Checking build requirements…",
    "Project validation":"Checking your project…",
    "Source geometry and material analysis":"Checking the model and materials…",
    "Metadata generation":"Preparing vehicle settings…",
    "Native Compatibility Preflight":"Checking game compatibility…",
    "Package creation":"Creating vehicle package…",
    "Package validation":"Checking vehicle package…",
    "Verifying saved package":"Checking saved vehicle…",
    "Installation":"Installing vehicle…",
    "Preparing and checking game startup":"Preparing game startup…",
    "Preparing startup resources":"Preparing game files…",
    "Launching host":"Starting game…",
}
COMPLETE = {
    "restore":"Vehicle restored.", "requirements":"Ready to compile.",
    "copy":"Vehicle installed.", "validate":"Source checked. Compile to check the package.",
    "compile":"Package created.", "install":"Vehicle installed.", "remove":"Vehicle removed.",
    "stage":"Game startup checked.", "launch":"Runner started.",
}


def build_issue(issue):
    """Keep the original worker line for recovery decisions and diagnostics."""
    if issue.startswith("Library saved. Startup capacity exceeded."):
        return "Library saved. Reduce the number of installed vehicles before retrying."
    if issue.startswith("Library saved."):
        return "Library saved. Close the game and retry startup."
    if issue.startswith("Native build prerequisites:"):
        return "Check your original game files and compiler setup."
    problem = issue.removeprefix("Library unchanged. ")
    if problem.startswith(("Native hash conflict:", "Duplicate model ID ")):
        text = "Another vehicle uses this name. Rename it and recompile."
    elif problem.startswith(("Incompatible ABI or title", "Runner does not support package version")):
        text = "Choose a compatible runner in Runner setup."
    elif problem.startswith(("Check selected runner and its components:", "Repair runner components:")):
        text = "Open Runner setup and check the installation."
    elif problem.startswith(("Invalid original model index.", "Prepare Game Data & Resources:")):
        text = "Check your original game files in Settings."
    elif problem.startswith("Use Build > Restore previous vehicle"):
        text = "Restore the interrupted installation from the Build menu."
    else:
        text = failure_text(problem, "Check the task details before retrying.")
    return ("Library unchanged. " if issue != problem else "") + text


def install_warning(message):
    if message.startswith(("Local library only.", "Library only.")):
        return "This saves the vehicle to your library. Set up a runner to play."
    if message.startswith("Game respray enabled. No unique factory match."):
        return "The game will use the donor paint. To keep this colour, choose the source colour in Materials."
    if message.startswith("Restore the prior version of "):
        return "The last installation was interrupted. The current version will be saved in history."
    # Do not silently hide new warnings that require the user's decision.
    return message


class BuildConsole:
    def output_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(5, 3, 5, 3)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.stage_label = QLabel("Ready")
        self.stage_label.setTextFormat(Qt.PlainText)
        self.stage_label.setWordWrap(True)
        self.stage_label.setMinimumWidth(94)
        self.elapsed = QLabel("00:00")
        self.overall = QProgressBar()
        self.overall.setFixedWidth(140)
        self.overall.setValue(0)
        self.overall.setFormat("Idle")
        self.play_note = ""
        self.pause = QCheckBox("Pause scroll")
        self.pause.toggled.connect(lambda paused: None if paused else self.follow())
        row.addWidget(self.stage_label, 1)
        for widget in (self.overall, self.elapsed, self.pause):
            row.addWidget(widget)
        for title, action in [("Copy", lambda: QApplication.clipboard().setText(shareable(self.log.toPlainText()))),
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
            Path(name).write_text(shareable(self.log.toPlainText()), encoding="utf8")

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
        if action in ("install","restore","launch") and not self.proc:
            from vehicle_runtime import runners
            for attempt in range(2):
                try:
                    runners.require(self.runner_key)
                    info = runners.inspect(self.runner_key, display=True)
                    conflict = runners.target_conflict(self.runner_key, info)
                    if conflict:
                        raise ValueError(conflict)
                    break
                except (OSError, ValueError, KeyError) as exc:
                    self.say(str(exc), "warning")
                    if attempt == 0 and self.runner_dialog():
                        continue
                    self.activity.report(str(exc), details=str(exc), error=True,
                                         recovery=self.runner_dialog, action="Retry setup")
                    return
        if not self.proc and action in ("compile","install"):
            from system_page import offer_compiler
            if not offer_compiler(self):
                return
            if (self.p or {}).get("donorPending"):
                from donor_controls import select
                if not select(self):
                    return
        self.console.setCurrentIndex(0)
        if self.proc:
            raise ValueError("A job is already running")
        if action in ("compile", "install", "validate", "requirements"):
            self.sync()
            data = self.p
        self.last_error = ""
        self.play_note = ""
        if action=="requirements":
            self.ready_snapshot=None
            self.requirements.setText("Checking build requirements…")
        self.snapshot = json.dumps(data, sort_keys=True)
        try:
            if action in ("compile","install"):
                root=package_storage.builds(HOME,write=True)
            else:
                root=workspace_paths.root(HOME)/"Jobs"
                root.mkdir(exist_ok=True)
            self.work = Path(tempfile.mkdtemp(dir=root))
            # The GUI outlives a cancelled compiler process on Windows.
            self._scratch = (tempfile.TemporaryDirectory(dir=self.work, prefix="scratch-")
                             if action in ("compile", "install") else None)
        except (OSError,ValueError) as exc:
            self.say(str(exc),"error")
            self.activity.failed("Build folder unavailable",exc,self.settings_dialog,"Settings")
            return
        save(self.work/"job.json", dict(action=action, data=data, runner=self.runner_key,
            scratch=Path(self._scratch.name).name if self._scratch else None,
            owner=key_for(self.path) if action=="install" else None))
        self.output = self.work/"build.log"
        self.action = action
        self.launch_pid = None
        self.started = time.monotonic()
        self.cancelled = False
        self.partial = ""
        self.pending_lines = []
        self.decoder = codecs.getincrementaldecoder("utf8")("replace")
        self.offset = self.steps = 0
        self.total = None  # The compiler can reuse or skip individual stages.
        self.overall.setFormat("")
        self.say(TITLES[action] + " started  /  " + str(self.work))
        args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("main.py").resolve())]
        if not getattr(sys, "frozen", False):
            from launch_site import child_options
            args.extend(child_options())
            args[:0] = ["-I", "-B", "-u", "-X", "utf8"]
        try:
            with self.output.open("ab", buffering=0) as log:
                self.proc = start_worker([sys.executable, *args, "--worker", str(self.work)],
                    stdin=subprocess.PIPE if action in ("install","copy","restore") else subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT,
                    env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8"))
        except OSError as exc:
            if self._scratch:
                self._scratch.cleanup()
            self.overall.setValue(0)
            self.say("Worker failed to start: " + str(exc), "error")
            self.stage_label.setText("Start failed")
            self.activity.failed("Could not start this task",exc)
            return
        self.stage_label.setObjectName("")
        self.stage_label.style().polish(self.stage_label)
        self.stage_label.setText(START[action])
        self.elapsed.setText("00:00")
        self.cancel_button.setEnabled(action in ("compile","install","validate","requirements"))
        self.activity.report(self.stage_label.text(),busy=True,
                             cancel=self.cancel_job if self.cancel_button.isEnabled() else None)
        self.set_steps(0)
        self.timer.start(60)

    def set_steps(self, done):
        for bar in (self.overall, self.progress):
            bar.setRange(0, self.total or 0)
            bar.setValue(done)
            bar.setFormat("%v / %m stages" if self.total else "")

    def report_build_error(self, issue):
        recovery = self.runner_dialog if self.action=="launch" else None
        label = "Runner setup"
        if issue.startswith("Library saved."):
            recovery, label = lambda:self.start_job("stage"), "Retry startup"
        elif issue.startswith("Native build prerequisites:"):
            recovery = self.runner_dialog
            self.ready_snapshot = None
            self.requirements.setText(build_issue(issue))
        elif self.action == "compile":
            # Never repeat installation, removal or a launch from a generic retry.
            recovery, label = lambda: self.build(False), "Compile again"
        details = self.log.toPlainText()
        if isinstance(details, str) and issue not in details:
            details = (details + "\n" + issue).strip()
        self.activity.report(build_issue(issue), details=details, error=True,
                             recovery=recovery, action=label)

    def cancel_job(self):
        if not self.proc or self.proc.poll() is not None:
            return
        self.cancel_button.setEnabled(False)
        try:
            (self.work/"commit").touch(exist_ok=False)
        except FileExistsError:
            self.say("Installation is committing. Waiting for completion.", "warning")
            self.activity.report("Finishing installation…", busy=True)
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
        self.activity.report("Cancelling…", busy=True)
        self.say("Cancelling build and child processes…", "warning")

    def output_line(self, line):
        pid = re.fullmatch(r"Host PID: ([0-9]{1,10})", line)
        if pid and self.action == "launch":
            self.launch_pid = int(pid[1])
        if line.startswith("Error:"):
            self.last_error = line[6:].strip()
        # A successful library update is not sufficient proof of playable startup.
        if self.action in ("install", "copy", "restore", "remove"):
            if line == "Local library only. Connect a runner before playing.":
                self.play_note = "Set up a runner to play."
            elif line.startswith("Installed vehicles verified. Original VISE"):
                self.play_note = "Choose a compatible runner profile before playing."
            elif line.startswith(("Installed. Launcher link unavailable:", "Standalone Play unavailable:")):
                self.play_note = "Use Launch Game in Studio."
            elif line == "Installed vehicles verified. Ready to launch." and not self.play_note:
                self.play_note = "Ready to launch."
        if line.startswith("@@stage "):
            self.set_steps(self.steps)
            self.steps += 1
            line = line[8:]
            display = STAGES.get(line, START[self.action])
            self.stage_label.setText(display)
            self.activity.progress(display)
            if line == "Installation":
                self.cancel_button.setEnabled(False)
                self.activity.cancel.hide()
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
        box.setWindowTitle("Review installation")
        box.setTextFormat(Qt.PlainText)
        box.setDetailedText("\n".join(parts))
        question = {"Update":"Update this vehicle?", "Recover":"Restore the previous version?"}.get(
            report["operation"], "Install this vehicle?")
        warnings = []
        if report.get("differentProject"):
            question = "Replace the installed vehicle?"
            warnings.append("It belongs to another project or has no project link.")
        target = next((note.removeprefix("Runner profile: ") for note in report["notes"]
                       if note.startswith("Runner profile: ")), "")
        # The existing review note contains ID, display name, version and hash.
        # Only the name and destination help identify a replacement.
        vehicle = ""
        for note in report["notes"]:
            values = note.split(" · ")
            if len(values) >= 4 and re.fullmatch(r"[a-fA-F0-9]{8,16}", values[-1]):
                vehicle = status_text(" · ".join(values[1:-2]), "")
                break
        labels = []
        if vehicle:
            labels.append("Vehicle   " + vehicle)
        if target:
            name = status_text(target, "")
            if name:
                labels.append("Runner   " + name)
        if labels:
            warnings.append("\n".join(labels))
        warnings.extend(install_warning(text) for text in report["warnings"])
        if blocked:
            box.setIcon(QMessageBox.Warning)
            box.setStandardButtons(QMessageBox.Ok)
        else:
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            box.setDefaultButton(QMessageBox.Cancel)
            action = {"Update":"Update", "Recover":"Restore"}.get(report["operation"], "Install")
            box.button(QMessageBox.Yes).setText("Replace" if report.get("differentProject") else action)
        link = None
        if not blocked and report.get("launcherLink"):
            link = QCheckBox("Link VODKA Play to this profile")
            link.setChecked(False)
            box.setCheckBox(link)
            warnings.append("Close the VODKA launcher first. Linking backs up its current runner path.")
        box.setText(question)
        box.setInformativeText("\n\n".join(dict.fromkeys(warnings)))
        self.timer.stop()
        try:
            needs_input = bool(link or report["warnings"] or report.get("differentProject"))
            accept = not blocked and (not needs_input or box.exec()==QMessageBox.Yes)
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
        try:
            if self._scratch:
                self._scratch.cleanup()
            if level == "success":
                from build_storage import keep_latest_log
                self.output = keep_latest_log(self.work, self.action)
        except (OSError, ValueError) as exc:
            self.say("Could not finish temporary file cleanup: " + str(exc), "warning")
        self.set_steps(self.total if level == "success" else max(0, self.steps-1))
        record = TITLES[self.action] + " · " + status
        if self.action == "launch" and level == "success":
            record = "Runner process started."
            if self.launch_pid:
                self.watch_session(self.launch_pid)
        if level == "success":
            summary = COMPLETE[self.action]
            if self.play_note:
                summary += " " + self.play_note
        elif level == "warning":
            summary = "Cancelled"
        else:
            summary = build_issue(self.last_error or "Check the task details and retry.")
        self.stage_label.setText(summary)
        self.stage_label.setObjectName(level)
        self.stage_label.style().polish(self.stage_label)
        if self.action=="requirements":
            self.requirements.setText(summary)
            if level=="success":
                self.ready_snapshot=self.snapshot
        self.say(record + " in " + self.elapsed.text(), level)
        if level=="error":
            self.report_build_error(self.last_error or "Check the task details and retry.")
        elif level=="warning":
            self.statusBar().showMessage(summary,5000)
            self.activity.hide()
        else:
            self.activity.report(summary, details=self.log.toPlainText())
        if self.stack.currentIndex()==1:
            self.refresh()
        if self.action in ("validate","compile","install") and self.snapshot == json.dumps(self.p, sort_keys=True):
            self.validation_log.setPlainText(record + "\n" + str(self.output))
            if level=="success":
                source_only=self.action=="validate"
                self.validation="Source checked" if source_only else "Structure checked"
                if not source_only:
                    self.ready_snapshot = self.snapshot
                    self.requirements.setText("Build requirements checked.")
                self.validation_log.appendPlainText("Source only. Compile to check native resources." if source_only else
                    "Structure checked · Experimental · Driving and gameplay have not been verified by this build.")
            else:
                self.validation="Cancelled" if self.cancelled else "Failed"
            self.clean_state = self.snapshot
            self.update_status()
        if self.action=="requirements" and self.snapshot!=json.dumps(self.p,sort_keys=True):
            self.requirements.setText("Project changed. Check build requirements again.")
        if self.stack.currentIndex()!=1 and self.action in ("compile", "install", "copy", "restore", "remove", "stage", "launch"):
            self.refresh()

    def watch_session(self, pid):
        """A successful launch job only means that the process was created."""
        from vehicle_runtime import package_status, runners, reference_host, library
        key = self.runner_key
        job = self.work
        try:
            base = runners.directory(key)
            session = load(base/"studio-active.json")
            if session.get("pid") != pid or not session.get("stamp"):
                return
            log = reference_host.session_log_path(base, Path(load(base/"multi-host.json")["root"]))
            binding = base / "runner.json"
            observe = bool(binding.is_file() and load(binding).get("sourceBuild"))
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            return
        timer = QTimer(self)
        timer.setInterval(2000)
        observed = "pending"
        last_length = 0

        def check():
            nonlocal observed, last_length
            if self.runner_key != key:
                timer.stop()
                timer.deleteLater()
                return
            alive = package_status.process_stamp(pid) == session["stamp"]
            if observe and observed == "pending":
                try:
                    length = min(log.stat().st_size, 1024 * 1024)
                except OSError:
                    length = 0
                if length > last_length or not alive:
                    last_length = length
                    observed = package_status.startup_evidence(log, session)
                    if observed == "observed":
                        self.say("Runner selected the private archive and VISE accepted startup.", "success")
                        self.statusBar().showMessage("Startup files loaded.", 9000)
                    elif observed != "pending":
                        self.say("Runner startup check failed · " + observed, "error")
            if alive:
                return
            timer.stop()
            timer.deleteLater()
            self.refresh()
            if self.proc or self.work != job or getattr(self, "reading", False):
                return
            try:
                library.ordinary_path(log)
                with log.open("rb") as stream:
                    stream.seek(max(0, stream.seek(0, 2)-65536))
                    tail = stream.read(65536).lower()
            except (OSError, ValueError):
                tail = b""
            from vehicle_runtime import graphics_runtime
            graphics = graphics_runtime.diagnostic(tail)
            if graphics:
                issue = graphics
            elif b"unhandled exception" in tail or b"panicked at" in tail:
                issue = "The runner stopped unexpectedly. Review the session log before retrying."
            elif observe and observed != "observed":
                issue = ("Game closed without confirming private archive selection and VISE startup. "
                         "Review the session log.")
            else:
                self.statusBar().showMessage("Game session ended.", 5000)
                return
            summary = ("Game closed before startup was confirmed. Check the session log."
                       if issue.startswith("Game closed without confirming") else issue)
            self.stage_label.setText(summary)
            self.stage_label.setObjectName("error")
            self.stage_label.style().polish(self.stage_label)
            self.say(issue, "error")
            actions = dict(recovery=self.runner_dialog, action="Runner setup") if graphics else {}
            self.activity.report(summary, details=issue+"\nSession log · "+str(log), error=True, **actions)

        timer.timeout.connect(check)
        timer.start()
        return timer
