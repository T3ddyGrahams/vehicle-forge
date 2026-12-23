"""Studio recovery. Configuration is backed up, never recursively delete a folder."""
import os
from pathlib import Path
import re
import tempfile
import uuid

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QPlainTextEdit, QVBoxLayout, QTreeWidget, QTreeWidgetItem)

import workspace_paths as paths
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
        self.setWindowTitle("Reset Studio Configuration")
        self.resize(620,560)
        layout=QVBoxLayout(self)
        intro=QLabel("Reset preferences, layout and recent files, then reopen initial setup. "
                     "Projects, models, game resources, runner installations and approvals are kept.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.workspace=QCheckBox("Restore default workspace and library locations")
        self.workspace.setChecked(True)
        self.bindings=QCheckBox("Reset runner selection and remove local game bindings")
        self.clean=QCheckBox("Delete listed Qt shader cache files and temporary Studio job files")
        for option in (self.workspace,self.bindings,self.clean):
            layout.addWidget(option)
            option.toggled.connect(self.preview)
        self.review=QPlainTextEdit()
        self.review.setReadOnly(True)
        layout.addWidget(self.review)
        self.tree=QTreeWidget()
        self.tree.setHeaderLabels(["Managed folders","Location"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0,170)
        self.tree.header().setStretchLastSection(False)
        for label,path in directories(home):
            item=QTreeWidgetItem([label,str(path)])
            item.setToolTip(1,str(path))
            self.tree.addTopLevelItem(item)
        self.tree.resizeColumnToContents(1)
        self.tree.itemDoubleClicked.connect(self.reveal)
        layout.addWidget(self.tree)
        row=QHBoxLayout()
        layout.addLayout(row)
        show=QPushButton("Open selected folder")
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
            lines=["Back up and reset preferences and these settings in "+str(self.home/"ResetBackups"),
                   *map(str,self.files)]
            if self.workspace.isChecked():
                lines.append("Return to "+str(self.home)+". Back up and repair paths in returned projects and reference indexes.")
            if self.clean.isChecked():
                lines.extend(["Delete only these generated files:",*map(str,self.cleanup)] if self.cleanup else ["No eligible files."])
            self.review.setPlainText("\n".join(lines))
            self.apply.setEnabled(True)
        except (OSError,ValueError) as exc:
            self.review.setPlainText(storage.message(exc))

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
