"""An inline task strip shared by the library, importer and editor."""
from concurrent.futures import ThreadPoolExecutor, CancelledError
import errno
import re
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)


def shareable(details):
    """Hide local paths, command arguments and common secrets in copied logs."""
    details = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:home|users|mnt|media)/)[^\r\n]*",
                     "[local path]", details)
    return re.sub(r"(?im)(token|bearer|password|secret|api[_-]?key|authorization)[\s:=]+.*$",
                  r"\1 [hidden]", details)


# Keep the raw message with the task. Avoid showing a partial local path,
# internal identifier or exception as if it were the next action.
_TECHNICAL = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\|(?:^|\s)/(?:[^/\s]+/)|\b(?:[a-f0-9]{16,}|0x[a-f0-9]{6,})\b"
    r"|\b(?:abi|traceback|winerror|errno|packs\.rpf|developer\.log|sha-?256)\b"
    r"|\b\S+\.(?:zft|zmt|rpf|deflate)\b|(?:^|\s)\w+(?:Error|Exception):)")


def status_text(message, fallback):
    """Use a short description in the strip. Details and logs retain the input."""
    line = str(message).strip().partition("\n")[0].strip()
    if not line:
        return fallback
    if line.startswith("Project created · "):
        line = "Created " + line.partition(" · ")[2]
    elif line.startswith("Imported "):
        line = line.partition(" · ")[0]
    if len(line) > 128 or _TECHNICAL.search(line) or re.search(r"\s[·•]\s", line):
        return fallback
    return line


def failure_text(message, fallback, exc=None):
    """Explain common failures without losing the underlying exception."""
    lower = message.lower()
    if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (32, 33) or lower.startswith("file access blocked"):
        return "Close apps using the file or check permissions."
    if isinstance(exc, FileNotFoundError) or lower.startswith("a required file is missing"):
        return "File missing. Choose it again or reconnect the drive."
    if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112 or any(
            term in lower for term in ("not enough space", "insufficient disk space", "no space left on device")):
        return "Not enough space. Free up disk space and try again."
    if any(term in lower for term in ("checksum mismatch", "hash mismatch", "integrity check failed", "sha-256 mismatch")):
        return "File verification failed. Check the original files before retrying."
    if lower.startswith(("missing runner file:", "missing runner component:")):
        return "A runner file is missing. Check the installation in Runner setup."
    if lower.startswith(("untrusted runner", "unverified runner")):
        return "Runner source unverified. Only continue if you trust it."
    return status_text(message, fallback)


