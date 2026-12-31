"""Application management actions shared by the library, Help and Settings."""
import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QVBoxLayout)
from shiboken6 import isValid
from vehicle_runtime import app_release as release, app_update
from vehicle_runtime.app_release import VERSION, ROOT, REPO


class Reply(QObject):
    finished = Signal(object)
    advanced = Signal(str, int)

    def __init__(self, owner, done, failed, progress):
        super().__init__(owner)
        self.done, self.failed, self.progress = done, failed, progress
        self.finished.connect(self.finish, Qt.QueuedConnection)
        self.advanced.connect(self.advance, Qt.QueuedConnection)

    @Slot(str, int)
    def advance(self, status, value):
        if self.progress:
            self.progress(status, value)

    @Slot(object)
    def finish(self, pair):
        value, error = pair
        self.deleteLater()
        if error is None:
            self.done(value)
        else:
            self.failed(error)


class Task(QRunnable):
    def __init__(self, reply, work):
        super().__init__()
        self.reply, self.work = reply, work

    def run(self):
        def notify(status, n):
            if isValid(self.reply):
                self.reply.advanced.emit(status, n)
        try:
            result = self.work(notify), None
        except Exception as error:
            result = None, error
        if isValid(self.reply):
            try:
                self.reply.finished.emit(result)
            except RuntimeError:
                pass  # The user closed a read-only report.


def run_task(owner, work, done, failed, progress=None):
    QThreadPool.globalInstance().start(Task(Reply(owner, done, failed, progress), work))


def fit(dialog, width, height):
    area = dialog.screen().availableGeometry()
    dialog.resize(min(width, area.width()-36), min(height, area.height()-76))


def line(box, text="", role="muted"):
    label = QLabel()
    label.setObjectName("panelTitle" if role == "settingsTitle" else role)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    box.addWidget(label)
    return label


def button(box, title, action, primary=False):
    item = QPushButton(title)
    item.setAutoDefault(False)
    if primary:
        item.setObjectName("primary")
    item.clicked.connect(lambda: action())
    box.addWidget(item)
    return item


def channel(ui):
    choice = ui.prefs.value("updates/channel", release.default_channel())
    return choice if choice in release.CHANNELS else release.default_channel()


def auto_check(ui):
    return ui.prefs.value("updates/startup", False, type=bool)


def _newer(info, chosen):
    # Automatic checks may read a cached result. Never offer an incomplete or
    # wrong-channel entry, even if a preference or cache changed during startup.
    try:
        version = release.version(info["tag"])
        return (version > release.version(VERSION) and (chosen == "Preview" or version[3])
                and type(info["size"]) is int and 0 < info["size"] <= release.MAX_ZIP
                and isinstance(info["date"], str) and isinstance(info["notes"], str))
    except (ValueError, KeyError, TypeError):
        return False


def check_releases(ui, dialog=None):
    """Both entry points publish to the same button. A late startup reply must not replace a manual result."""
    automatic = dialog is None
    chosen = channel(ui) if automatic else dialog.chosen
    request = object()
    if chosen == channel(ui):
        ui.landing.show_update(request=request)

    def complete(info=None, error=None):
        if ui.landing.update_request is request:
            valid = chosen == channel(ui) and _newer(info, chosen)
            ui.landing.show_update(info if valid else None)
        if dialog is not None:
            if error is None:
                dialog.offer(info)
            else:
                dialog.failed(error)

    def check(_):
        return release.check(chosen, True) if automatic else release.check(chosen)

    run_task(ui if automatic else dialog, check, complete, lambda exc: complete(error=exc))


def initial_version():
    # Verification runs off the GUI thread. Do not assign a distribution
    # identity based on an unverified manifest, even for the first frame.
    return VERSION + (" · Verifying…" if (ROOT / release.INDEX).is_file() else " · Development")


