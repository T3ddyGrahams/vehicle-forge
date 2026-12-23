"""Guided setup for existing, source-built and locally evaluated runner profiles."""
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

import game_resources
import reference_data
import workspace_paths
from project import load
from resource_dialog import Work
from runner_status import format_status
from vehicle_runtime import library, runners
from vehicle_runtime.platform_support import no_window_flags, open_path, require_windows_runner
from vehicle_runtime.local_pairing import approval, RUNNER_PROFILES
from vehicle_runtime.runner_selection import (versions, description, preferred, version_hint,
    folder_candidates, preferred_in_folder, executable_architecture)
from workspace import button, text

SELECT, DATA, PREPARE, READY = range(4)
TITLES = ("Select runner", "Original game files", "Prepare runner", "Ready")
PREPARATION_TASKS = {
    "sources": "Source files and Rust inputs",
    "tools": "Development tool validation",
    "components": "Vise Forge components",
    "host": "Runner startup support",
    "pair": "Integration and runtime verification",
    "environment": "Private game environment",
}
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError)


def resources(home):
    """Reuse the active resource profile, including pre-profile reference indexes."""
    folder = ""
    try:
        data = game_resources.read(home)
        row = data["profiles"].get(data["active"], {})
        folder = row.get("directory", "")
        if not game_resources.cache_path(home).is_file():
            return folder, "Select your original game files and run Scan and prepare."
        env = reference_data.environment(home)
        reference_data.handling_ready(home)
        archive = Path(env["archive"])
        if not archive.is_file() or len(set(reference_data.stock_ids(home))) != 327:
            raise ValueError("Game files or stock index unavailable. Reconnect the drive or rescan the original game files.")
        return folder or str(archive.parent), ""
    except ERRORS as exc:
        return folder, str(exc)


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
    if not info or not info["abi"]:
        return "source"
    if info["pairing_status"] != "verified":
        return "repair"
    if info["dependency_status"] == "missing":
        return "runtime"
    if info["dependency_status"] == "unavailable":
        return "check"
    if not bound:
        return "bind"
    return "check" if info["error"] else "ready"


def check_build_tools(parent,*,needs_inputs=True,encoder_only=False):
    from tools.setup_sources import missing_build_tools
    while True:
        missing=missing_build_tools(needs_inputs=needs_inputs,encoder_only=encoder_only)
        if not missing:
            return True
        dialog=QDialog(parent)
        dialog.setWindowTitle("Install required development tools")
        layout=QVBoxLayout(dialog)
        layout.addWidget(text("Preparing local native files requires the following free tools. Open their official download pages, install the listed tools, then recheck here. Existing prepared runners do not need these tools."))
        for name,instructions,url in missing:
            layout.addWidget(text(name+"\n"+instructions))
            button(layout,"Open "+name+" download",lambda link=url:QDesktopServices.openUrl(QUrl(link)))
        row=QHBoxLayout()
        layout.addLayout(row)
        button(row,"Cancel",dialog.reject)
        button(row,"Recheck tools",dialog.accept,True)
        dialog.resize(540,dialog.sizeHint().height())
        if dialog.exec()!=QDialog.Accepted:
            return False


class PathLabel(QLabel):
    def __init__(self, value):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setToolTip(str(value))
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.toolTip(),Qt.ElideMiddle,self.width()))


