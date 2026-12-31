"""Studio recovery. Configuration is backed up, never recursively delete a folder."""
import os
from pathlib import Path
import re
import tempfile
import uuid

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QPlainTextEdit, QToolButton, QVBoxLayout, QTreeWidget, QTreeWidgetItem)

import workspace_paths as paths
from design import XS, disclosure
import workspace_storage as storage
from project import load
from vehicle_runtime import library, runners, package_storage
from vehicle_runtime.platform_support import open_path


def selection(home):
    try:
        return paths.state(home)
    except (ValueError, OSError, TypeError, KeyError):
        return {"schema":1,"active":"","locations":{}}


def profiles(home):
    yield home
    for folder in (home/"Runners").glob("*/VehicleForge"):
        if re.fullmatch("[0-9a-f]{24}",folder.parent.name):
            yield folder


def directories(home):
    yield "Studio data",home
    yield "Studio installation",Path(__file__).resolve().parents[1]
    yield "Legacy temporary files",Path(tempfile.gettempdir())/"vehicle-forge-local"
    try:
        root=paths.location(home)
        yield "Workspace jobs",root/"Jobs"
        yield "Workspace runner sessions",root/"RunnerSessions"
    except (OSError,ValueError,KeyError,TypeError):
        pass
    for name in ("Runners","LocalRunnerApprovals","cache","ResetBackups"):
        yield name,home/name
    for base in profiles(home):
        if base!=home:
            yield "Runner profile",base
            yield "Runner session",base.parent/"session"
            for name in ("data","logs","cache"):
                yield "Session "+name,base.parent/"session"/name
        yield "Local installations",base/"Installed"
    for file in ("project-library.json",package_storage.SETTINGS):
        try:
            path=Path(load(home/file)["directory"])
            if path.is_absolute():
                yield "Legacy storage",path
        except (OSError,ValueError,TypeError,KeyError):
            pass
    for root in [home,*map(Path,selection(home)["locations"].values())]:
        yield "Workspace",root
        for name in ("Projects","Builds","GameData","References","Compression","Jobs","Thumbnails",
                     "Logs","Recovery","RunnerBuilds","RunnerSources","GameEnvironments"):
            yield name,root/name
        for path in (root/"Builds").glob(".vf-installed-*"):
            yield "Installed packages",path


def configuration(home, workspace, bindings):
    if workspace:
        yield home/paths.SETTINGS
        yield home/"project-library.json"
        yield home/package_storage.SETTINGS
    if bindings:
        yield home/"active-runner.json"
        for base in profiles(home):
            yield base/"multi-host.json"


def generated(home):
    """Allowlist individual generated files. No directory deletion or runner caches."""
    for folder in (home/"cache").glob("qtshadercache-*"):
        library.ordinary_path(folder)
        if folder.is_dir():
            for file in folder.iterdir():
                if re.fullmatch("[0-9a-f]{40,64}",file.name) and file.is_file():
                    yield file
    roots = {home}
    try:
        roots.add(paths.root(home))
    except (OSError,ValueError,KeyError,TypeError):
        pass
    for root in roots:
        for name in ("Jobs","Builds"):
            for job in (root/name).glob("tmp????????/job.json"):
                library.ordinary_path(job)
                try:
                    if load(job)["action"] not in ("validate","requirements","install","compile","copy","launch","stage","remove"):
                        continue
                except (OSError,KeyError,TypeError,ValueError):
                    continue
                for item in ("job.json","build.log","preflight.json"):
                    file=job.parent/item
                    if file.is_file():
                        yield file


def signature(path):
    library.ordinary_path(path)
    stat=path.stat()
    if not path.is_file():
        raise ValueError(f"Expected a file at {path}")
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns


def reset(home, prefs, workspace, bindings, files, cleanup):
    state=selection(home)
    backup=home/"ResetBackups"/uuid.uuid4().hex
    moved=[]
    mappings=[]
    old={key:prefs.value(key) for key in prefs.allKeys()}
    with library.locked():
        if files!={p:signature(p) for p in configuration(home,workspace,bindings) if p.exists()}:
            raise ValueError("Configuration changed. Review the reset again.")
        if cleanup and not cleanup.keys() <= set(generated(home)):
            raise ValueError("Cleanup list changed. Review the reset again.")
        if bindings:
            from vehicle_runtime.reference_host import idle
            for path in files:
                if path.name=="multi-host.json":
                    idle(load(path))
        library.ordinary_path(backup.parent,missing=True)
        backup.mkdir(parents=True)
        saved=QSettings(str(backup/"studio.ini"),QSettings.IniFormat)
        for key,value in old.items():
            saved.setValue(key,value)
        saved.sync()
        if saved.status()!=QSettings.NoError:
            raise ValueError("Cannot back up Studio preferences. Check available disk space.")
        try:
            for path in files:
                dest=backup/path.relative_to(home)
                dest.parent.mkdir(parents=True,exist_ok=True)
                path.rename(dest)
                moved.append((path,dest))
            prefs.clear()
            prefs.sync()
            if prefs.status()!=QSettings.NoError:
                raise ValueError("Could not reset Studio preferences.")
            if bindings:
                storage.atomic_json(home/"active-runner.json",dict(profile=runners.REFERENCE))
            if workspace:
                mappings=storage.restore_home(home,state,reset=True)
        except BaseException:
            active=home/"active-runner.json"
            if bindings and active not in files and active.is_file() and load(active)==dict(profile=runners.REFERENCE):
                active.rename(backup/"cancelled-selection.json")
            for path,dest in reversed(moved):
                dest.replace(path)
            for key,value in old.items():
                prefs.setValue(key,value)
            prefs.sync()
            raise
    skipped=[]
    for path,expected in cleanup.items():
        try:
            if signature(path)!=expected:
                skipped.append(path)
                continue
            path.unlink()
        except (OSError,ValueError):
            skipped.append(path)
    return backup,skipped,mappings