def startup(ui):
    def identify(doc):
        name = {"release": "Signed release", "candidate": "Private candidate"}[doc["kind"]]
        ui.distribution_label = name+" · "+doc["revision"][:12]
        ui.landing.version.setText(VERSION+" · "+name)
        ui.say(VERSION+" · "+ui.distribution_label)

    if "VF_UPDATE_PROBE" in os.environ:
        ui.setEnabled(False)
        def ack(doc):
            identify(doc)
            ui.setEnabled(True)
            ui.activity.report("Update installed · "+VERSION)
            from vehicle_runtime import runners
            key = ui.runner_key
            def check_runner(_):
                if key == runners.REFERENCE and not (runners.directory(key)/"multi-host.json").is_file():
                    return False
                row = runners.inspect(key, display=True)
                return bool(row.get("error") or row.get("native_repair") or row.get("runner_update")
                            or row.get("missing") or row.get("runtime_missing"))
            def review(needed):
                if needed and ui.runner_key == key:
                    ui.activity.report("Check the existing runner before playing. Keep your current profile until ready.",
                                       recovery=ui.runner_dialog, action="Review integration")
            run_task(ui, check_runner, review, lambda _: review(True))
        def rejected(_):
            QApplication.instance().exit(2)
        visible = ui.isVisible() and QApplication.applicationVersion() == VERSION
        run_task(ui, lambda _: app_update.acknowledge(visible), ack, rejected)
        return
    if (ROOT/release.INDEX).is_file():
        run_task(ui, lambda _: release.inspect(ROOT, kinds=("release", "candidate")),
                 identify, lambda _: ui.landing.version.setText(VERSION+" · Modified"))
    if os.name == "nt" and auto_check(ui):
        check_releases(ui)


def about(ui):
    from support_report import text_report, version_facts
    dialog = QDialog(ui)
    dialog.setWindowTitle("About Vehicle Forge")
    layout = QVBoxLayout(dialog)
    line(layout, "Vehicle Forge Studio    "+VERSION, "settingsTitle")
    facts = version_facts(ui)
    text = text_report(facts)
    panel = QPlainTextEdit(text)
    panel.setReadOnly(True)
    panel.setAccessibleName("Version information")
    layout.addWidget(panel)
    row = QHBoxLayout()
    layout.addLayout(row)
    button(row, "GitHub", lambda: QDesktopServices.openUrl(QUrl(REPO)))
    for title, path in (("Documentation", "docs/GETTING_STARTED.md"), ("Credits", "CREDITS.md"),
                        ("Third-party notices", "THIRD_PARTY_NOTICES.md")):
        def show(p=path):
            panel.setPlainText((ROOT/p).read_text(encoding="utf-8-sig"))
        button(row, title, show)
    bar = QHBoxLayout()
    layout.addLayout(bar)
    button(bar, "Copy Version Information", lambda: QApplication.clipboard().setText(text))
    button(bar, "Check for Updates", lambda: updates(ui, dialog), True)
    button(bar, "Close", dialog.accept)
    fit(dialog, 632, 460)
    dialog.exec()
    dialog.deleteLater()


def guard(ui):
    if ui.proc or getattr(ui, "reading", False) or getattr(ui.landing.system, "job", None):
        QMessageBox.information(ui, "Studio is busy", "Finish the current task before changing this installation.")
        return False
    if not ui.p:
        return True
    try:
        ui.sync()
        if json.dumps(ui.p, sort_keys=True) == ui.saved:
            return True
        if QMessageBox.question(ui, "Unsaved project", "Save your edits before restarting Studio?",
                                QMessageBox.Save | QMessageBox.Cancel, QMessageBox.Save) != QMessageBox.Save:
            return False
        ui.save_file()
        return json.dumps(ui.p, sort_keys=True) == ui.saved
    except (ValueError, OSError):
        QMessageBox.warning(ui, "Project not saved", "Save the project in a writable location and retry.")
        return False