class Activity(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.details = ""
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.meter = QProgressBar()
        self.meter.setRange(0, 0)
        self.meter.setFixedSize(96, 4)
        self.meter.setTextVisible(False)
        self.count = QLabel()
        self.count.setObjectName("muted")
        self.count.hide()
        self.retry = QPushButton()
        self.more = QPushButton("Details")
        self.more.clicked.connect(self.show_details)
        self.dismiss = QPushButton("Dismiss")
        self.dismiss.setObjectName("ghost")
        self.dismiss.clicked.connect(self.hide)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.stop)
        self.retry.clicked.connect(lambda: self.recovery())
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 4, 16, 4)
        row.addWidget(self.label, 1)
        for widget in (self.count, self.meter, self.more, self.retry, self.cancel, self.dismiss):
            row.addWidget(widget)
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.hide)
        self.hide()

    def stop(self):
        self.cancel.setEnabled(False)
        self.on_cancel()

    def show_details(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Task details")
        area = dlg.screen().availableGeometry()
        dlg.resize(min(640, int(area.width() * .9)), min(380, int(area.height() * .85)))
        layout = QVBoxLayout(dlg)
        content = QPlainTextEdit()
        content.setReadOnly(True)
        content.setAccessibleName("Local task details")
        # A job can finish with the dialog open. Copy only what is shown.
        details = self.details
        content.setPlainText(details)
        layout.addWidget(content)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dlg.reject)
        copy = buttons.addButton("Copy without paths", QDialogButtonBox.ActionRole)
        copy.setToolTip("Hide local paths and common secrets when copying.")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(shareable(details)))
        report = buttons.addButton("Export Diagnostic Report", QDialogButtonBox.ActionRole)
        from support_report import preview
        report.clicked.connect(lambda: preview(self.owner, details=details, parent=dlg))
        layout.addWidget(buttons)
        dlg.exec()
        dlg.deleteLater()

    def progress(self, stage, n=0, total=0):
        text = status_text(stage, "Working…")
        self.label.setText(text)
        self.label.setToolTip(text)
        if text != stage:
            self.details = stage
            self.more.show()
        self.count.setVisible(bool(total))
        self.count.setText(f"{n:,} of {total:,}" if total else "")
        self.meter.setRange(0, total)
        self.meter.setValue(n)

    def report(self, message, *, details="", busy=False, cancel=None, recovery=None,
               action="Retry", error=False):
        self.expiry.stop()
        if error:
            text = failure_text(message, "This step failed. Check the details.")
        else:
            text = status_text(message, "Working…" if busy else "Check the task details.")
        self.label.setText(text)
        self.label.setToolTip(text)
        self.label.setObjectName("error" if error else "brand" if busy else "success")
        self.label.style().polish(self.label)
        self.details = details or message
        if details and text != message and message not in details:
            self.details = message + "\n" + details
        self.more.setVisible(bool(details or error or text != message))
        self.count.hide()
        self.dismiss.setVisible(not busy)
        self.cancel.setVisible(bool(cancel))
        self.cancel.setEnabled(True)
        self.on_cancel = cancel
        self.retry.setText(action)
        self.recovery = recovery
        self.retry.setVisible(bool(recovery))
        self.meter.setVisible(busy)
        if busy:
            self.meter.setRange(0, 0)
        self.show()
        if not busy and not error and not recovery:
            self.expiry.start(7500)

    def failed(self, task, exc, recovery=None, action="Retry"):
        message = str(exc).strip() or type(exc).__name__
        title = status_text(task, "This step failed").rstrip(".")
        hint = failure_text(message, "Check the details.", exc)
        self.owner.say(task + "\n" + message, "error")
        self.report(status_text(title + ". " + hint, hint), error=True, details=task + "\n" + message,
                    recovery=recovery, action=action)


def read_task(ui, label, job, *, progressive=False):
    """Run parsing off the GUI thread. Cancel discards the result at a safe boundary."""
    if ui.proc or getattr(ui, "reading", False):
        raise ValueError("Wait for the current operation to finish.")
    ui.reading = True
    loop = QEventLoop()
    tick = QTimer()
    cancelled = False

    def stop():
        nonlocal cancelled
        cancelled = True
        ui.activity.report("Cancelling…", busy=True)

    from queue import SimpleQueue
    updates = SimpleQueue()

    def worker():
        if not progressive:
            return job()
        def report(stage, n=0, total=0):
            if not cancelled:
                updates.put((stage,n,total))
        return job(progress=report,cancelled=lambda:cancelled)

    controls = getattr(ui,"job_controls",None) or (ui.stack, ui.tools, ui.menuBar(), ui.statusBar())
    ui.activity.report(label, busy=True, cancel=stop)
    enabled=[control.isEnabled() for control in controls]
    for control in controls:
        control.setEnabled(False)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(worker)
            def refresh():
                last = None
                while not updates.empty():
                    last = updates.get()
                if not cancelled and last:
                    title,n,total = last
                    ui.activity.progress(title, n, total)
                if future.done():
                    loop.quit()
            tick.timeout.connect(refresh)
            tick.start(40)
            loop.exec()
            if cancelled:
                raise CancelledError()
            return future.result()
    finally:
        tick.stop()
        for control,was_enabled in zip(controls,enabled):
            control.setEnabled(was_enabled)
        ui.reading = False
        if progressive:
            ui.activity.meter.setRange(0,0)
        ui.activity.hide()
