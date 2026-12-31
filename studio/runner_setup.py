"""Connect a local runner without acquiring or changing its executable."""
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

import design
import game_resources
import reference_data
import workspace_paths
from project import load
from resource_dialog import EXPORT_REQUIRED, Work, fit_setup
import runner_space
from runner_confirm import PathLabel, RunnerInstall, distinguish, profile_caption
from runner_status import format_status, needs_player_setup, player_runtime_blocked, setup_blocker, origin_status
from vehicle_runtime import library, runners, runner_adapters as adapters
from vehicle_runtime.stock_player import FORGE_NAME
from vehicle_runtime.platform_support import open_path, require_windows_runner
from vehicle_runtime.local_pairing import approval, RUNNER_PROFILES
from vehicle_runtime.runner_selection import (versions, description, preferred, version_hint,
    folder_candidates, preferred_in_folder, executable_architecture)
from workspace import button, text

SELECT, DATA, PREPARE, READY = range(4)
TITLES = ("Select runner", "Original game files", "Prepare runner", "Ready")
PREPARATION_TASKS = {
    "sources": "Runner identity",
    "tools": "Compatibility",
    "components": "VISE files",
    "host": "Runner startup support",
    "pair": "Integration and runtime verification",
    "environment": "Game connection",
}
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError)


def resources(home, *, layered=False):
    """Reuse the active resource profile, including pre-profile reference indexes."""
    folder = ""
    try:
        data = game_resources.read(home)
        row = data["profiles"].get(data["active"], {})
        folder = row.get("directory", "")
        if not game_resources.cache_path(home).is_file():
            return folder, "Select your original game folder to prepare resources."
        env = reference_data.environment(home, layered=True) if layered else reference_data.environment(home)
        reference_data.handling_ready(home)
        archive = Path(env["archive"])
        if not archive.is_file() or len(set(reference_data.stock_ids(home))) != 327:
            raise ValueError("Game files or stock index unavailable. Reconnect the drive or rescan the original game files.")
        return folder or str(archive.parent), ""
    except ERRORS as exc:
        return folder, str(exc)


def game_location(row, previous=""):
    """Suggest only a matching launcher reference. A hint never grants read access."""
    from vehicle_runtime.launcher_link import stock_path, config_path, original, portable_config
    from vehicle_runtime.library import ordinary_path
    try:
        from vehicle_runtime.runner_storage import game_folder, lmb_profile
        if previous and Path(previous).is_absolute() and Path(previous).is_dir():
            return game_folder(previous)
        if not row or not row.get("profile_id"):
            return None
        exe=Path(row["path"])
        stock=stock_path(exe) or exe
        if adapters.is_darner(row["profile_id"]):
            from vehicle_runtime.darner import paths
            title = paths(stock)["game"]
            return title.parent if title else None
        if row["profile_id"].startswith("lmb-"):
            return lmb_profile(stock)[2]
        else:
            config=portable_config(stock) or config_path(exe)
            ordinary_path(config)
            paths=load(config)["paths"]
            target=Path(paths["larpExe"])
            if not target.is_absolute() or original(target).resolve(strict=True)!=stock.resolve(strict=True):
                return None
            return game_folder(paths.get("gameDir"))
    except ERRORS:
        pass
    return None


def deployment_error(folder):
    """Resource reading is independent of the writable native game environment."""
    if not folder:
        return ""
    from vehicle_runtime.filesystem import require_shared_game_volume
    try:
        require_shared_game_volume(folder)
    except (OSError,ValueError) as exc:
        return str(exc)
    return ""


def matching_components(info, rows):
    """Match the entire set against the destination host's approval."""
    for candidate in rows.values():
        if candidate["pairing_status"] != "verified":
            continue
        folder = Path(candidate["path"]).parent
        files = {name: folder/name for name in runners.COMPONENTS}
        try:
            _, missing = runners.component_pair(info["sha256"], files, Path(info["path"]))
        except ERRORS:
            continue
        if not missing:
            return folder
    return None


def task_for(info, bound):
    """Order fixes by dependency. A display result never authorizes launch."""
    if not runners.supports_startup(info):
        return "source"
    if info["pairing_status"] != "verified":
        return "repair"
    if info["dependency_status"] == "missing":
        return "runtime"
    if info["dependency_status"] == "unavailable":
        return "check"
    if not bound or info.get("native_game_error"):
        return "bind"
    return "check" if info["error"] else "ready"


def check_build_tools(parent, *, needs_inputs=True, encoder_only=False):
    from system_page import offer_compiler
    return offer_compiler(parent)