class Operation(QDialog):
    busy = False

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def finish(self):
        self.busy = False
        self.ui.maintenance_busy = False
        parent = self.parentWidget()
        self.accept()
        while isinstance(parent, QDialog):
            previous = parent.parentWidget()
            parent.reject()
            parent = previous
        self.ui.close()


class UpdateDialog(Operation):
    def __init__(self, ui, owner=None, repair=False, chosen=None):
        super().__init__(owner or ui)
        self.ui, self.repair, self.chosen = ui, repair, chosen or channel(ui)
        self.info = None
        self.parent_folder = ROOT.parent
        self.setWindowTitle("Repair Vehicle Forge" if repair else "Vehicle Forge updates")
        box = QVBoxLayout(self)
        self.status = line(box, "Check for Updates", "settingsTitle")
        self.current = line(box, f"Installed    {VERSION}     ·     {self.chosen}     ·     Windows x64")
        self.release = line(box)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setAccessibleName("Release notes")
        self.notes.setPlaceholderText("Release notes will appear here.")
        box.addWidget(self.notes)
        self.migration = (ROOT/".git").exists() or not (ROOT/release.INDEX).is_file()
        hint = ("Migration keeps this source or tester folder intact. Next time, open the new executable." if
                self.migration else "Studio will restart automatically. This version remains as a backup.")
        line(box, hint+" Your existing workspace and runner profiles stay in place.")
        self.location = line(box, "Install in    "+str(self.parent_folder))
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Update progress")
        box.addWidget(self.bar)
        actions = QHBoxLayout()
        box.addLayout(actions)
        self.browse = button(actions, "Choose location…", self.choose)
        actions.addStretch()
        self.close_action = button(actions, "Close", self.reject)
        self.primary = button(actions, "Check for Updates", self.act, True)
        fit(self, 626, 496)

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "Parent folder for a new version", str(self.parent_folder))
        if folder:
            self.parent_folder = Path(folder)
            self.location.setText("Install in    "+folder)

    def lock(self, busy):
        self.busy = busy
        self.ui.maintenance_busy = busy
        for item in (self.browse, self.primary, self.close_action):
            item.setEnabled(not busy)

    def progress(self, text, n):
        self.status.setText(text)
        self.bar.setRange(0, 100)
        self.bar.setValue(n)

    def failed(self, exc):
        self.lock(False)
        self.progress("Update Failed", 0)
        self.primary.setText("Retry")
        message = ("Check your internet connection and folder permissions. You can continue offline."
                   if isinstance(exc, OSError) else "Verification failed. Your previous installation is still available.")
        self.notes.setPlainText((str(exc) if isinstance(exc, ValueError) else message) +
                                "\n\nYour projects and runner installations are unchanged.")
        self.ui.say("Application update failed · "+type(exc).__name__, "warning")
        self.info = None

    def offer(self, info):
        self.lock(False)
        self.progress("You are up to date", 100)
        self.primary.setText("Check for Updates")
        if not info:
            self.status.setText("No compatible Windows release found")
            self.notes.setPlainText("No signed package is available on this channel yet. You can keep using Studio.")
            return
        self.release.setText(f"Available    {info['tag']}     ·     {info['date']}     ·     {info['size']/2**20:.1f} MiB")
        self.notes.setPlainText(info["notes"])
        if release.version(info["tag"]) > release.version(VERSION) or self.repair and info["tag"] == VERSION:
            self.progress("Repair available" if self.repair else "Update Available", 0)
            self.primary.setText("Download && Install")
            self.primary.setAccessibleName("Download & Install")
            self.info = info
        elif self.repair:
            self.status.setText("A matching repair package is not available")

    def act(self):
        if self.busy:
            return
        if sys.platform != "win32" or sys.maxsize < 2**32:
            self.failed(ValueError("Automatic installation is available on Windows x64."))
            return
        if self.info:
            if not guard(self.ui):
                return
            self.lock(True)
            self.progress("Downloading", 1)
            info, folder, repair = self.info, self.parent_folder, self.repair
            run_task(self, lambda notify: app_update.install(info, folder, notify, repair=repair),
                     self.installed, self.failed, self.progress)
        else:
            self.lock(True)
            self.status.setText("Checking for Updates")
            self.bar.setRange(0, 0)
            check_releases(self.ui, self)

    def installed(self, dest):
        self.ui.landing.show_update()
        self.progress("Installation complete", 100)
        if self.migration or dest.parent != ROOT.parent:
            QMessageBox.information(self, "Studio started", "Keep this new location for future launches.\n"+str(dest/"VehicleForge.exe"))
        self.finish()