class Recovery(QDialog):
    def __init__(self,parent,home,prefs):
        super().__init__(parent)
        self.home,self.prefs=home,prefs
        self.setWindowTitle("Reset Studio")
        area=self.screen().availableGeometry()
        self.resize(min(620, area.width()-32),min(420, area.height()-64))
        layout=QVBoxLayout(self)
        layout.setSpacing(XS)
        intro=QLabel("Reset preferences, layout and the recent files list. Projects, models, game files, "
                     "installed runners and approvals stay in place.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.workspace=QCheckBox("Restore default workspace and library locations")
        self.workspace.setChecked(True)
        self.bindings=QCheckBox("Reset runner selection and unlink local games")
        self.clean=QCheckBox("Delete the listed Studio shader cache and temporary job files")
        for option in (self.workspace,self.bindings,self.clean):
            layout.addWidget(option)
            option.toggled.connect(self.preview)
        from runner_confirm import PathLabel
        path_row=QHBoxLayout()
        path_row.addWidget(QLabel("Settings backup"))
        path_row.addWidget(PathLabel(home/"ResetBackups"),1)
        layout.addLayout(path_row)
        self.scope=QLabel()
        self.scope.setWordWrap(True)
        self.scope.setTextFormat(Qt.PlainText)
        layout.addWidget(self.scope)
        self.review=QPlainTextEdit()
        self.review.setReadOnly(True)
        self.review.setAccessibleName("Files to back up or delete")
        self.review.setStyleSheet("QPlainTextEdit {min-height:%dpx}" % (3*self.review.fontMetrics().lineSpacing()+6))
        layout.addWidget(self.review,1)
        folders=disclosure(layout, "Managed folders")
        layout.setStretch(layout.count()-1,1)
        self.tree=QTreeWidget()
        self.tree.setHeaderLabels(["Folder","Location"])
        self.tree.setRootIsDecorated(False)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
        self.tree.header().setStretchLastSection(True)
        for label,path in directories(home):
            item=QTreeWidgetItem([label,str(path)])
            item.setToolTip(0,label)
            item.setToolTip(1,str(path))
            self.tree.addTopLevelItem(item)
        self.tree.resizeColumnToContents(0)
        self.tree.itemDoubleClicked.connect(self.reveal)
        folders.addWidget(self.tree,1)
        layout.addStretch()
        row=QHBoxLayout()
        layout.addLayout(row)
        show=QPushButton("Open selected folder")
        show.setAutoDefault(False)
        show.setEnabled(False)
        show.hide()
        self.findChild(QToolButton,"disclosure").toggled.connect(show.setVisible)
        self.tree.currentItemChanged.connect(lambda item:show.setEnabled(item is not None))
        show.clicked.connect(self.reveal)
        row.addWidget(show)
        row.addStretch()
        cancel=QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        cancel.setDefault(True)
        row.addWidget(cancel)
        self.apply=QPushButton("Reset and reopen setup")
        self.apply.setAutoDefault(False)
        self.apply.clicked.connect(self.run)
        row.addWidget(self.apply)
        self.preview()

    def reveal(self):
        item=self.tree.currentItem()
        if item:
            try:
                open_path(package_storage.check_folder(Path(item.text(1))))
            except (OSError,ValueError):
                QMessageBox.warning(self,"Folder unavailable","Folder not created yet or drive disconnected.")

    def preview(self):
        self.apply.setEnabled(False)
        try:
            self.files={p:signature(p) for p in configuration(self.home,self.workspace.isChecked(),
                                                            self.bindings.isChecked()) if p.exists()}
            self.cleanup={p:signature(p) for p in generated(self.home)} if self.clean.isChecked() else {}
            if self.workspace.isChecked():
                self.scope.setText("Back up and update project and reference paths for the default workspace.")
                self.scope.setToolTip(str(self.home))
            else:
                self.scope.setText("Keep the current workspace and library locations.")
                self.scope.setToolTip("")
            lines=[]
            if self.clean.isChecked():
                if self.cleanup:
                    lines.extend(["Delete these generated files", *map(str,self.cleanup), ""])
                else:
                    lines.append("No temporary files to delete.")
            if self.files:
                lines.extend(["Back up and reset these settings", *map(str,self.files)])
            self.review.setPlainText("\n".join(lines))
            self.review.setVisible(bool(lines))
            self.apply.setEnabled(True)
        except (OSError,ValueError) as exc:
            self.scope.setText("Cannot preview this reset.")
            self.scope.setToolTip("")
            self.review.setPlainText(storage.message(exc))
            self.review.show()

    def run(self):
        try:
            backup,skipped,self.mappings=reset(self.home,self.prefs,self.workspace.isChecked(),self.bindings.isChecked(),
                                 self.files,self.cleanup)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            QMessageBox.warning(self,"Reset not completed",storage.message(exc))
            self.preview()
            return
        if skipped:
            QMessageBox.warning(self,"Cleanup incomplete",f"Kept {len(skipped)} locked or changed files. Backup in {backup}")
        self.accept()