class RunnerSetup(QDialog):
    preparation_progress = Signal(str)
    def __init__(self, studio, home, *, automatic=False):
        require_windows_runner()
        super().__init__(studio)
        self.studio, self.home = studio, home
        self._native_pending = None
        self.automatic = automatic
        self.auto_pending = False
        try:
            self.manual = runners.saved_target(studio.runner_key)
        except ERRORS:
            self.manual = None
        self.page = SELECT
        self.rows = {}
        self.worker = None
        self.setWindowTitle("Runner setup")
        self.setStyleSheet("""
            QFrame#summary {background:%(input)s; border:1px solid %(line)s; border-radius:4px}
            QPushButton#more {text-align:left; background:transparent; color:%(muted)s; border-color:transparent}
            QPushButton#more:hover {background:%(hover)s; color:%(ink)s}
            QPushButton#more:focus {border-color:%(accent)s}
            QLabel#hint {color:%(issue)s}
        """ % design.COLORS)
        compact = studio.screen().availableGeometry().height() < 520
        gap = design.XS if compact else design.S
        outer = QVBoxLayout(self)
        outer.setContentsMargins(design.L, design.M, design.L, design.M)
        outer.setSpacing(design.S)
        bar = QHBoxLayout()
        bar.setSpacing(5)
        outer.addLayout(bar)
        self.steps = []
        for i, caption in enumerate(("Runner","Game files","Prepare","Ready")):
            label = QLabel(f"{i+1}   {caption}")
            label.setAlignment(Qt.AlignCenter)
            bar.addWidget(label,1)
            self.steps.append(label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll,1)
        body = QWidget()
        self.scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, design.S, 0)
        layout.setSpacing(gap)
        title = QHBoxLayout()
        title.setSpacing(design.S)
        self.page_icon = QLabel()
        title.addWidget(self.page_icon)
        self.heading = QLabel()
        self.heading.setObjectName("hero")
        title.addWidget(self.heading, 1)
        layout.addLayout(title)
        self.hint = text("")
        self.hint.setObjectName("setupHint")
        layout.addWidget(self.hint)
        self.vc_repair = QPushButton("Get Visual C++ x64 from Microsoft…")
        self.vc_repair.clicked.connect(self.open_vc_runtime)
        self.vc_repair.hide()
        layout.addWidget(self.vc_repair)
        self.picker = QWidget()
        layout.addWidget(self.picker)
        form = QGridLayout(self.picker)
        form.setContentsMargins(0,2,0,2)
        form.setColumnStretch(1,1)
        self.combo = QComboBox()
        self.combo.setObjectName("runnerProfile")
        self.combo.setAccessibleName("Installation")
        self.combo.setToolTip("Choose a saved runner installation. Each uses its own settings.")
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(12)
        form.addWidget(text("Installation"),0,0)
        form.addWidget(self.combo,0,1)
        actions = QHBoxLayout()
        form.addLayout(actions,2,0,1,2)
        self.preparation_chain = False
        self.completed_tasks = set()
        self.vise_cancel = None
        self.browse = button(actions,"Select runner folder…",self.browse_folder)
        self.browse.setToolTip("Choose the original installation folder to check a different runner.")
        self.browse.setIcon(design.icon("folder"))
        self.scan_again=button(actions,"Rescan",self.rescan)
        self.scan_again.setIcon(design.icon("cycle"))
        self.scan_again.setToolTip("Check the saved installation again after a move or update.")
        from support_report import preview
        self.support_export=QPushButton("Export Diagnostic Report")
        self.support_export.clicked.connect(
            lambda: preview(self.studio, details=self.details.text()+" "+self.warning.text(), parent=self))

        actions.addStretch()

        self.card = QFrame()
        self.card.setObjectName("summary")
        self.grid = QGridLayout(self.card)
        self.grid.setContentsMargins(design.M, design.S, design.M, design.S)
        self.grid.setHorizontalSpacing(design.L)
        self.grid.setVerticalSpacing(design.XS // 2 if compact else design.XS)
        self.grid.setColumnStretch(1,1)
        layout.addWidget(self.card)
        self.warning = text("")
        self.warning.setObjectName("hint")
        self.warning.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.warning)
        self.resource_controls=QWidget()
        resource_actions=QVBoxLayout(self.resource_controls)
        resource_actions.setContentsMargins(0,0,0,0)
        resource_actions.setSpacing(gap)
        self.resource_status=text("")
        resource_actions.addWidget(self.resource_status)
        from resource_dialog import authorization_control
        self.permission_controls = QWidget()
        permissions = QVBoxLayout(self.permission_controls)
        permissions.setContentsMargins(0,0,0,0)
        permissions.setSpacing(gap)
        resource_actions.addWidget(self.permission_controls)
        self.authorization = authorization_control(self, permissions)
        self.authorization.toggled.connect(self.resume_authorized)
        paths = QHBoxLayout()
        resource_actions.addLayout(paths)
        self.resource_choose = button(paths, "Select different game folder…", self.choose_original)
        self.resource_manual = button(paths, "Select existing META/XML file…", self.choose_manual_xml)
        options = QHBoxLayout()
        resource_actions.addLayout(options)
        self.resource_alternate = button(options, "", self.open_alternate)
        self.resource_details = button(options, "Resource diagnostics", self.show_resource_diagnostics)
        self.resource_controls.hide()
        layout.addWidget(self.resource_controls)
        self.requested_folder=""
        self.resource_notes=""
        self.resource_result=""
        self.choosing_resources = False
        self.accept_version = button(layout,"Use detected version",self.accept_detected)
        self.use_pair = button(layout,"Use verified installation",self.select_pair)
        self.shortcut = button(layout, "Save Play shortcut…", self.save_shortcut)
        self.shortcut.setToolTip("Start this runner with add-ons while Studio is closed.")
        self.link_result=QLabel("Play shortcut saved")
        self.link_result.setObjectName("success")
        self.link_result.hide()
        layout.addWidget(self.link_result)
        self.link_result_timer=QTimer(self)
        self.link_result_timer.setSingleShot(True)
        self.link_result_timer.timeout.connect(self.link_result.hide)
        self.more = button(layout,"Advanced options",self.toggle)

        self.more.setObjectName("more")
        self.more.setCheckable(True)
        self.more.setToolTip("Show or hide installation details, maintenance and the quick start guide.")
        self.advanced = QWidget()
        layout.addWidget(self.advanced)
        grid = QGridLayout(self.advanced)
        grid.setContentsMargins(0,0,0,0)
        self.maintenance = {}
        for i,(action, title) in enumerate((
                ("open","Open runner folder"), ("edit","Edit profile"), ("remove","Remove profile"),
                ("check","Diagnostics"), ("restore","Restore backup"))):
            control = QPushButton(title)
            control.clicked.connect(lambda _,a=action:self.manage(a))
            self.maintenance[action] = control
            grid.addWidget(control,i//2,i%2)
        self.manual_checksum = QPushButton("Verify checksum manually…")
        self.manual_checksum.clicked.connect(self.manual_release_check)
        grid.addWidget(self.manual_checksum, 2, 1)
        self.remove_integration = QPushButton("Remove Vehicle Forge integration…")
        self.remove_integration.clicked.connect(self.remove_mod)
        grid.addWidget(self.remove_integration, 4, 0, 1, 2)
        self.alternate = QPushButton()
        self.alternate.clicked.connect(self.open_alternate)
        grid.addWidget(self.alternate,3,0,1,2)
        self.switch_shared = QPushButton("Prepare compact modded environment…")
        self.switch_shared.clicked.connect(lambda:self.prepare_environment(replace=True))
        grid.addWidget(self.switch_shared,7,0,1,2)
        self.manual_binding = QPushButton("Use existing modded environment…")
        self.manual_binding.clicked.connect(self.bind_existing)
        grid.addWidget(self.manual_binding,6,0,1,2)
        self.preparation_progress.connect(self.show_operation)
        self.advanced.hide()
        technical = QWidget()
        readings = QVBoxLayout(technical)
        readings.setContentsMargins(0,0,0,0)
        hidden = design.disclosure(readings, "Technical details")
        readings.itemAt(0).widget().toggled.connect(self.fit)
        self.details = text("")
        self.details.setTextFormat(Qt.PlainText)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hidden.addWidget(self.details)
        grid.addWidget(technical, 8, 0, 1, 2)
        grid.addWidget(self.support_export, 9, 0, 1, 2)
        guide = QPushButton("Quick start guide")
        guide.setIcon(design.icon("info"))
        guide.clicked.connect(lambda: self.studio.guide())
        if automatic:
            for label in self.steps:
                label.hide()
            actions.removeWidget(self.scan_again)
            grid.addWidget(self.scan_again, 5, 0)
            grid.addWidget(guide, 5, 1)
            self.scan_again.hide()
        else:
            grid.addWidget(guide, 5, 0, 1, 2)
        layout.addStretch()
        self.progress = QProgressBar()
        self.progress.setRange(0,len(PREPARATION_TASKS))
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.setMinimumHeight(20)
        self.progress_panel = QWidget()
        progress_layout = QVBoxLayout(self.progress_panel)
        progress_layout.setContentsMargins(0,0,0,0)
        progress_layout.setSpacing(gap)
        self.operation = text("Ready to prepare.")
        self.completed = text("")
        progress_layout.addWidget(self.operation)
        progress_layout.addWidget(self.progress)
        progress_layout.addWidget(self.completed)
        outer.addWidget(self.progress_panel)
        self.progress_panel.hide()
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.skip = button(footer,"Close" if studio.isVisible() else "Work offline",self.reject)
        self.skip.setObjectName("ghost")
        self.back = button(footer,"Back",self.previous)
        self.change = button(footer,"Change runner folder",self.browse_folder)
        footer.addStretch()
        self.active = button(footer,"Set active runner",self.accept)
        self.choose_exe = button(footer, "Select EXE…", self.browse_executable)
        self.choose_exe.setAccessibleName("Select runner executable")
        self.choose_exe.setToolTip("Choose the runner program directly. Studio checks the file without starting it.")
        self.next = button(footer,"Continue",self.advance,True)
        self.finish = button(footer,"Finish",lambda:self.manage("finish"),True)
        self.finish.setIcon(design.icon("check", design.COLORS["dark"]))
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        self.combo.currentIndexChanged.connect(self.render)
        if automatic:
            self.combo.activated.connect(self.use_saved)
        self.layered = None
        self.select(studio.runner_key,prefer=True)
        if self.ready:
            self.goto(READY)
        self.resize(min(600, int(studio.screen().availableGeometry().width() * .92)), 400)
        self.fit()

    def fit(self):
        fit_setup(self, self.scroll)

    def update_disclosure(self):
        expanded = not self.advanced.isHidden()
        self.more.setChecked(expanded)
        self.more.setIcon(design.icon("chevron-down" if expanded else "chevron-right"))
        self.more.setAccessibleDescription("Expanded" if expanded else "Collapsed")

    @property
    def key(self):
        return self.combo.currentData()

    def toggle(self):
        self.advanced.setVisible(self.advanced.isHidden())
        if self.automatic:
            self.active.setVisible(bool(self.page == SELECT and not self.advanced.isHidden()
                                        and self.key in self.rows and (self.key != self.studio.runner_key or self.manual)))
            self.scan_again.setVisible(self.page == SELECT and not self.advanced.isHidden())
        self.update_disclosure()
        self.fit()
        if not self.advanced.isHidden():
            QTimer.singleShot(0, self.scroll_down)

    def scroll_down(self):
        if self.more.isVisible():
            self.scroll.verticalScrollBar().setValue(max(0, self.more.y() - design.XS))

    def select(self, key, prefer=False, *, current_only=False, inspected=None):
        # A preparation step only changes the selected installation. Keep
        # display labels for its siblings until the next scan. Setup and Play
        # always recheck the selected files; this is never launch evidence.
        summaries = dict(self.rows) if current_only else {}
        summaries.pop(key, None)
        if inspected:
            summaries.update(inspected)
        self.rows.clear()
        with QSignalBlocker(self.combo):
            self.combo.clear()
            for k in runners.profiles():
                try:
                    row = self.rows[k] = summaries.get(k) or runners.inspect(k, display=True)
                    name = profile_caption(row)
                    tooltip = str(row["path"])
                except ERRORS as exc:
                    self.rows.pop(k, None)
                    tooltip = str(exc)
                    if k == runners.REFERENCE:
                        name = "Local library"
                    else:
                        try:
                            name = "Unavailable (" + Path(runners.label(k).split(" ·", 1)[0]).name + ")"
                        except ERRORS:
                            name = "Unavailable"
                self.combo.addItem(name, k)
                self.combo.setItemData(self.combo.count()-1, tooltip, Qt.ToolTipRole)
            # Older versions recorded both CPU variants from one LMB folder.
            # Hide only the extra unbound stock entry, retaining its on-disk record.
            standard = {Path(r["original_path"]).parent: k for k, r in self.rows.items()
                        if r.get("original_path") and r["profile_id"] == "lmb-0.8.1"
                        and Path(r["original_path"]).name.lower() == "larp.exe"}
            for k, row in self.rows.items():
                if row.get("stock_target") != "lmb-0.8.1" or not row.get("original_path"):
                    continue
                path = Path(row["original_path"])
                if (path.name.lower() == "larp-znver5.exe" and path.parent in standard
                        and not (runners.directory(k) / "multi-host.json").exists()):
                    self.combo.removeItem(self.combo.findData(k))
                    if key == k:
                        key = standard[path.parent]
            distinguish(self.combo, self.rows)
            if prefer and key not in self.rows and not self.manual:
                key = preferred(self.rows) or key
            self.combo.setCurrentIndex(self.combo.findData(key))
        self.render()

    def accept_detected(self):
        self.manual = None
        self.render()

    def rescan(self):
        key = self.key
        if not self.check_saved_update(key):
            self.select(key, prefer=True)

    def check_saved_update(self, key):
        """Check only the selected binding. Never switch to a neighbouring installation."""
        if self.worker or not key or key == runners.REFERENCE:
            return False
        row = self.rows.get(key)
        if row and not row.get("runner_update") and not (row.get("original_vfs") or row.get("native_bound")):
            return False
        try:
            binding = load(runners.directory(key) / "runner.json")
        except ERRORS:
            return False
        if not (binding.get("originalVfs") or binding.get("nativeMod")) or not binding.get("layeredVfs") or binding.get("alternateOf"):
            return False
        from vehicle_runtime.runner_update import inspect_change
        self.start_scan("Checking the saved runner for updates…", lambda stop: inspect_change(key, stop),
                        lambda: self.update_checked(key))
        return True

    def resume_changed_runner(self):
        key = self.studio.runner_key
        row = self.rows.get(key)
        if self.isVisible() and (not row or row.get("runner_update")):
            self.check_saved_update(key)

    def update_checked(self, key):
        worker, stopped = self.end_scan()
        if stopped:
            return
        if worker.error:
            self.unavailable("Runner update stopped. " + worker.error.splitlines()[0])
            self.details.setText(worker.diagnostics)
            return
        self.select(key)
        if worker.result:
            row = self.rows.get(key, {})
            if not row.get("runner_update") or (Path(row["path"]), row["sha256"]) != worker.result:
                self.unavailable("The installation changed during the scan. Retry setup.")
                return
            self.manual = None
            self.begin_setup()

    def browse_folder(self):
        folder=QFileDialog.getExistingDirectory(self,"Select runner folder for automatic setup")
        if not folder:
            return
        self.scan_folder(folder)

    def browse_executable(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select runner executable", "",
                                              "Windows executables (*.exe)")
        if path:
            self.scan_folder(path)

    def start_scan(self, message, check, finished):
        import threading
        self.vise_cancel = event = threading.Event()
        self.set_busy(message)
        self.skip.setText("Cancel")
        self.skip.setEnabled(True)
        self.worker = Work(self, lambda: check(event.is_set))
        self.worker.finished.connect(finished)
        self.worker.start()

    def end_scan(self):
        worker, self.worker = self.worker, None
        stopped = self.vise_cancel.is_set()
        self.vise_cancel = None
        self.skip.setText("Close")
        worker.deleteLater()
        self.set_busy("")
        return worker, stopped

    def scan_folder(self, folder):
        from vehicle_runtime.runner_release import inspect_selected
        from vehicle_runtime.runner_identity import identify
        self.manual = None

        self._native_pending = None

        def scan(stop):
            from vehicle_runtime import moonshot
            if root := moonshot.pending(folder):
                return [], [], [], moonshot.plan(root, stop)
            found, hints, *details = folder_candidates(folder, diagnostics=True)
            issues = details[0] if details else []
            if not found and len(hints) == 1 and not stop():
                # Resolve the original before adding a profile. This keeps the installed
                # library when the launcher has updated the same path in place.
                path = hints[0]
                evidence = identify(path, runners.digest(path))
                if adapters.adapter(evidence.family) and not evidence.problem:
                    self.preparation_progress.emit("Checking runner capabilities and official checksums…")
                    inspect_selected(path, cancelled=stop)
                    return [path], [], issues
            return found, hints, issues

        self.start_scan("Checking the selected runner…", scan, lambda: self.folder_scanned(folder))

    def folder_scanned(self, folder):
        worker, stopped = self.end_scan()
        if stopped:
            return
        # A failed selection must not leave the previous runner's setup action enabled.
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(-1)
        self.render()
        try:
            if worker.error:
                raise ValueError(worker.error)
            found,hints,*diagnostics=worker.result
            if len(diagnostics) == 2:
                self._native_pending = diagnostics[1]
                if resources(self.home, layered=True)[1]:
                    self.goto(DATA)
                    return
                self.prepare_direct()
                return
            choices = list(dict.fromkeys([*found, *hints]))
            if len(choices) > 1:
                # Do not create profiles or check remote sources for unselected siblings.
                paths = [str(path) for path in choices]
                choice, ok = QInputDialog.getItem(self, "Select runner executable",
                    "Several possible runners were found. Choose the program to check.",
                    paths, 0, False)
                if ok and choice in paths:
                    self.scan_folder(choice)
                return
            if found or hints:
                # A hint is saved for setup only. Never invoke automatic setup on unreviewed evidence.
                keys = [runners.add(path) for path in (found or hints[:1])]
                rows = {key:runners.inspect(key,display=True) for key in keys}
                self.select(preferred_in_folder(rows,self.manual), current_only=True, inspected=rows)
                if found:
                    # Only a fresh, explicit folder choice requests automatic
                    # preparation. A saved profile may need repair or review.
                    self._selected_for_setup = self.key
                    try:
                        self.begin_setup()
                    finally:
                        self._selected_for_setup = None
            else:
                messages = diagnostics[0] if diagnostics else []
                self.warning.setText(messages[0] if messages else
                    "No runner executable found. Select the complete installation or use Select EXE… to check a program directly.")
                self.details.setTextFormat(Qt.PlainText)
                self.details.setText("\n".join(messages) or self.warning.text())
                self.details.setVisible(self.details.text() != self.warning.text())
                self.warning.show()
                self.fit()
        except ERRORS as exc:
            self.warning.setText("Runner setup stopped. " + str(exc))
            self.warning.show()
            self.fit()

    def prepare_direct(self):
        from vehicle_runtime import moonshot
        from vehicle_runtime.game_environment import source_title
        from vehicle_runtime.runner_release import inspect_selected
        reviewed, self._native_pending = self._native_pending, None
        folder, _, version, sdk, published, _ = reviewed
        self.goto(SELECT)
        try:
            directory, error = resources(self.home, layered=True)
            if error or not directory:
                raise ValueError(error or "Select the original game folder.")
            space = moonshot.space_message(reviewed, Path(directory) / "game_scarlett_master.exe")
        except ERRORS as exc:
            self.unavailable(str(exc))
            return
        message = ("Release inventory matched." if published else "Publisher unverified. Only continue if you trust this folder.")
        if QMessageBox.question(self, "LMB Native Setup",
                f"LMB {version} · Direct3D {sdk} · Experimental\n{folder}\n{message}\n\n"
                "Run this installation’s Native Setup on your original game files? "
                "Studio creates a separate direct player in your workspace without baking shaders or textures. "
                f"The original launcher is unchanged. Gameplay is unconfirmed.\n{space}",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return

        def prepare(stop):
            title = source_title(self.home, layered=True)
            path = moonshot.prepare(reviewed, title, consent=True, cancelled=stop)
            inspect_selected(path, cancelled=stop, expected_family="moonshot")
            return [path], [], []

        self.start_scan("Preparing a separate LMB direct player…", prepare, lambda: self.folder_scanned(folder))

    def use_saved(self,*_):
        if self.worker:
            return
        if self.key not in self.rows or self.rows[self.key].get("runner_update"):
            if self.check_saved_update(self.key):
                return
        if self.key in self.rows:
            self.manual = None
            self.render()
            self.begin_setup()

    def open_alternate(self):
        row = self.rows.get(self.key, {})
        if self.worker or not row.get("original_vfs") or row["pairing_status"] != "verified":
            return
        key = self.key
        self.set_busy("Checking the original installation for a separate profile…")
        self.worker = Work(self, lambda: runners.add_alternate(key))
        self.worker.finished.connect(self.alternate_opened)
        self.worker.start()

    def alternate_opened(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.set_busy("")
        if worker.error:
            self.render()
            self.warning.setText("Could not open a separate profile. " + worker.error.splitlines()[0])
            self.warning.show()
            self.fit()
            return
        self.auto_pending = self.preparation_chain = False
        self.manual = None
        self.goto(SELECT)
        self.select(worker.result)
        if self.key != worker.result or self.key not in self.rows:
            self.unavailable("Separate profile unavailable. Reconnect the original installation and rescan.")
            return
        self.begin_setup()

    def manual_release_check(self):
        """Keep independent checks available for offline use."""
        row = self.rows.get(self.key)
        if self.worker or not row or not row.get("reviewable"):
            return
        family = row["identity"].family
        archive = None
        if not adapters.adapter(family).components:
            choice = QMessageBox(self)
            choice.setWindowTitle("Verify this installation")
            choice.setText("Which file has a published SHA-256?")
            offline = choice.addButton("Verify local ZIP", QMessageBox.AcceptRole)
            manual = choice.addButton("Use EXE checksum", QMessageBox.ActionRole)
            choice.addButton(QMessageBox.Cancel)
            choice.exec()
            if choice.clickedButton() is offline:
                archive = QFileDialog.getOpenFileName(self, "Select original runner ZIP",
                    str(Path(row["path"]).parent.parent), "Runner ZIP (*.zip)")[0]
                if not archive:
                    return
            elif choice.clickedButton() is not manual:
                return
        independent, ok = QInputDialog.getText(self, "Verify original runner",
            "Paste the SHA-256 from an independent trusted source for this exact "
            + ("release ZIP. " if archive else "executable. ") +
            "Do not use a value calculated from the selected folder.")
        if ok and independent.strip():
            self.verify_release(row, independent=independent.strip(), archive=archive)

    def verify_release(self, row, *, independent="", archive=None):
        """The Verify installation action requests an automatic check, not a local approval."""
        from vehicle_runtime import runner_release
        family = row["identity"].family
        path = Path(row["path"])
        sha = row["sha256"]
        version = row["identity"].version
        self.start_scan("Checking runner files and SHA-256…", lambda cancelled: runner_release.verify(
            path, family, sha, consent=True, independent=independent, archive=archive,
            version=version, cancelled=cancelled), lambda: self.verified_release(path))

    def verified_release(self, path):
        worker, stopped = self.end_scan()
        if stopped:
            return
        if worker.error:
            self.unavailable(worker.error.splitlines()[0])
            self.details.setText(worker.diagnostics)
        else:
            self.scan_folder(str(path))

    def open_vc_runtime(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from vehicle_runtime.graphics_runtime import VC_REDIST
        if not QDesktopServices.openUrl(QUrl(VC_REDIST)):
            self.unavailable("Open the Microsoft installer at " + VC_REDIST)

    def begin_setup(self):
        """Continue only from a deliberate selection, never a speculative rescan."""
        row=self.rows.get(self.key)
        if not row or self.worker is not None:
            return
        if row.get("reviewable"):
            self.verify_release(row)
            return
        if not row.get("profile_id"):
            self.unavailable(row["identity"].message if row.get("identity") else "Unverified runner version. Choose another installation.")
            return
        if (row.get("origin_unverified") and hasattr(self.studio, "say")
                and getattr(self, "_warned_runner", None) != row["sha256"]):
            self._warned_runner = row["sha256"]
            self.studio.say(adapters.ORIGIN_WARNING, "warning")
        if row.get("native_offer") and (not row.get("native_mod") or row.get("graphics_action")):
            self.prepare_mod(row)
            return
        if row.get("native_bound") and not row.get("native_mod"):
            self.unavailable(row["error"] or "Review the installed mod in Runner setup.")
            return
        if row.get("source_build"):
            self.prepare_source(row)
            return
        if row.get("stock_target") and not row.get("support_available"):
            self.render()
            return
        if row.get("stock_target") or needs_player_setup(row):
            self.prepare_player(row)
            return
        if not runners.supports_startup(row) or row["pairing_status"] != "verified" or row["dependency_status"] in ("missing","unavailable"):
            self.unavailable(setup_blocker(row) + " Offline editing remains available.")
            return
        self.auto_pending=True
        self.requested_folder=""
        self.resource_result=self.resource_notes=""
        self.choosing_resources = False
        self.goto(DATA)
        if self.data_error:
            candidate=game_location(row, self.folder)
            if candidate:
                self.requested_folder=str(candidate)
                from resource_dialog import set_authorization_scope
                if self.layered or set_authorization_scope(self, candidate):
                    self.prepare_original(str(candidate))
                    return
                self.choose_resource_source()
            return
        self.resume_setup()

    def resume_setup(self):
        if self._native_pending:
            if not self.data_error:
                self.prepare_direct()
            return
        if self.auto_pending and not self.data_error and not self.environment_error:
            self.goto(PREPARE)
            if self.page==PREPARE:
                self.preparation_chain=True
                self.run_preparation()

    def finish_setup(self):
        if self.auto_pending and self.ready and self.page==READY and self.finish.isEnabled():
            self.auto_pending=False
            self.manage("finish")

    def unavailable(self, message):
        self.goto(SELECT)
        row = self.rows.get(self.key, {})
        # A late setup error supersedes the earlier "Compatible" summary. The
        # independent warning about an unverified origin must remain visible.
        if self.setup_status is not None and self.task in ("ready", "bind"):
            self.setup_status.setText("Review setup")
        if row.get("origin_unverified") and adapters.ORIGIN_WARNING not in message:
            message = adapters.ORIGIN_WARNING + "\n" + message
        self.warning.setText(message)
        self.warning.show()
        self.set_next_action("Verify installation" if row.get("reviewable") else
                             "Check again" if row.get("stock_target") or needs_player_setup(row) else "Choose another folder")
        self.next.setEnabled(True)

    def prepare_source(self, row):
        import threading
        from vehicle_runtime import source_player as source
        key = self.key
        target = row["stock_target"]
        sha, stock = row["sha256"], Path(row["path"])
        cached = row.get("source_cached", False)
        if not cached:
            question = QMessageBox(self)
            question.setWindowTitle("Prepare a separate player from source?")
            question.setText("Build " + description(target).partition(" ·")[0] + " on this computer?")
            question.setInformativeText(
                "Your original files stay unchanged. Studio will verify source files, download missing "
                "dependencies and build a separate player. This can take several minutes.\n\n"
                "If needed, setup installs Rust, Microsoft C++ Build Tools and the Windows SDK "
                "(several GiB, administrator permission may be required). Only continue if you accept "
                "these requirements and have permission to use the source. Review the result before enabling VISE.")
            url, original, patched = source.RECIPES[target]
            question.setDetailedText(
                f"Original: {stock}\nSHA-256 {sha}\nRevision {source.RUNNER_PROFILES[target][0]}\n"
                f"{url or source.inputs() / source.source_name(target)}\nInput tree {original}\n"
                f"Adapted tree {patched}\n{source.VISE}\n{source.AGILITY}\n"
                f"Rust {source.RUST} from rust-lang.org, Cargo dependencies from crates.io, "
                "Microsoft Build Tools from visualstudio.microsoft.com. Installed tools remain if cancelled.")
            question.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            question.setDefaultButton(QMessageBox.Cancel)
            if question.exec() != QMessageBox.Yes:
                return
        self.vise_cancel = threading.Event()
        self.set_busy("Checking the local player…")
        self.skip.setText("Cancel")
        self.skip.setEnabled(True)
        def prepare():
            if cached and not source.pointer(target).is_file():
                raise ValueError("The cached build is no longer available. Select the original folder again.")
            result = source.prepare(stock, sha, consent=True, install=not cached,
                                    progress=self.preparation_progress.emit, cancelled=self.vise_cancel.is_set)
            return key, stock, sha, result
        self.worker = Work(self, prepare)
        self.worker.finished.connect(self.source_finished)
        self.worker.start()

    def source_finished(self):
        worker, self.worker = self.worker, None
        stopped = self.vise_cancel.is_set()
        self.vise_cancel = None
        worker.deleteLater()
        self.skip.setText("Close")
        self.set_busy("")
        self.select(self.key)
        if stopped:
            return
        if worker.error:
            self.unavailable("Preparation stopped. " + worker.error.splitlines()[0])
            self.details.setText(worker.diagnostics)
            return
        key, stock, sha, result = worker.result
        row = self.rows.get(key, {})
        if (self.key != key or row.get("path") != str(stock) or row.get("sha256") != sha
                or row.get("stock_target") != result["target"]):
            self.unavailable("Selection changed. Choose the original folder again.")
            return
        self.prepare_player(row, result)

    def _review_install(self, row, *, mod):
        try:
            dialog = RunnerInstall(self, row, mod=mod)
        except ERRORS as exc:
            self.unavailable("Check your saved installation and rescan. " + str(exc))
            return None
        try:
            if dialog.exec() == QDialog.Accepted and dialog.install.isEnabled():
                return dialog.mod, dialog.layered
        finally:
            dialog.deleteLater()
        return None

    def prepare_mod(self, row):
        """One scoped trust decision, then the ordinary resource and pairing checks."""
        import threading
        from vehicle_runtime import mod_service
        pair = row["native_offer"]
        key = self.key
        repair = bool(row.get("native_repair"))
        if repair or row.get("graphics_action") or not row.get("native_approved"):
            result = self._review_install(row, mod=True)
            if result is None:
                return
            mod, layered = result
            if not mod:
                self.goto(SELECT)
                self._start_player(row, layered)
                return
        self.vise_cancel = threading.Event()
        self.set_busy("Checking the runner and its mods folder…")
        self.skip.setText("Cancel")
        self.skip.setEnabled(True)
        self.worker = Work(self, lambda: mod_service.setup(
            key, Path(pair["path"]), pair["runner"], reviewed=pair, repair=repair,
            progress=self.preparation_progress.emit, cancelled=self.vise_cancel.is_set))
        self.worker.finished.connect(self.player_finished)
        self.worker.start()

    def remove_mod(self):
        from vehicle_runtime import mod_service
        key = self.key
        if self.worker or not self.rows.get(key, {}).get("native_bound"):
            return
        choice = QMessageBox.question(self, "Remove Vehicle Forge integration",
            "Remove the verified Vehicle Forge plugin and its generated files? The normal launcher "
            "will no longer load these add-ons. Your projects, packages and other mods will stay.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if choice == QMessageBox.Yes:
            self.set_busy("Removing the Vehicle Forge integration…")
            self.worker = Work(self, lambda: mod_service.remove(key))
            self.worker.finished.connect(lambda: self.integration_finished("remove_mod"))
            self.worker.start()

    def prepare_player(self, row, build=None):
        from vehicle_runtime import managed_player, player, player_component
        path, sha = Path(row["path"]), row["sha256"]
        key = self.key
        target = row.get("stock_target")
        self.goto(SELECT)
        direct = bool(row.get("prepare_original"))
        layered = False
        archive = row.get("runner_component")
        pin = player_component.available(target) if archive else None
        if archive and (not pin or pin.archive != archive or build):
            self.unavailable("Player availability changed. Rescan the original folder.")
            return
        # Automatic setup is limited to the supported, separate managed player.
        # Alternate runtimes, developer builds and changes to originals keep their own review.
        prepare_managed = (self.automatic and getattr(self,"_selected_for_setup",None) == self.key
                           and target and direct and row.get("support_available")
                           and row.get("required_layered") is None and not (build or archive)
                           and not row.get("native_bound") and not row.get("native_unavailable")
                           and not row.get("installation_issue"))
        if prepare_managed and row.get("origin_unverified"):
            prepare_managed = False
        if prepare_managed:
            record = load(runners.directory(key) / "runner.json")
            prepare_managed = "managedSourceSha256" not in record or record.get("layeredVfs") is True
        if prepare_managed:
            layered = True
        elif target and direct and not archive and not build:
            if not row.get("support_available"):
                self.unavailable(setup_blocker(row))
                return
            result = self._review_install(row, mod=False)
            if result is None:
                return
            _, layered = result
        elif target or not approval(path, sha):
            question = QMessageBox(self)
            if target:
                folder = managed_player.folder_for(key)
                if not build and not row.get("support_available"):
                    self.unavailable(setup_blocker(row))
                    return
                question.setWindowTitle("Prepare a private player?")
                runner_name = description(target).partition(" ·")[0]
                question.setText(f"Set up {runner_name} with original VISE 0.9.7?")
                message = ("Studio prepares a separate player from verified local files. "
                           "Your original files stay unchanged. Saves and vehicles use separate space.")
                if direct:
                    reason = row.get("native_unavailable") or row.get("native_note", "")
                    message = ("Studio keeps a separate player and leaves the original files unchanged.\n"
                               + runner_space.managed_space(self.home, key, self.folder, row))
                    if adapters.is_darner(target):
                        message += " Generated native files and shader caches may need more space."
                    if reason:
                        message = reason + "\n" + message
                    if row.get("origin_unverified"):
                        message = adapters.ORIGIN_WARNING + "\n" + message
                    if row.get("runner_update"):
                        message += " Studio will keep the installed vehicles and a recovery copy of the previous player."
                    details = (f"Original: {path}\nSHA-256 {sha}\nPrivate copy: {folder}\n"
                               "The original program stays byte-identical. No compiler is required.\n")
                else:
                    host = pin.host if pin else (build["host"] if build else managed_player.host_hash(target))
                    details = (f"Original: {path}\nSHA-256 {sha}\nPrivate player: {folder}\n"
                               f"SHA-256 {host}\n")
                if pin:
                    message = ("Studio will verify the separate player and set up VISE. "
                               "Your original installation stays unchanged.")
                    if pin.url:
                        message += f" Missing player files will be downloaded ({pin.size / 1024**2:.1f} MiB)."
                    from vehicle_runtime.source_player import AGILITY
                    message += " Missing Direct3D files may require a 33.4 MiB download from Microsoft."
                    details += f"Graphics runtime: {AGILITY}\n"
                    details += (f"Player package: {pin.url or player_component.filename(target)}\n"
                                f"SHA-256 {pin.archive}\n")
                    if pin.corresponding_source:
                        details += f"Corresponding source: {pin.corresponding_source}\n"
                if build:
                    message = ("Allow this verified player with the six original VISE files? "
                               "Your original installation stays unchanged.")
                    details += f"Recipe {build['recipe']}\nRuntime inventory {build['manifest']}\n"
            else:
                question.setWindowTitle("Allow VISE for this runner?")
                question.setText("Allow original VISE 0.9.7 for this adapted runner? Use a dedicated folder without other plugins.")
                message = f"{path}\nYour runner stays unchanged. Developer diagnostics stay off."
                details = f"Host SHA-256 {sha}\n"
            url, runtime_note = runner_space.runtime_source(False)
            question.setTextFormat(Qt.PlainText)
            question.setInformativeText(message + "\n" + runtime_note)
            question.setDetailedText(details + f"{url}\nZIP SHA-256 {player.PIN}\n" +
                                     "\n".join(f"{k}  {v}" for k, v in player.UPSTREAM_097.items()))
            question.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            if row.get("origin_unverified"):
                question.button(QMessageBox.Yes).setText("Trust && Install")
            question.setDefaultButton(QMessageBox.Cancel)
            if question.exec() != QMessageBox.Yes:
                return
        self._start_player(row, layered, build)

    def _start_player(self, row, layered, build=None):
        import threading
        from vehicle_runtime import managed_player, player
        path, sha = Path(row["path"]), row["sha256"]
        key = self.key
        target = row.get("stock_target")
        direct = bool(row.get("prepare_original"))
        archive = row.get("runner_component")
        self.vise_cancel = threading.Event()
        self.set_busy("Checking Vise Forge…" if layered else "Checking VISE 0.9.7…")
        self.skip.setText("Cancel")
        self.skip.setEnabled(True)
        def install():
            options = dict(consent=True, progress=self.preparation_progress.emit,
                           cancelled=self.vise_cancel.is_set)
            if target:
                if build:
                    options["source_build"] = build["host"]
                if archive:
                    options["component"] = archive
                if direct:
                    options["original_vfs"] = True
                    if layered:
                        options["layered"] = True
                managed_player.prepare(key, path, sha, **options)
            else:
                player.activate(path, sha, **options)
        self.worker = Work(self, install)
        self.worker.finished.connect(self.player_finished)
        self.worker.start()

    def player_finished(self):
        worker, self.worker = self.worker, None
        self.vise_cancel = None
        worker.deleteLater()
        self.skip.setText("Close")
        self.set_busy("")
        if not worker.error and self.rows.get(self.key, {}).get("runner_update"):
            self.manual = runners.saved_target(self.key)
        self.select(self.key, current_only=True)
        if worker.error:
            row = self.rows.get(self.key, {})
            self.unavailable(setup_blocker(row) if player_runtime_blocked(row) else
                             "Player setup stopped. " + worker.error.splitlines()[0])
            self.details.setText(worker.diagnostics)
        else:
            self.begin_setup()

    def resume_authorized(self, checked):
        if checked and self.requested_folder and not self.worker:
            self.prepare_original(self.requested_folder)
    def select_pair(self):
        # Re-read the destination profile on selection. A copy does not inherit approval.
        self.select(self.pair_key)

    def goto(self, page):
        if page==SELECT:
            self.completed_tasks.clear()
            self.show_operation("Ready to prepare.")
        self.page = page
        if not self.advanced.isHidden():
            self.toggle()
        self.scroll.verticalScrollBar().setValue(0)
        self.render()

    def previous(self):
        self._native_pending = None
        self.auto_pending=False
        self.preparation_chain=False
        self.goto(SELECT if self.automatic else self.page-1)

    def summary(self, rows):
        self.setup_status = None
        while self.grid.count():
            old = self.grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for index,(caption,value) in enumerate(rows):
            caption_label = text(caption)
            caption_label.setWordWrap(False)
            self.grid.addWidget(caption_label,index,0,Qt.AlignTop)
            if caption=="Executable" and Path(value).is_absolute():
                executable = PathLabel(value, Path(value).name)
                executable.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.grid.addWidget(executable,index,1)
                continue
            if caption in ("Location","Original game files","Modded game environment","Mods folder") and Path(value).is_absolute():
                self.grid.addWidget(PathLabel(value),index,1)
                continue
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            label.setText(str(value))
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.grid.addWidget(label,index,1)
            if caption == "Status":
                self.setup_status = label
        self.card.setVisible(bool(rows))

    def selected_resources(self):
        return resources(self.home, layered=True) if self.layered else resources(self.home)

    def render(self):
        row = self.rows.get(self.key)
        # Re-evaluate the startup requirements when switching profiles in either direction.
        layered = bool(self._native_pending or (row and (row.get("layered_vfs") is True or runner_space.is_mod(row))))
        if self.layered != layered:
            self.layered = layered
            self.folder, self.data_error = self.selected_resources()
            self.requested_folder = self.resource_notes = self.resource_result = ""
            self.choosing_resources = False
            self.permission_controls.setVisible(not layered)
        profile = row["profile_id"] if row else None
        different = bool(row and profile and self.manual and self.manual!=profile)
        conflict = bool(different and runners.supports_startup(row))
        known = runners.supports_startup(row) and row["recognized"]
        binding = ""
        if self.key:
            cfg = runners.directory(self.key)/"multi-host.json"
            if cfg.is_file():
                try:
                    binding = load(cfg)["arguments"][1]
                except ERRORS:
                    binding = "Unreadable binding"
        self.task = task_for(row, binding)
        native = bool(row and row.get("native_mod"))
        mod_route = bool(self._native_pending or runner_space.is_mod(row))
        self.environment_error = deployment_error(self.folder) if not mod_route and not binding and not self.data_error else ""
        target=self.manual or profile
        self.needs_overlay=False
        if (not mod_route and not binding and not self.data_error and self.folder and target in RUNNER_PROFILES
                and target!="larp-city" and not (row and row.get("original_vfs"))):
            try:
                self.needs_overlay=bool(self.environment_error or
                    Path(self.folder).stat().st_dev!=workspace_paths.root(self.home).stat().st_dev)
            except OSError:
                self.needs_overlay=bool(self.environment_error)
            if self.needs_overlay:
                self.environment_error=""
                if not row or not row.get("startup_archive_overlay"):
                    self.task="source"
        self.switch_shared.setVisible(bool(binding and known))
        if binding and known:
            try:
                old=load(cfg)
                self.switch_shared.setEnabled((not old.get("sharedGameSource") or
                    (row.get("startup_archive_overlay") and not old.get("archiveOverlay"))) and not self.data_error and not conflict)
            except ERRORS:
                self.switch_shared.setEnabled(False)
        self.manual_binding.setEnabled(self.task=="bind" and not self.data_error and not conflict)
        self.ready = (known and not conflict and not self.data_error and self.task=="ready"
                      and not (row and row.get("graphics_action")))
        # Before Native Setup the launcher has no playable executable yet.
        if conflict or (not row and not (self._native_pending and self.page == DATA)):
            self.page = SELECT
        elif self.page==PREPARE and self.data_error:
            self.page = DATA
        elif self.page==READY and not self.ready:
            self.page = SELECT if conflict or not known else DATA if self.data_error else PREPARE
        self.heading.setText(TITLES[self.page])
        symbol = ("folder", "cube", "settings", "check")[self.page]
        self.page_icon.setPixmap(design.icon(symbol, design.COLORS["accent"]).pixmap(design.XL, design.XL))
        self.choose_exe.setVisible(self.page == SELECT)
        if not self.automatic:
            self.skip.setText("Work offline" if self.page == SELECT and not row and not self.studio.isVisible() else "Close")
        if self.automatic:
            self.skip.setText("Work offline" if self.page==SELECT and not row else "Close")
            self.skip.setVisible(self.page!=READY)
            profiles=self.combo.count()>1 or bool(self.rows.get(runners.REFERENCE,{}).get("abi"))
            self.combo.setVisible(profiles)
            self.picker.layout().itemAtPosition(0,0).widget().setVisible(profiles)
        for i,label in enumerate(self.steps):
            fg_key, bg_key = (("dark", "accent") if i == self.page else
                              ("accent", "selected") if i < self.page else ("muted", "raised"))
            fg, bg = design.COLORS[fg_key], design.COLORS[bg_key]
            label.setText(f"{i+1}  {('Runner','Game files','Prepare','Ready')[i]}" + ("  ✓" if i<self.page else ""))
            label.setStyleSheet(f"background:{bg};color:{fg};font-weight:600;padding:4px 0;border-radius:4px")
        self.picker.setVisible(self.page == SELECT and bool(row or not self.automatic or not self.combo.isHidden()))

        self.back.setVisible(self.page in (DATA,PREPARE))
        self.change.setVisible(self.page==READY)
        self.can_activate = bool(row and self.key) and not conflict
        self.active.setEnabled(self.can_activate)
        self.active.setText("Save for setup only" if row and not known else "Set active runner")
        self.pair_key = None
        if row and self.page==SELECT and (not known or conflict):
            matches = [(r["sha256"] != row["sha256"], bool(r["error"]), k)
                       for k,r in self.rows.items() if k != self.key
                       and runners.supports_startup(r) and r["pairing_status"] == "verified"
                       and (r["profile_id"] == self.manual if self.manual else r["sha256"] == row["sha256"])]
            if matches:
                self.pair_key = min(matches)[2]
        self.use_pair.setVisible(bool(self.pair_key))
        if self.pair_key:
            self.use_pair.setToolTip(self.rows[self.pair_key]["path"])
        self.active.setVisible(self.page==SELECT and (self.key!=self.studio.runner_key or bool(row and self.manual)))
        self.finish.setEnabled(self.ready)
        self.finish.setVisible(self.page==READY)
        self.next.setVisible(self.page!=READY)
        self.next.setEnabled(True)
        self.accept_version.setVisible(different)
        self.manual_checksum.setVisible(bool(self.page == SELECT and row and row.get("reviewable")))
        self.more.setVisible(self.page!=DATA)
        if self.page==DATA:
            self.advanced.hide()
        self.update_disclosure()
        for action,control in self.maintenance.items():
            control.setEnabled(action=="folder" or bool(self.key and (
                action in ("open","check") or self.key!=runners.REFERENCE)))
        bound_mod = bool(row and row.get("native_bound"))
        self.maintenance["remove"].setEnabled(bool(self.key and not bound_mod and self.key not in (self.studio.runner_key,runners.REFERENCE)))
        self.remove_integration.setVisible(bound_mod and self.page in (SELECT, READY))
        relevant={SELECT:("folder","open","edit","remove","check"),
                  DATA:(),PREPARE:("check","restore"),
                  READY:("open","edit","check","restore")}
        for action,control in self.maintenance.items():
            visible = action in relevant[self.page] and bool(row or self.key not in (None, runners.REFERENCE))
            if action=="restore":
                visible = bool(visible and row and not row.get("player_eligible") and
                               (runners.directory(self.key)/"Backups/latest.json").is_file())
            control.setVisible(visible)
        self.manual_binding.setVisible(not mod_route and self.page==PREPARE and self.task=="bind")
        direct = bool(row and row.get("original_vfs"))
        alternate = (direct and not conflict and row["pairing_status"] == "verified"
                     and not adapters.is_darner(profile)
                     and (native or row.get("native_primary") or not adapters.dynamic(profile)))
        caption = ("Separate VISE 0.9.7 profile…" if self.layered else
                   f"Separate {FORGE_NAME} profile…")
        if native:
            caption = "Separate managed profile…"
        elif row and row.get("native_primary"):
            caption = "Return to mods profile…"
        for control in (self.alternate, self.resource_alternate):
            control.setText(caption)
            control.setToolTip("Open or create a separate profile for this installation. "
                               "Your current profile stays unchanged.")
        if adapters.direct_title(profile) or self._native_pending:
            alternate = False
        self.alternate.setVisible(alternate)
        self.resource_alternate.setVisible(bool(alternate and self.data_error))
        self.switch_shared.setVisible(self.page==READY and bool(binding and known) and not direct)
        self.shortcut.setVisible(bool(direct and not native and self.ready and binding and self.page in (SELECT, READY)))
        self.resource_controls.setVisible(self.page==DATA)
        self.details.setVisible(bool(row))
        self.details.setText(format_status(row)+"\n"+row["limitations"] if row else "No verified installation selected.")
        warning = ""
        title = "Continue"
        values = []
        release = profile_caption(row) if profile else "Version unverified"
        if self.page==SELECT:
            hint = "Select the installed runner folder. Studio checks its files and available installation methods."
            self.browse.setText("Change runner folder…")
            if row:
                status = ("Build target mismatch" if conflict and profile else
                          "Repair integration" if row.get("native_repair") else
                          "Connected via mods" if native else
                          "Native mods available" if row.get("native_offer") else
                          "Check local runner files" if row.get("installation_issue") or player_runtime_blocked(row) else
                          "Saved player available" if row.get("source_build") and row.get("source_cached") else
                          "Local build available" if row.get("source_build") else
                          "Private player available" if row.get("support_available") else
                          "Offline editing only" if row.get("stock_target") else
                          "Choose an adapted runner" if not known and not needs_player_setup(row) else
                          "Setup available" if row.get("origin_unverified") and self.task in ("ready", "bind") else
                          "Compatible" if self.task in ("ready","bind") else
                          "Preparation needed")
                values = [("Detected runner",release), ("Location", str(Path(row["path"]).parent)),
                          ("Status","Version unverified" if not profile else status)]
                self.details.setText(self.details.text() + "\nExecutable  " + row["path"] +
                                     "\nArchitecture  " + (executable_architecture(row["path"]) or "Unverified"))
                if conflict and profile:
                    warning = runners.target_error(self.manual,row)
                    if self.pair_key:
                        warning += "\nVerified alternative: "+self.rows[self.pair_key]["path"]
                    self.next.setEnabled(False)
                elif row.get("stock_target"):
                    hint = setup_blocker(row)
                    title = "Check and prepare"
                elif not known or player_runtime_blocked(row):
                    warning = ("Original VISE 0.9.7 is required." if needs_player_setup(row)
                               else setup_blocker(row) if profile else "Choose a supported adapted runner.")
                elif self.ready:
                    title = "Continue"
            else:
                hint = "Select the folder containing an existing supported runner."
                title = "Select runner folder…"
        elif self.page==DATA:
            hint = "Select your original game folder."
            selected=self.requested_folder or self.folder
            values = [("Runner", release), ("Original game files",selected or "No folder selected"),
                      ("Mods folder",row["native_offer"]["mods"]) if native else
                      ("Modded game environment",binding or ("Unavailable on this filesystem" if self.environment_error else "Will be prepared automatically"))]
            if self._native_pending:
                values = [("Runner", "LMB Native Setup"), ("Original game files", selected or "No folder selected")]
            self.resource_status.setVisible(bool(selected or self.resource_result or self.choosing_resources or not self.data_error))
            self.resource_choose.setVisible(bool(selected))
            self.resource_manual.setVisible(not self.layered and bool(selected) and not self.needs_export())
            self.resource_details.setVisible(bool(self.resource_notes))
            if self.choosing_resources:
                hint = "Check the selected game folder and choose how to prepare its resources."
                title = "Use clear files only"
                self.resource_status.setText(
                    "Allow local processing, use clear files only, or select an authorized META/XML file."
                    if self.authorization.isEnabled() else
                    "For protected inputs, select an existing authorized META/XML file.")
            elif self.data_error:
                title = "Select META/XML file…" if self.needs_export() else (
                    "Retry" if self.requested_folder else "Select original game files…")
                self.resource_status.setText(self.resource_result or
                    ("Select the original game directory to prepare its required resources." if not selected
                     else "Check the selected game folder and retry." if self.layered
                     else "Required resources need attention. Retry or select an existing META/XML file."))
                warning = self.data_error.splitlines()[0] if selected or "reconnect" in self.data_error.casefold() else ""
            else:
                self.resource_status.setText(self.resource_result or "Existing resources detected. Resources ready ✓")
                if self.environment_error:
                    hint = "Game resources are verified. You can close setup and compile vehicles locally. Installation requires a compatible modded game environment."
                    warning = self.environment_error
                    self.next.setEnabled(False)
                else:
                    hint = "Game resources are verified. Continue to prepare your runner."
        elif self.page==PREPARE:
            hint = "Only missing components need preparation."
            values = [("Runner",release),("Add-on support","Verified" if known else "Needs preparation"),
                      ("VISE runtime","Verified pair" if row and row["pairing_status"]=="verified" else "Requires attention"),
                      ("Runtime",row["dependency_status"].replace("-"," ").capitalize() if row else "Pending")]
            title = "Continue" if self.task=="ready" else "Prepare" if self.task!="check" else "Check again"
            warning = {"source":"Choose a compatible adapted runner folder.",
                       "repair":"Select a separate folder with a compatible VISE setup.",
                       "runtime":"Your runner is incomplete. Select another installation.",
                       "bind":"Studio will connect the original game to the mod." if native else "Studio will prepare the private game environment.",
                       "check":(row["error"] or row["runtime_recovery"]) if row else ""}.get(self.task,"")
            if self.environment_error:
                warning = self.environment_error
                self.next.setEnabled(False)
            elif self.task == "bind":
                hint, warning = warning, ""
        else:
            hint = ("This installation is active. You can now import a vehicle."
                    if self.key == self.studio.runner_key else "Finish to use this runner in Studio.")
            try:
                models = [r["modelId"] for r in library.discover(runners.directory(self.key))]
                count = f"{len(models)} installed" if models else "None installed"
                self.details.setText(self.details.text()+"\nInstalled vehicles · "+", ".join(models))
            except ERRORS as exc:
                count = "Unavailable"
                warning = str(exc)
                self.finish.setEnabled(False)
            values = [("Runner",release), ("Location",str(Path(row["path"]).parent)), ("Vehicles",count)]
        if self.automatic and self.page==SELECT:
            if not row:
                self.heading.setText("Connect your game")
                hint = "Choose the folder you launch the game from."
                warning = ""
                if self.key and self.key!=runners.REFERENCE:
                    self.heading.setText("Runner unavailable")
                    hint = "Reconnect the drive and select the runner folder again. If you moved it, choose its new location."
                    warning = "Studio couldn’t verify the saved installation. Your current selection is unchanged."
            else:
                hint = setup_blocker(row) if row.get("stock_target") else "Choose a saved installation or select another folder."
                title = "Use runner" if self.ready else "Check and prepare"
            self.active.hide()
        if self.page == SELECT and row and row.get("required_layered") is not None:
            version = FORGE_NAME if row["required_layered"] else "VISE 0.9.7"
            hint = f"Separate profile for {version}. Review its pairing before setup."
        if self.page == SELECT and row and (
                (row.get("stock_target") and not (row.get("support_available") or row.get("source_build"))) or
                (not row.get("stock_target") and (player_runtime_blocked(row) or (not known and not needs_player_setup(row))))):
            title = "Choose another folder"
        if self.page == SELECT and row:
            evidence = row.get("identity")
            if evidence and not profile:
                values[0] = ("Detected runner", evidence.title)
                values[-1] = ("Status", row["compatibility_state"])
                warning = evidence.message
                if row.get("reviewable"):
                    title = "Verify installation"
                    values[-1] = ("Status", row["compatibility"])
                    warning = "Studio checks official SHA-256 values automatically. No local files are uploaded."
                hint = "Version information is unverified. Studio checks the files again on rescan."
                self.details.setText(f"{evidence.title} · {evidence.source or 'No reliable product evidence'}"
                                     f"\nExecutable SHA-256 · {row['sha256']}\nNo verified startup or component pairing.")
            elif row.get("installation_issue"):
                title = "Retry setup"
                hint = "Studio needs the original runner files to prepare a private copy with Vise Forge."
                warning = row["installation_issue"]
            elif (profile or "").startswith("pascalvodka-"):
                values[0] = ("Detected runner", release)
            if row.get("compatibility") and profile:
                if row.get("runner_update") and not row.get("installation_issue"):
                    title = "Review update"
                    status = "Runner update available"
                values[-1] = ("Status", status)
                self.details.setText(self.details.text() + "\nCompatibility · " + row["compatibility"])
        if row and row.get("native_repair") and self.page == SELECT and not conflict:
            title = "Review and repair" if row.get("native_offer") else "Check again"
            warning = row["error"]
        elif native and self.page in (SELECT, READY) and not conflict:
            hint = "Keep mods enabled when you play." if self.ready else "Connect your game folder."
        elif row and row.get("native_unavailable") and self.page == SELECT and not conflict:
            hint = "This installation needs a separate player."
        if row and self.page == SELECT and profile and not conflict:
            if row.get("native_offer") and not (native or row.get("native_repair") or row.get("installation_issue")):
                hint = "Install Vehicle Forge in the mods folder."
            elif row.get("prepare_original") and not row.get("native_offer") and row.get("support_available"):
                hint = "This installation needs a separate player."
            if row.get("required_layered") is not None:
                hint = f"Separate profile for {version}."
            if not self.combo.isHidden() and self.combo.currentText().startswith(values[0][1]):
                values.pop(0)
        if row and row.get("graphics_action") and row.get("native_offer") and self.page == SELECT and not conflict:
            hint = row["graphics_action"]
            if row.get("native_mod"):
                title = "Repair Direct3D"
        if row and known and self.page == READY:
            values.append(("Installation", runner_space.method(row)))
        if row and profile and self.page in (SELECT, READY):
            origin = origin_status(row)
            if origin:
                values.append(("Origin", origin.partition(" ·")[0]))
            if row.get("compatibility") == "Experimental" and not row.get("origin_unverified"):
                values.append(("Compatibility", "Experimental"))
        if row and row.get("origin_unverified"):
            message = ("Publisher unverified. Gameplay unconfirmed." if self.page == READY else
                       "Runner origin unverified. Gameplay unconfirmed.")
            warning = "\n".join(filter(None, (message, warning)))
        if row and not conflict and (mod_route or row.get("prepare_original") or row.get("original_vfs")):
            if self.page in (SELECT, DATA) and not self.choosing_resources:
                folder = self.requested_folder or self.folder
                storage = (runner_space.mod_space(row) if mod_route else
                           runner_space.managed_space(self.home, self.key, folder, row, bound=bool(binding)))
                self.details.setText(self.details.text() + "\n" + storage)
                if self.page == DATA and not mod_route and not binding and folder:
                    amount, _, _ = runner_space.archive_plan(self.home, self.key, folder, row)
                    if amount:
                        values.append(("Required space", runner_space.compact(amount)))
        if row and row.get("native_unavailable"):
            self.details.setText(self.details.text() + "\n" + row["native_unavailable"])
        dependency = (row or {}).get("system_dependency", "")
        self.vc_repair.setVisible(self.page == SELECT and "Visual C++" in dependency)
        if dependency and self.page == SELECT and not conflict:
            warning = dependency
            hint = "Rescan after repairing the runtime."
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint) and not (self.page == DATA and self.choosing_resources))
        self.progress_panel.setVisible(self.page==PREPARE)
        if self.page==PREPARE:
            self.update_progress()
        self.summary(values)
        self.warning.setText(warning)
        self.warning.setVisible(bool(warning))
        self.set_next_action(title)
        if self.isVisible():
            QTimer.singleShot(0,self.fit)

    def set_next_action(self, title):
        self.next.setText(title)
        choose_folder = self.page == SELECT and (self.key not in self.rows or title == "Choose another folder")
        self.browse.setVisible(self.page == SELECT and not choose_folder)
        self.next.setIcon(design.icon("folder" if choose_folder else "chevron-right", design.COLORS["dark"]))
        self.next.setToolTip("Choose the runner folder. Studio checks for official checksums and prepares "
                             "Vise Forge for compatible runners." if choose_folder else "")

    def needs_export(self):
        return bool(not self.layered and self.requested_folder and self.data_error == EXPORT_REQUIRED
                    and not self.choosing_resources)

    def advance(self):
        if self.page==SELECT:
            if self.key not in self.rows:
                self.browse_folder()
                return
            if self.rows[self.key].get("installation_issue"):
                # Re-read the same installation after a repair. Do not silently switch profiles.
                self.select(self.key)
                self.begin_setup()
            elif self.next.text()=="Choose another folder":
                self.browse_folder()
            else:
                self.begin_setup()
        elif self.page==DATA:
            if self.needs_export():
                self.choose_manual_xml()
            elif self.choosing_resources or self.data_error:
                if self.requested_folder:
                    self.clear_requested = True
                    self.prepare_original(self.requested_folder)
                else:
                    self.choose_original()
            elif not self.environment_error:
                self.goto(PREPARE)
        elif self.page==PREPARE:
            self.preparation_chain=True
            self.run_preparation()

    def run_preparation(self):
        if self.page!=PREPARE or self.worker is not None or self.environment_error:
            return
        if self.ready:
            self.complete(*PREPARATION_TASKS)
            self.preparation_chain=False
            self.goto(READY)
            self.finish_setup()
            return
        previous=self.task
        if previous!="source":
            self.complete("sources","tools","host")
        if previous in ("runtime","bind"):
            self.complete("components")
        if previous=="bind":
            self.complete("pair")
        if previous in ("source","repair","runtime"):
            self.unavailable("This installation cannot be used. Choose a complete adapted runner folder.")
            return
        elif previous=="bind":
            self.prepare_environment()
        else:
            self.refresh_status()
        if self.worker is None and not (getattr(self,"watch",None) and self.watch.isActive()):
            self.continue_preparation(previous)

    def continue_preparation(self, previous, success=True):
        if success and self.page==READY:
            self.finish_setup()
            return
        if not success or self.task==previous:
            self.preparation_chain=False
            self.show_operation("Preparation paused. Review the message and select Prepare to retry.")
            return
        if self.preparation_chain and self.page==PREPARE:
            QTimer.singleShot(0,self.run_preparation)

    def bind_existing(self):
        if not self.key or self.data_error or self.task!="bind":
            QMessageBox.warning(self,"Game environment","Select a verified runner and prepare the original game files first.")
            return
        path=QFileDialog.getOpenFileName(self,"Select the executable in your existing modded environment","","Windows programs (*.exe)")[0]
        if path:
            try:
                from vehicle_runtime.game_environment import ensure_idle
                ensure_idle(self.key)
                runners.configure(self.key,path)
                self.refresh_status()
            except ERRORS as exc:
                QMessageBox.warning(self,"Cannot use modded game environment",str(exc))

    def prepare_environment(self, *, replace=False):
        from vehicle_runtime import game_environment
        key=self.key
        if self.rows.get(key, {}).get("native_mod"):
            from vehicle_runtime import mod_service
            self.set_busy("Connecting the original game files to the installed mod…")
            self.worker = Work(self, lambda: mod_service.bind(key, self.preparation_progress.emit))
            self.worker.finished.connect(self.environment_prepared)
            self.worker.start()
            return
        self.set_busy("Checking the game files and required disk space…")
        self.worker=Work(self,lambda:game_environment.plan(self.home,key,replace=replace))
        self.worker.finished.connect(lambda:self.environment_planned(key,replace))
        self.worker.start()

    def environment_planned(self,key,replace):
        from vehicle_runtime import game_environment
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        try:
            if worker.error:
                raise ValueError(worker.error)
            title,destination,required=worker.result
            available = runner_space.available(destination)
            if available is None or required > available:
                free = "unknown" if available is None else runner_space.size(available)
                raise ValueError(f"Required space  {runner_space.size(required)}\nAvailable space  {free}\n{destination}")
            prompt = runner_space.archive_prompt(title, destination, required, available, self.rows[key])
            ask = QMessageBox(self)
            ask.setTextFormat(Qt.PlainText)
            ask.setWindowTitle("Game files")
            ask.setText("Prepare a private game archive?" if required else "Reuse the existing game archive?")
            volume = destination.anchor or str(destination)
            ask.setInformativeText(f"Required space on {volume}   {runner_space.compact(required)}"
                                   if required else "Studio will check the files before use.")
            ask.setDetailedText(prompt)
            ask.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            ask.button(QMessageBox.Yes).setText("Prepare" if required else "Check files")
            ask.setDefaultButton(QMessageBox.Cancel)
            if ask.exec() != QMessageBox.Yes:
                self.continue_preparation("bind",False)
                return
            self.set_busy("Preparing modded game environment…")
            self.progress.setToolTip("Copying and verifying the private game archive." if required else
                                     "Checking the existing game archive for reuse.")
            self.worker=Work(self,lambda:game_environment.prepare(self.home,key,self.preparation_progress.emit,replace=replace))
            self.worker.finished.connect(self.environment_prepared)
            self.worker.start()
        except ERRORS as exc:
            self.continue_preparation("bind",False)
            QMessageBox.warning(self,"Game environment unavailable",str(exc))

    def environment_prepared(self):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        if not worker.error:
            self.complete("environment")
        self.refresh_status()
        self.continue_preparation("bind",not worker.error)
        if worker.error:
            QMessageBox.warning(self,"Game environment preparation failed",worker.error+
                                "\nCheck free space, drive access and close running games before retrying.")

    def choose_original(self):
        folder=QFileDialog.getExistingDirectory(self,"Select original game files",self.requested_folder or self.folder)
        if folder:
            self.prepare_original(folder)

    def choose_manual_xml(self):
        folder=self.requested_folder or self.folder
        if not folder:
            self.choose_original()
            return
        path=QFileDialog.getOpenFileName(self,"Select existing startup META/XML",folder,
                                        "Startup resource (*.meta *.xml *.zip);;All files (*)")[0]
        if path:
            self.prepare_original(folder,manual=path)

    def show_resource_diagnostics(self):
        dialog=QMessageBox(self)
        dialog.setWindowTitle("Resource diagnostics")
        dialog.setText(self.resource_status.text())
        dialog.setDetailedText(self.resource_notes or self.data_error)
        report=dialog.addButton("Export Diagnostic Report",QMessageBox.ActionRole)
        export=dialog.addButton("Save local diagnostics…",QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Close)
        dialog.exec()
        if dialog.clickedButton()==report:
            from support_report import preview
            preview(self.studio,details=self.resource_notes or self.data_error,parent=self)
        if dialog.clickedButton()==export:
            try:
                default=workspace_paths.root(self.home)/"resource-diagnostics.txt"
                path=QFileDialog.getSaveFileName(self,"Save detailed diagnostics locally",str(default),"Text (*.txt)",
                    options=QFileDialog.Option.DontConfirmOverwrite)[0]
                if path:
                    with Path(path).open("x",encoding="utf-8") as file:
                        file.write(self.resource_notes or self.data_error)
            except ERRORS as exc:
                QMessageBox.warning(self,"Cannot save local diagnostics",str(exc))

    def choose_resource_source(self):
        # The saved workspace status does not describe this newly selected folder.
        self.resource_notes = self.resource_result = ""
        self.choosing_resources = True
        self.render()

    def prepare_original(self,folder,*,manual=None):
        from vehicle_runtime.filesystem import require_build_volume
        self.requested_folder=str(Path(folder).resolve())
        from resource_dialog import set_authorization_scope
        if (not self.layered and not manual and not set_authorization_scope(self, folder)
                and not getattr(self, "clear_requested", False)):
            self.choose_resource_source()
            return
        self.choosing_resources = False
        self.clear_requested = False
        self.resource_notes=""
        self.resource_result=""
        try:
            require_build_volume(workspace_paths.root(self.home))
            existing,error=self.selected_resources()
            if not manual and not error and Path(existing).resolve()==Path(self.requested_folder):
                self.folder,self.data_error=existing,""
                self.resource_result="Existing resources detected. Resources ready ✓"
                self.render()
                self.resume_setup()
                return
            self.resource_manual_path=manual
            self.data_error="Preparing selected game resources."
            self.render()
            self.warning.hide()
            self.resource_status.setText("Detecting game files…")
            self.progress.setRange(0,0)
            self.completed.hide()
            self.set_busy("Detecting game files…")
            folder=self.requested_folder
            self.worker=Work(self,lambda:game_resources.detect_title(folder,require_complete=True))
            self.worker.finished.connect(self.original_detected)
            self.worker.start()
        except ERRORS as exc:
            self.resource_failure(str(exc),str(exc))

    def failure_hint(self):
        return ("Preparation failed. Check the original game folder and retry." if self.layered
                else "Preparation failed — Retry or select an existing file.")

    def resource_failure(self,message,details):
        self.choosing_resources = False
        self.progress.setRange(0,len(PREPARATION_TASKS))
        self.completed.show()
        self.set_busy("")
        self.data_error=message
        self.resource_notes=details
        self.resource_result=self.failure_hint()
        self.render()

    def original_detected(self):
        from resource_dialog import authorize_scan,scan_resources
        worker,self.worker=self.worker,None
        worker.deleteLater()
        if worker.error:
            self.resource_failure(worker.error.splitlines()[0],worker.diagnostics)
            return
        try:
            title=worker.result
            manual=self.resource_manual_path
            data=game_resources.read(self.home)
            name=data["active"] or "Default"
            vise=data["profiles"].get(name,{}).get("vise","")
            if manual or self.layered:
                auth=(None,False,False)
            else:
                from resource_dialog import set_authorization_scope
                set_authorization_scope(self, self.requested_folder)
                auth=authorize_scan(self)
            if auth is None:
                self.resource_failure("Vehicle compiler unavailable. Select Set up vehicle compiler in System and retry.","Tool preparation cancelled.")
                return
            port,authorized,_=auth
            folder=self.requested_folder
            options = {"layered": True} if self.layered else {}
            def prepare():
                return scan_resources(folder,name,vise,authorized_provider_port=port,
                    authorized_protected_read=authorized,manual_changeset=manual,
                    progress=self.preparation_progress.emit,title_hint=title,**options)
            self.resource_status.setText("Reading game resources…")
            self.set_busy("Reading game resources…")
            self.worker=Work(self,prepare)
            self.worker.finished.connect(self.original_prepared)
            self.worker.start()
        except ERRORS as exc:
            self.resource_failure(str(exc),str(exc))

    def original_prepared(self):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.progress.setRange(0,len(PREPARATION_TASKS))
        self.completed.show()
        self.set_busy("")
        folder,error=self.selected_resources()
        if worker.error:
            self.resource_notes=worker.diagnostics
            self.data_error=worker.error.splitlines()[0]
        else:
            row,notes=worker.result
            self.resource_notes="\n".join(notes)
            try:
                data=game_resources.read(self.home)
                active=data["profiles"].get(data["active"],{})
                matches=all(active.get(key,"")==row.get(key,"") for key in ("title","catalog","changeset"))
            except ERRORS as exc:
                matches=False
                self.resource_notes+="\n"+str(exc)
            if not matches or "Preparation failed. Profile unchanged." in notes or error or not folder or Path(folder).resolve()!=Path(self.requested_folder):
                if not row.get("title"):
                    self.data_error="No compatible game executable found. Select the folder containing the supported original game files."
                elif not self.layered and not row.get("changeset") and EXPORT_REQUIRED in notes:
                    self.data_error=EXPORT_REQUIRED
                elif not self.layered and not row.get("changeset"):
                    reason=next((n for n in notes if n.startswith("Could not prepare the stock startup META/XML:")),"Startup META/XML could not be verified.")
                    self.data_error=reason.splitlines()[0]+" Retry or select an existing verified file."
                elif not row.get("catalog"):
                    reason=next((n for n in notes if n.startswith("Could not prepare the component catalog:")),"Component catalog could not be prepared.")
                    self.data_error=reason.splitlines()[0]+" Check the original game files and resource diagnostics."
                else:
                    self.data_error=error or "Required resources could not be verified. Check resource diagnostics and retry."
            else:
                self.folder,self.data_error=folder,""
        if self.needs_export():
            self.resource_result="Offline editing remains available."
        else:
            self.resource_result=(self.failure_hint() if self.data_error
                                  else "Resources ready ✓")
        self.select(self.key, current_only=True)
        self.resume_setup()

    def refresh_status(self):
        self.folder, self.data_error = self.selected_resources()
        self.select(self.key, current_only=True)
        if self.ready:
            self.complete(*PREPARATION_TASKS)
            self.goto(READY)

    def update_progress(self):
        count=len(self.completed_tasks)
        self.progress.setValue(count)
        names=[label for key,label in PREPARATION_TASKS.items() if key in self.completed_tasks]
        summary = f"{count} of {len(PREPARATION_TASKS)} steps complete"
        self.completed.setText(summary)
        self.completed.setToolTip("\n".join(names))

    def complete(self, *tasks):
        self.completed_tasks.update(tasks)
        self.update_progress()

    def show_operation(self, message):
        self.operation.setText(message)

    def set_busy(self, message):
        self.progress_panel.setVisible(bool(message) or self.page==PREPARE)
        self.scroll.widget().setEnabled(not message)
        self.active.setEnabled(not message and getattr(self, 'can_activate', False))
        for control in (self.skip,self.next,self.finish,self.back,self.change,self.shortcut,self.choose_exe):
            control.setEnabled(not message)
        if message:
            self.show_operation(message)
        elif self.page!=PREPARE:
            self.progress_panel.hide()

    def reject(self):
        if self.vise_cancel is not None:
            self.vise_cancel.set()
        elif self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)

    def save_shortcut(self):
        if self.worker:
            return
        from PySide6.QtCore import QStandardPaths
        from vehicle_runtime.launcher_link import save_play_shortcut
        key = self.key
        folder = QFileDialog.getExistingDirectory(self, "Save Play shortcut for this runner",
                    QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        if not folder:
            return
        self.link_result.hide()
        self.set_busy("Saving Play shortcut…")
        self.worker = Work(self, lambda: save_play_shortcut(key, Path(folder)))
        self.worker.finished.connect(self.shortcut_finished)
        self.worker.start()

    def shortcut_finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.set_busy("")
        if worker.error:
            QMessageBox.warning(self, "Play shortcut", str(worker.error).splitlines()[0])
        else:
            self.link_result.setToolTip(f"{worker.result}\nKeep the Studio folder to use this shortcut.")
            self.link_result.show()
            self.link_result_timer.start(5500)

    def manage(self, action):
        key=self.key
        try:
            if action=="edit":
                name,ok=QInputDialog.getText(self,"Edit profile","Profile name",text=runners.label(key))
                if ok:
                    runners.rename(key,name)
                    self.select(key)
            elif action=="remove":
                if QMessageBox.question(self,"Remove profile","Hide this profile? Files and packages will be retained. Select its folder again to restore it.")==QMessageBox.Yes:
                    runners.retire(key)
                    self.select(self.studio.runner_key)
            elif action=="open":
                open_path(runners.executable(key).parent)
            elif action=="check":
                self.refresh_status()
                dialog=QMessageBox(self)
                dialog.setWindowTitle("Runner diagnostics")
                dialog.setText("Technical compatibility information for the selected runner.")
                dialog.setDetailedText(runners.diagnostics(key))
                report=dialog.addButton("Export Diagnostic Report",QMessageBox.ActionRole)
                dialog.addButton(QMessageBox.Close)
                dialog.exec()
                if dialog.clickedButton()==report:
                    from support_report import preview
                    preview(self.studio,details=dialog.detailedText(),parent=self)
            elif action=="finish":
                actual=runners.inspect(key)
                conflict = runners.target_error(self.manual,actual)
                if conflict:
                    raise ValueError(conflict)
                if actual["sha256"] != self.rows[key]["sha256"]:
                    raise ValueError("The executable changed. Rescan and review the new installation.")
                runners.require(key)
                self.done(2)
            elif action=="restore":
                from vehicle_runtime.integration import change
                if QMessageBox.question(self,"Restore backup","Restore the previous approved integration files?",
                                        QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
                    self.set_busy("Restoring the approved backup…")
                    self.worker=Work(self,lambda:change(key,restore=True))
                    self.worker.finished.connect(lambda:self.integration_finished(action))
                    self.worker.start()
        except ERRORS as exc:
            QMessageBox.warning(self,"Runner profiles",str(exc))

    def integration_finished(self,action):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        if worker.error:
            self.continue_preparation("repair",False)
            QMessageBox.warning(self,"Integration could not finish",worker.error)
            return
        self.refresh_status()
        if action == "remove_mod":
            self.auto_pending = self.preparation_chain = False
            self.goto(SELECT)
            self.show_operation("Integration removed. Projects and vehicle packages retained.")
        elif action=="prepare" and self.preparation_chain:
            self.continue_preparation("repair")
        else:
            self.show_operation(str(worker.result))