def updates(ui, owner=None, *, initial=None, **options):
    dialog = UpdateDialog(ui, owner, **options)
    if _newer(initial, dialog.chosen):
        dialog.offer(initial)  # Only an explicit click on Download & Install can start installation.
    else:
        QTimer.singleShot(0, dialog.act)
    dialog.exec()
    dialog.deleteLater()


OPTIONS = (
    ("application", "Vehicle Forge application files", "Only unchanged, signed files in this version"),
    ("integration", "Runner integration", "Only this profile. Keep the original runner and other mods"),
    ("packages", "Installed vehicle packages", "All checked packages for this runner. Keep projects and imports"),
    ("caches", "Generated caches", "Verified compression entries only. Keep game and shader caches"),
    ("dependencies", "Obsolete downloads", "Verified duplicate or superseded packages, never live dependencies"),
    ("shortcuts", "Vehicle Forge shortcuts", "Only unchanged links recorded when Studio created them"),
    ("settings", "Studio preferences", "Clear layout, recent items and editor preferences when Studio closes"),
)


class RemovalDialog(Operation):
    def __init__(self, owner, initial):
        super().__init__(owner)
        self.ui, self.home = owner.ui, owner.home
        self.setWindowTitle(dict(application="Uninstall Vehicle Forge", integration="Remove Runner Integration",
                                 packages="Remove Installed Vehicle Packages")[initial])
        box = QVBoxLayout(self)
        line(box, "Choose what to remove", "settingsTitle")
        line(box, "Original files, saves, projects and third-party mods stay in place. "
                  "Use Runner setup to select another runner or restore a previous backup.")
        self.items = {}
        for key, title, description in OPTIONS:
            if initial != "application" and key != initial:
                continue
            option = QCheckBox(title)
            option.setToolTip(description)
            option.setAccessibleDescription(description)
            option.setChecked(initial == key)
            option.toggled.connect(self.reset)
            box.addWidget(option)
            self.items[key] = option
        self.review = QPlainTextEdit()
        self.review.setReadOnly(True)
        self.review.setAccessibleName("Removal summary")
        box.addWidget(self.review)
        self.status = line(box, "Preview the files before removing anything.")
        buttons = QHBoxLayout()
        box.addLayout(buttons)
        self.cancel = button(buttons, "Cancel", self.reject)
        self.confirm = button(buttons, "Review selection", self.start)
        self.confirm.setObjectName("remove")
        self.reset()
        fit(self, 624, 566 if initial == "application" else 360)

    def reset(self):
        self.plan = None
        self.confirm.setText("Review selection")
        self.confirm.setEnabled(any(i.isChecked() for i in self.items.values()))
        self.review.setPlainText("\n".join(i.toolTip() for i in self.items.values() if i.isChecked()))

    def lock(self, busy):
        self.ui.maintenance_busy = self.busy = busy
        for item in [*self.items.values(), self.cancel, self.confirm]:
            item.setEnabled(not busy)

    def start(self):
        from vehicle_runtime import maintenance
        import storage_review
        if self.busy:
            return
        if self.plan:
            plan = self.plan
            if (plan.application or "settings" in plan.selected) and not guard(self.ui):
                return
            if QMessageBox.question(self, self.windowTitle(), "Remove only the reviewed items?\n"
                                    "Changes to the selected files can be permanent.",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            self.lock(True)
            self.status.setText("Checking ownership again…")
            run_task(self, lambda notify: maintenance.execute(plan, notify, clear_cache=storage_review.clear), self.done_removing, self.failed,
                     lambda text, _: self.status.setText(text))
            return
        selected = {k for k, item in self.items.items() if item.isChecked()}
        home, key = self.home, self.ui.runner_key
        self.lock(True)
        self.status.setText("Verifying ownership and runner usage…")
        run_task(self, lambda _: maintenance.preview(home, key, selected, cache_reader=storage_review.inventory), self.reviewed, self.failed)

    def reviewed(self, plan):
        self.lock(False)
        self.plan = plan
        self.review.setPlainText("\n\n".join(plan.summary()) or "No verified files found.")
        ready = bool(plan.integration or plan.packages or plan.application or plan.extra
                     or plan.caches or "settings" in plan.selected)
        self.status.setText("Only the reviewed items will be removed." if ready else "No changes available.")
        self.confirm.setEnabled(ready)
        self.confirm.setText("Remove selected")

    def failed(self, exc):
        self.lock(False)
        self.reset()
        self.status.setText("Stopped. Review remaining files or repair the integration before retrying.")
        self.review.setPlainText(str(exc))

    def done_removing(self, _):
        self.lock(False)
        if self.plan.application or "settings" in self.plan.selected:
            self.ui.clear_preferences_on_exit = "settings" in self.plan.selected
            self.finish()
        else:
            self.ui.ready_snapshot = None
            self.ui.refresh()
            self.ui.activity.report("Selected items removed. Refresh the library to review the current profile.")
            self.accept()


def installation(owner, initial):
    if owner._busy():
        return
    dialog = RemovalDialog(owner, initial)
    dialog.exec()
    dialog.deleteLater()


def add_settings(owner, layout):
    from studio_settings import _form, _choice, _check, _button, _line, _actions, disclosure
    block = disclosure(layout, "Vehicle Forge Studio    "+VERSION, True)
    owner.channel = _choice(_form(block), "Update channel",
                            [("Stable", "Stable"), ("Preview · Alpha, Beta and RC", "Preview")],
                            channel(owner.ui), key="updateChannel")
    owner.startup_updates = _check(block, "Check GitHub at startup", auto_check(owner.ui))
    block.addWidget(_line("Optional checks send no projects or diagnostics. You choose when to install."))
    row = _actions(block)
    _button(row, "Check for Updates", lambda: updates(owner.ui, owner, chosen=owner.channel.currentData()))
    _button(row, "About Vehicle Forge", lambda: about(owner.ui))
    row.addStretch()


def add_maintenance(owner, layout):
    from studio_settings import _button, _line, disclosure
    block = disclosure(layout, "Installation and repair", True)
    for title, action, hint in (
        ("Repair Vehicle Forge", lambda: updates(owner.ui, owner, repair=True),
         "Install a verified copy. Keep changed files in the original folder."),
        ("Repair Runner Integration", lambda: owner._configure(saved=True),
         "Check the selected runner, missing files and required Vise Forge version in Runner setup."),
        ("Remove Runner Integration", lambda: installation(owner, "integration"),
         "Disconnect the selected profile, including its verified private archive."),
        ("Remove Installed Vehicle Packages", lambda: installation(owner, "packages"),
         "Review the installed library for this runner. Your source projects stay in place."),
        ("Uninstall Vehicle Forge", lambda: installation(owner, "application"),
         "Choose application files, profiles, packages, caches, links or settings separately."),
    ):
        item = _button(block, title, action, role="remove" if title.startswith(("Remove", "Uninstall")) else "")
        item.setEnabled(not owner._busy())
        item.setToolTip(hint)
        item.setAccessibleDescription(hint)
    block.addWidget(_line("All removal actions have a preview. Original game files, personal models and saves are kept."))