class RunnerSetup(QDialog):
    preparation_progress = Signal(str)
    def __init__(self, studio, home):
        require_windows_runner()
        super().__init__(studio)
        self.studio, self.home = studio, home
        self.manual = runners.saved_target(studio.runner_key)
        self.page = SELECT
        self.rows = {}
        self.worker = None
        self.build = None
        self.setWindowTitle("Runner setup")
        self.setStyleSheet("""
            QFrame#summary {background:#1b252c;border:1px solid #33434b;border-radius:8px}
            QPushButton#more {background:transparent;text-align:left;border:0;color:#a8bec8;padding-left:0}
            QPushButton#more:hover {color:#81e7cd}
            QLabel#hint {color:#ffc480}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22,18,22,18)
        outer.setSpacing(14)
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
        layout.setContentsMargins(0,0,10,0)
        layout.setSpacing(9)
        self.heading = QLabel()
        self.heading.setObjectName("hero")
        layout.addWidget(self.heading)
        self.hint = text("")
        layout.addWidget(self.hint)
        self.picker = QWidget()
        layout.addWidget(self.picker)
        form = QGridLayout(self.picker)
        form.setContentsMargins(0,2,0,2)
        form.setColumnStretch(1,1)
        self.combo, self.version = QComboBox(), QComboBox()
        for i,(name, caption, control) in enumerate((
                ("runnerProfile","Installation",self.combo),("runnerVersion","Runner version",self.version))):
            control.setObjectName(name)
            control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(12)
            form.addWidget(text(caption),i,0)
            form.addWidget(control,i,1)
        for key in versions():
            self.version.addItem(description(key),key)
        actions = QHBoxLayout()
        form.addLayout(actions,2,0,1,2)
        self.source_folder = None
        self.preparation_chain = False
        self.completed_tasks = set()
        self.vise_source=None
        self.native_inputs=None
        self.prepared_profiles=None
        self.sources_ready=False
        self.approval_reviewed=False
        self.browse = button(actions,"Select runner folder…",self.browse_folder)
        button(actions,"Rescan",self.rescan)

        actions.addStretch()

        self.card = QFrame()
        self.card.setObjectName("summary")
        self.grid = QGridLayout(self.card)
        self.grid.setContentsMargins(15,12,15,12)
        self.grid.setColumnStretch(1,1)
        layout.addWidget(self.card)
        self.warning = text("")
        self.warning.setObjectName("hint")
        layout.addWidget(self.warning)
        self.resource_controls=QWidget()
        resource_actions=QVBoxLayout(self.resource_controls)
        resource_actions.setContentsMargins(0,0,0,0)
        self.resource_status=text("")
        resource_actions.addWidget(self.resource_status)
        self.resource_choose=button(resource_actions,"Select different game folder…",self.choose_original)
        self.resource_manual=button(resource_actions,"Select existing META/XML file…",self.choose_manual_xml)
        self.resource_details=button(resource_actions,"Resource diagnostics",self.show_resource_diagnostics)
        self.resource_controls.hide()
        layout.addWidget(self.resource_controls)
        self.requested_folder=""
        self.resource_notes=""
        self.resource_result=""
        self.accept_version = button(layout,"Use detected version",self.accept_detected)
        self.use_pair = button(layout,"Use verified installation",self.select_pair)
        self.more = button(layout,"Advanced options",self.toggle)
        button(layout,"Quick Start Guide",lambda:self.studio.guide())
        self.more.setObjectName("more")
        self.advanced = QWidget()
        layout.addWidget(self.advanced)
        grid = QGridLayout(self.advanced)
        grid.setContentsMargins(0,0,0,0)
        self.maintenance = {}
        for i,(action, title) in enumerate((
                ("folder","Add executable…"),("open","Open directory"),
                ("edit","Edit profile"),("remove","Remove profile"),
                ("update","Update host…"),("check","Diagnostics"),
                ("repair","Install / repair Vise Forge"),("restore","Restore backup"))):
            control = QPushButton(title)
            control.clicked.connect(lambda _,a=action:self.manage(a))
            self.maintenance[action] = control
            grid.addWidget(control,i//2,i%2)
        self.switch_shared = QPushButton("Prepare compact modded environment…")
        self.switch_shared.clicked.connect(lambda:self.prepare_environment(replace=True))
        grid.addWidget(self.switch_shared,7,0,1,2)
        self.source_options=QPushButton("Choose local build sources…")
        self.source_options.clicked.connect(self.choose_build_sources)
        grid.addWidget(self.source_options,8,0,1,2)
        self.manual_binding = QPushButton("Use existing modded environment…")
        self.manual_binding.clicked.connect(self.bind_existing)
        grid.addWidget(self.manual_binding,6,0,1,2)
        self.preparation_progress.connect(self.show_operation)
        self.advanced.hide()
        self.details = text("")
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        grid.addWidget(self.details,5,0,1,2)
        layout.addStretch()
        self.progress = QProgressBar()
        self.progress.setRange(0,len(PREPARATION_TASKS))
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.setMinimumHeight(20)
        self.progress_panel = QWidget()
        progress_layout = QVBoxLayout(self.progress_panel)
        progress_layout.setContentsMargins(0,0,0,0)
        self.operation = text("Ready to prepare.")
        self.completed = text("")
        progress_layout.addWidget(self.operation)
        progress_layout.addWidget(self.progress)
        progress_layout.addWidget(self.completed)
        outer.addWidget(self.progress_panel)
        self.progress_panel.hide()
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.back = button(footer,"Back",self.previous)
        self.change = button(footer,"Change runner",lambda:self.goto(SELECT))
        footer.addStretch()
        self.active = button(footer,"Set active runner",self.accept)
        self.next = button(footer,"Continue",self.advance,True)
        self.finish = button(footer,"Finish",lambda:self.manage("finish"),True)
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        self.combo.currentIndexChanged.connect(self.render)
        self.version.currentIndexChanged.connect(self.choose_version)
        self.version.activated.connect(lambda:self.choose_version() if self.manual!=self.version.currentData() else None)
        self.folder, self.data_error = resources(home)
        self.select(studio.runner_key,prefer=True)
        if self.ready:
            self.goto(READY)
        self.resize(min(660,int(studio.screen().availableGeometry().width()*.92)),400)
        self.fit()

    def fit(self):
        # Size to the current page; keep navigation available on small displays.
        self.layout().activate()
        body = self.scroll.widget()
        width = max(300,self.width()-60)
        height = body.layout().totalHeightForWidth(width)
        if height < 0:
            height = body.sizeHint().height()
        target = height + self.height()-self.scroll.height() + 10
        self.resize(self.width(),min(max(320,target),int(self.screen().availableGeometry().height()*.88)))

    @property
    def key(self):
        return self.combo.currentData()

    def toggle(self):
        self.advanced.setVisible(self.advanced.isHidden())
        self.more.setText("▸  Advanced options" if self.advanced.isHidden() else "▾  Advanced options")
        self.fit()
        if not self.advanced.isHidden():
            QTimer.singleShot(0, self.scroll_down)

    def scroll_down(self):
        self.scroll.ensureWidgetVisible(self.more)

    def select(self,key,prefer=False):
        self.rows.clear()
        with QSignalBlocker(self.combo):
            self.combo.clear()
            for k in runners.profiles():
                try:
                    row = self.rows[k] = runners.inspect(k,display=True)
                    version = row["version"] if row["version"] not in row["name"] else ""
                    name = "  ".join(filter(None,(row["name"],version)))+"  ·  "+runners.label(k)
                except ERRORS:
                    name = "Local library · No runner configured" if k==runners.REFERENCE else "Unavailable · "+k[:8]
                self.combo.addItem(name,k)
            if prefer and key not in self.rows and not self.manual:
                key = preferred(self.rows) or key
            self.combo.setCurrentIndex(self.combo.findData(key))
        self.render()

    def choose_version(self):
        self.manual = self.version.currentData()
        self.sources_ready=False
        if self.key not in self.rows:
            matches = {k:s for k,s in self.rows.items() if s["profile_id"]==self.manual}
            key = preferred(matches) or next(iter(matches),None)
            with QSignalBlocker(self.combo):
                self.combo.setCurrentIndex(self.combo.findData(key) if key else -1)
        self.render()

    def accept_detected(self):
        self.manual = None
        self.render()

    def rescan(self):
        self.set_busy("Searching for existing runner installations…")
        self.worker=Work(self,lambda:runners.detect(auto_select=False))
        self.worker.finished.connect(self.rescan_finished)
        self.worker.start()

    def rescan_finished(self):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        if worker.error:
            QMessageBox.warning(self,"Cannot rescan runners",worker.error)
        else:
            self.select(self.key,prefer=True)

    def browse_folder(self):
        folder=QFileDialog.getExistingDirectory(self,"Select runner folder")
        if not folder:
            return
        self.set_busy("Searching the selected folder for compatible runners…")
        self.worker=Work(self,lambda:folder_candidates(folder))
        self.worker.finished.connect(lambda:self.folder_scanned(folder))
        self.worker.start()

    def folder_scanned(self,folder):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        try:
            if worker.error:
                raise ValueError(worker.error)
            found,hints=worker.result
            self.source_folder=Path(folder) if (Path(folder)/"Cargo.toml").is_file() else None
            self.sources_ready=False
            keys=[runners.add(path) for path in (found or hints)]
            if keys:
                rows={key:runners.inspect(key,display=True) for key in keys}
                self.select(preferred_in_folder(rows,self.manual))
            elif self.source_folder:
                self.select(None)
            else:
                QMessageBox.information(self,"Runner not found",
                    "Choose the folder containing your runner installation or its build output. "
                    "A compatible 64-bit executable is required. You can also choose a trusted runner source checkout.")
        except ERRORS as exc:
            QMessageBox.warning(self,"Cannot scan runner folder",str(exc))

    def browse_runner(self):
        path = QFileDialog.getOpenFileName(self,"Select runner executable","","Windows programs (*.exe)")[0]
        if path:
            try:
                self.source_folder=None
                self.sources_ready=False
                key = runners.add(path)
                self.select(key)
                row = self.rows.get(key)
                if row and not row["recognized"]:
                    staged = runners.staged_match(Path(row["path"]),row["sha256"],self.manual)
                    if staged:
                        runners.add(staged)
                        self.select(key)
            except ERRORS as exc:
                QMessageBox.warning(self,"Cannot add profile",str(exc))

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
        self.goto(self.page-1)

    def summary(self, rows):
        while self.grid.count():
            old = self.grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for index,(caption,value) in enumerate(rows):
            caption_label = text(caption)
            caption_label.setWordWrap(False)
            self.grid.addWidget(caption_label,index,0,Qt.AlignTop)
            if caption=="Executable" and Path(value).is_absolute():
                executable=QLabel(Path(value).name)
                executable.setTextFormat(Qt.PlainText)
                executable.setToolTip(value)
                executable.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.grid.addWidget(executable,index,1)
                continue
            if caption in ("Location","Original game files","Modded game environment") and Path(value).is_absolute():
                self.grid.addWidget(PathLabel(value),index,1)
                continue
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            label.setText(str(value))
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.grid.addWidget(label,index,1)
        self.card.setVisible(bool(rows))

    def render(self):
        row = self.rows.get(self.key)
        profile = row["profile_id"] if row else None
        with QSignalBlocker(self.version):
            self.version.setCurrentIndex(max(0,self.version.findData(self.manual or profile)))
        # A stock executable identifies a starting installation. Only a
        # prepared host can conflict with the selected build target.
        different = bool(row and profile and self.manual and self.manual!=profile)
        conflict = bool(different and row["abi"])
        known = bool(row and row["abi"] and row["recognized"])
        binding = ""
        if self.key:
            cfg = runners.directory(self.key)/"multi-host.json"
            if cfg.is_file():
                try:
                    binding = load(cfg)["arguments"][1]
                except ERRORS:
                    binding = "Unreadable binding"
        self.task = task_for(row, binding)
        self.environment_error = deployment_error(self.folder) if not binding and not self.data_error else ""
        target=self.manual or profile or self.version.currentData()
        self.needs_overlay=False
        if not binding and not self.data_error and self.folder and target in RUNNER_PROFILES and target!="larp-city":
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
        self.ready = known and not conflict and not self.data_error and self.task=="ready"
        if conflict or (not row and not self.source_folder):
            self.page = SELECT
        elif self.page==PREPARE and self.data_error:
            self.page = DATA
        elif self.page==READY and not self.ready:
            self.page = SELECT if conflict or not known else DATA if self.data_error else PREPARE
        self.heading.setText(TITLES[self.page])
        for i,label in enumerate(self.steps):
            fg,bg = (("#102624","#63dfc7") if i==self.page else
                     ("#8be2ce","#203c39") if i<self.page else ("#9baabb","#222c35"))
            label.setText(f"{i+1}  {('Runner','Game files','Prepare','Ready')[i]}" + ("  ✓" if i<self.page else ""))
            label.setStyleSheet(f"background:{bg};color:{fg};font-weight:600;padding:7px 0;border-radius:5px")
        self.picker.setVisible(self.page==SELECT)

        self.back.setVisible(self.page in (DATA,PREPARE))
        self.change.setVisible(self.page==READY)
        self.active.setEnabled(bool(self.key) and not (conflict and profile))
        self.active.setText("Save for setup only" if row and not known else "Set active runner")
        self.pair_key = None
        if row and self.page==SELECT and (not known or conflict):
            matches = [(r["sha256"] != row["sha256"], bool(r["error"]), k)
                       for k,r in self.rows.items() if k != self.key
                       and r["abi"] == 1 and r["pairing_status"] == "verified"
                       and (r["profile_id"] == self.manual if self.manual else r["sha256"] == row["sha256"])]
            if matches:
                self.pair_key = min(matches)[2]
        self.use_pair.setVisible(bool(self.pair_key))
        if self.pair_key:
            self.use_pair.setToolTip(self.rows[self.pair_key]["path"])
        self.active.setVisible(self.page==SELECT and (self.key!=self.studio.runner_key
                               or bool(row and self.manual!=runners.saved_target(self.key))))
        self.finish.setEnabled(self.ready)
        self.finish.setVisible(self.page==READY)
        self.next.setVisible(self.page!=READY)
        self.next.setEnabled(True)
        self.accept_version.setVisible(different)
        self.more.setVisible(self.page!=DATA)
        if self.page==DATA:
            self.advanced.hide()
        self.more.setText("▸  Advanced options" if self.advanced.isHidden() else "▾  Advanced options")
        for action,control in self.maintenance.items():
            control.setEnabled(action=="folder" or bool(self.key and (
                action in ("open","check") or self.key!=runners.REFERENCE)))
        self.maintenance["remove"].setEnabled(bool(self.key and self.key not in (self.studio.runner_key,runners.REFERENCE)))
        relevant={SELECT:("folder","open","edit","remove","check"),
                  DATA:(),PREPARE:("check","repair","restore"),
                  READY:("open","edit","update","check","repair","restore")}
        for action,control in self.maintenance.items():
            control.setVisible(action in relevant[self.page])
        self.source_options.setVisible(self.page==PREPARE and self.task=="source")
        self.manual_binding.setVisible(self.page==PREPARE and self.task=="bind")
        self.switch_shared.setVisible(self.page==READY and bool(binding and known))
        self.resource_controls.setVisible(self.page==DATA)
        self.details.hide()
        self.details.setText(format_status(row)+"\n"+row["limitations"] if row else "No verified installation selected.")
        warning = ""
        title = "Continue"
        values = []
        release = description(profile) if profile else "Version unverified"
        if self.page==SELECT:
            hint = "Select your runner folder, then continue."
            self.browse.setVisible(bool(row or self.source_folder))
            if row:
                status = ("Build target mismatch" if conflict and profile else
                          "Compatible" if self.task in ("ready","bind") else
                          "Preparation needed")
                values = [("Detected runner",description(profile).partition(" ·")[0] if profile else "Version unverified"),("Executable",row["path"]),
                          ("Location",str(Path(row["path"]).parent)),("Architecture",executable_architecture(row["path"]) or "Unverified"),
                          ("Status","Version unverified" if not profile else status)]
                if conflict and profile:
                    warning = runners.target_error(self.manual,row)
                    if self.pair_key:
                        warning += "\nVerified alternative: "+self.rows[self.pair_key]["path"]
                    self.next.setEnabled(False)
                elif not known:
                    if different:
                        warning = "The selected runner differs from the detected version. Use the detected version or continue to prepare your selected build target."
                    elif not profile:
                        warning = "No verified runner identity. Choose a matching runner version; Studio will verify it during preparation."
                    title = "Continue"
                elif self.ready:
                    title = "Continue"
            else:
                hint = "Select an installed runner or a trusted source checkout."
                title = "Continue" if self.source_folder else "Select runner folder…"
                if self.source_folder:
                    values=[("Source checkout",str(self.source_folder))]
            if not row or not profile:
                warning = warning or "The build target is a suggestion until the executable is verified."
        elif self.page==DATA:
            hint = "Select your existing game directory once. Studio copies only the required archive (about 4.5 GiB) into a modded environment and protects the original game files."
            selected=self.requested_folder or self.folder
            values = [("Original game files",selected or "No folder selected"),
                      ("Modded game environment",binding or ("Unavailable on this filesystem" if self.environment_error else "Will be prepared automatically"))]
            self.resource_choose.setVisible(bool(selected))
            self.resource_manual.setVisible(bool(selected))
            self.resource_details.setVisible(bool(self.resource_notes))
            if self.data_error:
                title = "Retry" if self.requested_folder else "Select original game files…"
                self.resource_status.setText(self.resource_result or
                    ("Select the original game directory to prepare its required resources." if not selected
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
                      ("Vise Forge","Verified pair" if row and row["pairing_status"]=="verified" else "Requires attention"),
                      ("Runtime",row["dependency_status"].replace("-"," ").capitalize() if row else "Pending")]
            title = "Continue" if self.task=="ready" else "Prepare" if self.task!="check" else "Check again"
            warning = {"source":"Studio will prepare the selected runner for add-ons, using a compatible existing build when available.",
                       "repair":"Studio will restore the matching Vise Forge components.",
                       "runtime":"Studio will restore missing runner files.",
                       "bind":"Studio will prepare the modded game environment using your original game files.",
                       "check":(row["error"] or row["runtime_recovery"]) if row else ""}.get(self.task,"")
            if self.environment_error:
                warning = self.environment_error
                self.next.setEnabled(False)
        else:
            hint = "This installation is active." if self.key==self.studio.runner_key else "Finish to use this runner in Studio."
            try:
                models = [r["modelId"] for r in library.discover(runners.directory(self.key))]
                count = f"{len(models)} installed" if models else "None installed"
                self.details.setText(self.details.text()+"\nInstalled vehicles · "+", ".join(models))
            except ERRORS as exc:
                count = "Unavailable"
                warning = str(exc)
                self.finish.setEnabled(False)
            values = [("Runner",release),("Executable",row["path"]),("Location",str(Path(row["path"]).parent)),
                      ("Game build",row["game"]),("Integration","ABI 1  ·  Vise Forge verified"),
                      ("Vehicles",count)]
        self.hint.setText(hint)
        self.progress_panel.setVisible(self.page==PREPARE)
        if self.page==PREPARE:
            self.update_progress()
        self.summary(values)
        self.warning.setText(warning)
        self.warning.setVisible(bool(warning))
        self.next.setText(title)
        if self.isVisible():
            QTimer.singleShot(0,self.fit)


    def advance(self):
        if self.page==SELECT:
            if self.key not in self.rows and not self.source_folder:
                self.browse_folder()
                return
            self.goto(DATA)
        elif self.page==DATA:
            if self.data_error:
                if self.requested_folder:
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
            return
        previous=self.task
        if previous!="source":
            self.complete("sources","tools","host")
        if previous in ("runtime","bind"):
            self.complete("components")
        if previous=="bind":
            self.complete("pair")
        if previous=="source":
            self.prepare_source()
        elif previous=="repair":
            self.manage("prepare")
        elif previous=="runtime":
            self.repair_runtime()
        elif previous=="bind":
            self.prepare_environment()
        else:
            self.refresh_status()
        if self.worker is None and not (getattr(self,"watch",None) and self.watch.isActive()):
            self.continue_preparation(previous)

    def continue_preparation(self, previous, success=True):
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
            import shutil
            available=shutil.disk_usage(next(p for p in (destination,*destination.parents) if p.is_dir())).free
            if required>available:
                raise ValueError(f"Need {required/1024**3:.2f} GiB, only {available/1024**3:.2f} GiB available. Free space at the planned modded environment location or select another workspace.")
            overlay=self.rows[key].get("startup_archive_overlay",False)
            storage_note=("Only the private packs.rpf is copied into the workspace. All other game files are read directly from the original directory." if overlay else
                          "Only packs.rpf is copied. The existing runner uses shared file references on the game volume.")
            if QMessageBox.question(self,"Prepare modded game environment",
                    f"Use your authorized original game files at {title.parent}?\n"
                    f"Modded game environment: {destination}\n"
                    f"Additional space: {required/1024**3:.2f} GiB. Available: {available/1024**3:.2f} GiB. "
                    +storage_note+" Existing game files and runner caches are retained.",
                    QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
                self.continue_preparation("bind",False)
                return
            self.set_busy("Preparing modded game environment…")
            self.progress.setToolTip("Copying and verifying the independent private startup archive.")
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
                                        "Startup resource (*.meta *.xml);;All files (*)")[0]
        if path:
            self.prepare_original(folder,manual=path)

    def show_resource_diagnostics(self):
        dialog=QMessageBox(self)
        dialog.setWindowTitle("Resource diagnostics")
        dialog.setText(self.resource_status.text())
        dialog.setDetailedText(self.resource_notes or self.data_error)
        export=dialog.addButton("Save local diagnostics…",QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Close)
        dialog.exec()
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

    def prepare_original(self,folder,*,manual=None):
        from vehicle_runtime.filesystem import require_build_volume
        self.requested_folder=str(Path(folder).resolve())
        self.resource_notes=""
        self.resource_result=""
        try:
            require_build_volume(workspace_paths.root(self.home))
            existing,error=resources(self.home)
            if not manual and not error and Path(existing).resolve()==Path(self.requested_folder):
                self.folder,self.data_error=existing,""
                self.resource_result="Existing resources detected. Resources ready ✓"
                self.render()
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

    def resource_failure(self,message,details):
        self.progress.setRange(0,len(PREPARATION_TASKS))
        self.completed.show()
        self.set_busy("")
        self.data_error=message
        self.resource_notes=details
        self.resource_result="Preparation failed — Retry or select an existing file."
        self.render()

    def original_detected(self):
        from resource_dialog import authorize_scan,scan_resources
        from tools.setup_sources import prepare_encoder,encoder_ready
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
            if manual:
                helper_missing=not encoder_ready()
                auth=(None,False,helper_missing) if not helper_missing or check_build_tools(self,encoder_only=True) else None
            else:
                auth=authorize_scan(self,require_helper=True)
            if auth is None:
                self.resource_failure("Required reader tools are unavailable. Install them and retry, or select an existing META/XML file.","Tool preparation cancelled.")
                return
            port,authorized,helper=auth
            folder=self.requested_folder
            def prepare():
                if helper:
                    self.preparation_progress.emit("Preparing the local resource reader…")
                    prepare_encoder(workspace=workspace_paths.root(self.home))
                return scan_resources(folder,name,vise,authorized_provider_port=port,
                    authorized_protected_read=authorized,manual_changeset=manual,
                    progress=self.preparation_progress.emit,title_hint=title)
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
        folder,error=resources(self.home)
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
                elif not row.get("changeset"):
                    reason=next((n for n in notes if n.startswith("Could not prepare the stock startup META/XML:")),"Startup META/XML could not be verified.")
                    self.data_error=reason.splitlines()[0]+" Retry or select an existing verified file."
                elif not row.get("catalog"):
                    reason=next((n for n in notes if n.startswith("Could not prepare the component catalog:")),"Component catalog could not be prepared.")
                    self.data_error=reason.splitlines()[0]+" Check the original game files and resource diagnostics."
                else:
                    self.data_error=error or "Required resources could not be verified. Check resource diagnostics and retry."
            else:
                self.folder,self.data_error=folder,""
        self.resource_result=("Preparation failed — Retry or select an existing file." if self.data_error
                              else "Resources ready ✓")
        self.select(self.key)

    def refresh_status(self):
        self.folder, self.data_error = resources(self.home)
        self.select(self.key)
        if self.ready:
            self.complete(*PREPARATION_TASKS)
            self.goto(READY)

    def update_progress(self):
        count=len(self.completed_tasks)
        self.progress.setValue(count)
        names=[label for key,label in PREPARATION_TASKS.items() if key in self.completed_tasks]
        self.completed.setText(f"{count} of {len(PREPARATION_TASKS)} tasks complete or reused.\n"+(" · ".join(names) if names else "No tasks completed yet."))

    def complete(self, *tasks):
        self.completed_tasks.update(tasks)
        self.update_progress()

    def show_operation(self, message):
        self.operation.setText(message)

    def set_busy(self, message):
        self.progress_panel.setVisible(bool(message) or self.page==PREPARE)
        self.scroll.widget().setEnabled(not message)
        for control in (self.next,self.finish,self.back,self.change,self.active):
            control.setEnabled(not message)
        if message:
            self.show_operation(message)
        elif self.page!=PREPARE:
            self.progress_panel.hide()

    def repair_runtime(self):
        from tools.build_runner import repair_runtime
        info = self.rows[self.key]
        exe = Path(info["path"])
        output = exe.parent.parent
        profile = info["profile_id"]
        revision, binary, _ = RUNNER_PROFILES[profile]
        if exe.parent.name not in ("evaluation-pair","verified-pair") or not (output/"pairing-report.json").is_file():
            QMessageBox.warning(self,"Original build required","Select the original staged runner in its build folder. Restore its source and target folders before retrying.")
            return
        try:
            report = load(output/"pairing-report.json")
            expected = "evaluation-pair" if report["mismatches"] else "verified-pair"
            if exe.parent.name != expected or exe.name.lower() != binary.lower()+".exe":
                raise ValueError(f"Select {expected}/{binary}.exe from the original build folder.")
        except ERRORS as exc:
            QMessageBox.warning(self,"Check your build report",str(exc))
            return
        if QMessageBox.question(self,"Prepare runtime",f"Restore verified runtime files from the trusted build at {output}? Close the runner first.",
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        self.set_busy("Checking the original build and restoring runtime files…")
        self.worker = Work(self,lambda:repair_runtime(output,profile,revision,binary,output/"source",None))
        self.worker.finished.connect(self.repaired)
        self.worker.start()

    def repaired(self):
        worker,self.worker = self.worker,None
        worker.deleteLater()
        self.set_busy("")
        if not worker.error:
            self.complete("pair")
        self.refresh_status()
        self.continue_preparation("runtime",not worker.error)
        if worker.error:
            QMessageBox.warning(self,"Runtime preparation failed",worker.error+"\nRestore the original build output and retry.")

    def reject(self):
        if self.worker is None and not (self.build and self.build.poll() is None):
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None or (self.build and self.build.poll() is None):
            event.ignore()
        else:
            super().closeEvent(event)

    def choose_build_sources(self):
        runner=QFileDialog.getExistingDirectory(self,"Select runner source checkout")
        if runner:self.source_folder=Path(runner)
        vise=QFileDialog.getExistingDirectory(self,"Select Vise Forge source checkout")
        if vise:self.vise_source=Path(vise)
        inputs=QFileDialog.getExistingDirectory(self,"Select authorized VISE source checkout")
        if inputs:self.native_inputs=Path(inputs)
        self.sources_ready=False

    def watch_build(self):
        try:
            with self.build_log.open("rb") as stream:
                stream.seek(self.build_log_offset)
                data=stream.read()
                self.build_log_offset=stream.tell()
            lines=(self.build_log_pending+data.decode("utf-8",errors="replace")).split("\n")
            self.build_log_pending=lines.pop()
            for line in lines:
                if line.startswith("@@prepare "):
                    task=line.split()[-1]
                    if task in ("tools","components","host"):
                        self.complete(task)
                        self.show_operation({"tools":"Preparing Vise Forge components…",
                            "components":"Building the runner. This can take a while…",
                            "host":"Verifying the runner and preparing runtime files…"}[task])
        except OSError:
            pass
        if not self.approval_reviewed and (self.output/"pairing-report.json").is_file() and self.build.poll() is None:
            try:
                report=load(self.output/"pairing-report.json")
                fingerprint=report["hostSha256"]
                if report["mismatches"] and report["startupAbi"]==1:
                    self.approval_reviewed=True
                    answer=QMessageBox(self)
                    answer.setWindowTitle("Approve the locally prepared runner")
                    answer.setText("The runner build is complete. Approve this exact local build for testing your add-ons?")
                    import json
                    answer.setDetailedText(json.dumps(report,indent=2))
                    answer.setStandardButtons(QMessageBox.Yes|QMessageBox.Cancel)
                    answer.setDefaultButton(QMessageBox.Cancel)
                    response=answer.exec()
                    self.build.stdin.write((fingerprint if response==QMessageBox.Yes else "")+"\n")
                    self.build.stdin.flush()
                    self.build.stdin.close()
            except (OSError,ValueError,KeyError):
                pass
        for folder in ("evaluation-pair","verified-pair"):
            exe = self.output/folder/(RUNNER_PROFILES[self.version.currentData()][1]+".exe")
            if exe.is_file():
                try:
                    key = runners.add(exe)
                    row = runners.inspect(key,display=True)
                    if row["pairing_status"]=="verified" and row["profile_id"]==self.version.currentData():
                        if self.key and self.key != key and self.rows[self.key].get("abi") == 0:
                            from vehicle_runtime.launcher_link import remember_installation
                            remember_installation(key, runners.executable(self.key))
                        self.watch.stop()
                        self.complete("sources","tools","components","host","pair")
                        self.set_busy("")
                        self.select(key)
                        self.goto(PREPARE if not self.ready else READY)
                        self.continue_preparation("source")
                        return
                except ERRORS:
                    pass
        if self.build.poll() is not None:
            self.watch.stop()
            self.set_busy("")
            self.render()
            self.preparation_chain=False
            self.show_operation("Preparation failed. Review the error and retry.")
            try:
                detail=self.build_log.read_text(encoding="utf-8",errors="replace")[-3500:]
            except OSError:
                detail="Build log unavailable."
            dialog=QMessageBox(self)
            dialog.setIcon(QMessageBox.Warning)
            dialog.setWindowTitle("Preparation could not finish")
            dialog.setText("Studio could not complete the runner build. Check the build log, resolve the reported problem and select Prepare again.")
            dialog.setInformativeText("Full diagnostics: "+str(self.build_log))
            dialog.setDetailedText(detail)
            dialog.exec()

    def sources_prepared(self):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.set_busy("")
        if worker.error:
            self.preparation_chain=False
            dialog=QMessageBox(self)
            dialog.setIcon(QMessageBox.Warning)
            dialog.setWindowTitle("Source preparation needs attention")
            dialog.setText(worker.error.splitlines()[0]+"\nChoose existing compatible sources in Advanced options or retry.")
            dialog.setDetailedText(worker.diagnostics)
            dialog.exec()
            return
        self.source_folder,self.vise_source,self.native_inputs,self.prepared_profiles=worker.result
        self.sources_ready=True
        self.complete("sources")
        self.prepare_source()

    def check_build_tools(self,needs_inputs=True):
        return check_build_tools(self,needs_inputs=needs_inputs)

    def prepare_source(self):
        from tools.runner_architecture import inspect_source
        from tools.runner_dependencies import selected_spec
        target=self.manual or (self.rows.get(self.key) or {}).get("profile_id") or self.version.currentData()
        existing={k:r for k,r in self.rows.items() if r["profile_id"]==target and r["abi"]==1
                  and r["pairing_status"]=="verified" and (not self.needs_overlay or r.get("startup_archive_overlay"))}
        if existing:
            key=preferred_in_folder(existing,target)
            self.select(key)
            return
        if not self.sources_ready:
            from tools.setup_sources import prepare_sources
            data=game_resources.read(self.home)
            profiles=data["profiles"].get(data["active"],{}).get("vise","")
            needs_inputs=not any(r["pairing_status"]=="verified" and approval(Path(r["path"]),r["sha256"])
                                 for r in self.rows.values())
            if not self.check_build_tools(needs_inputs):
                return
            if not (self.source_folder and self.vise_source and (self.native_inputs or not needs_inputs)):
                if QMessageBox.question(self,"Prepare runner files",
                    "Studio can download the supported public runner and Vise Forge source code. "
                    "A first build also needs the official VISE native inputs. Continue only if you are authorized "
                    "to use those local resources. Existing installations are retained.",
                    QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
                    return
            self.set_busy("Preparing the source files and checking local resources…")
            self.worker=Work(self,lambda:prepare_sources(workspace_paths.root(self.home)/"RunnerSources",
                             target,self.source_folder,self.vise_source,self.native_inputs,profiles,
                             needs_inputs=needs_inputs,progress=self.preparation_progress.emit))
            self.worker.finished.connect(self.sources_prepared)
            self.worker.start()
            return
        root=str(self.source_folder)
        try:
            profile, revision, present = inspect_source(Path(root))
            if not profile:
                raise ValueError(f"{revision} matches the startup layout but is unlisted. Use --candidate for review only.")
            selected_spec(Path(root), profile, revision)
            family = "LARP More Better" if profile.startswith("lmb-") else "PascalVODKA" if profile.startswith("pascal") else "VODKA"
            if self.manual and self.manual != profile:
                raise ValueError(f"Checkout is {family} {RUNNER_PROFILES[profile][2]}. Select its matching version first.")
            if not self.manual:
                self.manual=profile
                with QSignalBlocker(self.version):
                    self.version.setCurrentIndex(self.version.findData(profile))
            vise = str(self.vise_source)
            if not vise:
                return
            build_args=[]
            for key in dict.fromkeys((self.key,self.studio.runner_key,*self.rows)):
                info=self.rows.get(key)
                if info and info["pairing_status"]=="verified" and approval(Path(info["path"]),info["sha256"]):
                    build_args=["--reuse-pair",str(Path(info["path"]).parent)]
                    break
            if not build_args:
                inputs=str(self.native_inputs or QFileDialog.getExistingDirectory(self,"Select authorized VISE source folder for the required native headers"))
                if not inputs:return
                data=game_resources.read(self.home)
                configured=data["profiles"].get(data["active"],{}).get("vise","")
                profiles=str(self.prepared_profiles or configured) if self.prepared_profiles or (configured and Path(configured).is_dir()) else QFileDialog.getExistingDirectory(
                    self,"Select the two authorized Vise Forge title profile files' folder")
                if not profiles:return
                build_args=["--native-inputs",inputs,"--profiles",profiles]
            target = workspace_paths.root(self.home) / "RunnerBuilds"
            target.mkdir(exist_ok=True)
            output = target / (profile + "-" + str(time.time_ns()))
            python = Path(sys.executable).with_name("python.exe")
            script = Path(__file__).resolve().parents[1] / "tools/build_runner.py"
            if not python.is_file() or not script.is_file():
                raise ValueError("Use the source checkout with its Python environment. See docs/BUILD.md.")
            self.build_log=target/(output.name+".log")
            self.build_log_offset=0
            self.build_log_pending=""
            self.approval_reviewed=False
            from tools.setup_sources import build_environment
            env=build_environment()
            with self.build_log.open("wb") as stream:
                self.build = subprocess.Popen([str(python), str(script), profile, "--upstream", root,
                                  "--vise", vise, *build_args,
                                  "--local-evaluation", "--approval-stdin", "--output", str(output)],
                                 cwd=script.parent.parent, creationflags=no_window_flags(),
                                 stdin=subprocess.PIPE,stdout=stream,stderr=subprocess.STDOUT,
                                 text=True,encoding="utf-8",env=env)
            self.output = output
            self.set_busy("Preparing the runner and Vise Forge. Studio will ask you to approve the finished build.")
            self.watch = QTimer(self)
            self.watch.timeout.connect(self.watch_build)
            self.watch.start(1200)
        except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as exc:
            QMessageBox.warning(self, "Cannot prepare runner", str(exc))

    def manage(self, action):
        key=self.key
        try:
            if action=="update":
                path = QFileDialog.getOpenFileName(self, "Select approved same-family host", "", "Runner (vodka.exe larp.exe)")[0]
                if path and QMessageBox.question(self, "Update host", "Keep this profile, installed vehicles and upstream-managed cache? Use a new profile for a different GPU or renderer.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    runners.update_host(key, path)
                    self.select(key)
            elif action=="folder":
                self.browse_runner()
            elif action=="edit":
                name,ok=QInputDialog.getText(self,"Edit profile","Profile name",text=runners.label(key))
                if ok:
                    runners.rename(key,name)
                    self.select(key)
            elif action=="remove":
                if QMessageBox.question(self,"Remove profile","Hide this profile? Files and packages will be retained. Add the executable again to restore it.")==QMessageBox.Yes:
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
                dialog.exec()
            elif action=="finish":
                actual=runners.inspect(key)
                conflict = runners.target_error(self.manual,actual)
                if conflict:
                    raise ValueError(conflict)
                if actual["sha256"] != self.rows[key]["sha256"]:
                    raise ValueError("The executable changed. Rescan and review the new installation.")
                runners.require(key)
                self.done(2)
            else:
                from vehicle_runtime.integration import change
                folder=runners.executable(key).parent
                component_source=None
                if action=="prepare":
                    component_source=matching_components(self.rows[key],self.rows)
                if action in ("repair","prepare") and not component_source:
                    component_source=QFileDialog.getExistingDirectory(self,"Select the verified component set")
                    if not component_source:
                        return
                prompt="Restore the previous components" if action=="restore" else f"Install Vise Forge components from {component_source}"
                if QMessageBox.question(self,"Confirm integration change",f"{prompt} in {folder}? Existing files will be backed up. This does not add a startup adapter to a stock runner.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
                    self.set_busy("Checking and preparing the Vise Forge components…")
                    self.worker=Work(self,lambda:change(key,restore=action=="restore",component_source=component_source))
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
        if action=="prepare" and self.preparation_chain:
            self.continue_preparation("repair")
        else:
            QMessageBox.information(self,"Integration",str(worker.result))
