"""Local project index. Installed packages never substitute for editable sources."""
import os
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTreeWidget,
    QTreeWidgetItem, QHeaderView, QLineEdit, QComboBox, QMessageBox, QSizePolicy, QScrollArea)

from project import workspace_paths, HOME, package_storage, load
from project_library import thumbnail_name
from vehicle_runtime import library
from vehicle_runtime.platform_support import open_path
from workspace import text, button, icon


def describe(p):
    source = Path(p.get("source", ""))
    gta = p.get("gta5")
    kind = ("GTA V " + str(gta.get("edition", ""))).strip() if isinstance(gta, dict) else source.suffix[1:].upper()
    name = p.get("name") or p.get("modelName")
    if not name or name.lower() in ("import", "vehicle"):
        name = p.get("model") or source.stem
    make = p.get("manufacturer", "").strip()
    if make and not name.casefold().startswith(make.casefold()):
        name = make + " " + name
    return name, kind or "Project"


def thumbnail(file):
    return workspace_paths.location(HOME) / "Thumbnails" / thumbnail_name(file)


def project_paths(recent):
    from project_library import location
    try:
        root = location(HOME)
        projects = [*root.glob("*.vehicle"), *root.glob("*/*.vehicle"), *root.glob("*/vehicle.json")]
    except (OSError,ValueError,KeyError,TypeError):
        projects = []
    return dict.fromkeys([*map(Path, recent), *projects])


def heading(label, role="head"):
    w = QLabel(label)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


class StudioLibrary(QWidget):
    def __init__(self, ui):
        super().__init__()
        self.ui = ui
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QHBoxLayout()
        header.setSpacing(10)
        header.setContentsMargins(24, 16, 24, 16)
        logo = QLabel()
        logo.setPixmap(ui.windowIcon().pixmap(44, 44))
        header.addWidget(logo)
        title = QVBoxLayout()
        title.addWidget(heading("Vehicle Forge", "hero"))
        title.addWidget(text("Create native GTA VI vehicles from GLB, glTF and GTA V mods."))
        header.addLayout(title, 1)
        for label, fn, glyph in [("Launch Game", ui.launch_game, 0xe768), ("Quick Start", ui.guide, 0xe82d), ("Settings", ui.settings_dialog, 0xe713)]:
            button(header, label, fn).setIcon(icon(glyph))
        outer.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setMinimumWidth(222)
        actions = QVBoxLayout(rail)
        actions.setContentsMargins(16, 20, 16, 16)
        actions.setSpacing(8)
        rail_scroll = QScrollArea()
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setWidget(rail)
        body.addWidget(rail_scroll)
        actions.addWidget(heading("START", "eyebrow"))
        def link(label, fn, glyph, primary=False):
            b = button(actions, label, fn, primary)
            b.setIcon(icon(glyph, "#092c2b" if primary else "#70dec9"))
            b.setIconSize(QSize(19, 19))
            return b
        self.resume = link("Resume editing", lambda: ui.stack.setCurrentIndex(0), 0xe72a)
        link("Create new vehicle", ui.wizard, 0xe710, True)
        link("Open project…", ui.open_file, 0xe8e5)
        actions.addSpacing(9)
        actions.addWidget(heading("IMPORT", "eyebrow"))
        link("GLB / glTF", ui.import_file, 0xe8b5)
        from gta5_import import import_vehicle
        link("GTA V vehicle", lambda: import_vehicle(ui), 0xe804)
        actions.addWidget(text("GTA V  ·  Experimental reader"))
        actions.addStretch()
        link("Installed vehicles", self.show_installed, 0xe7b8)
        link("Recover autosave…", ui.recover, 0xe777)
        rail_scroll.setFixedWidth(max(rail.minimumWidth(), actions.minimumSize().width())+14)
        area = QVBoxLayout()
        area.setContentsMargins(20, 18, 20, 16)
        area.setSpacing(12)
        body.addLayout(area, 1)
        self.title = heading("Vehicle library")
        area.addWidget(self.title)
        self.example_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))/"examples/kiri86/kiri86.vehicle"
        self.preview = None
        self.area = area
        line = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search by vehicle, model ID or source")
        self.query.setClearButtonEnabled(True)
        self.filter = QComboBox()
        self.filter.addItems(["All vehicles", "Recent projects", "Installed", "GLB / glTF", "GTA V", "Compiled"])
        self.order = QComboBox()
        self.order.addItems(["Last modified", "Name A–Z", "Source type"])
        line.addWidget(self.query, 1)
        line.addWidget(self.filter)
        line.addWidget(self.order)
        area.addLayout(line)
        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setObjectName("library")
        self.list.setIconSize(QSize(56, 35))
        self.list.setHeaderLabels(["Vehicle", "Source", "Local status"])
        self.list.setAccessibleName("Vehicle library")
        h = self.list.header()
        h.setStretchLastSection(False)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in (1, 2):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        area.addWidget(self.list, 1)
        self.example = button(area, "Explore the Kiri '86 example", self.open_example)
        self.example.setIcon(icon(0xe804))
        self.detail = text("")
        self.detail.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        area.addWidget(self.detail)
        row = QHBoxLayout()
        area.addLayout(row)
        self.folder = button(row, "Show files", self.show_files)
        self.remove = button(row, "Uninstall…", self.uninstall)
        row.addStretch()
        self.compile = button(row, "Recompile", lambda: self.edit(True))
        self.open = button(row, "Open project", self.edit, True)
        self.list.itemActivated.connect(lambda *_: self.edit())
        self.list.currentItemChanged.connect(self.selected)
        self.query.textChanged.connect(self.populate)
        self.filter.currentIndexChanged.connect(self.populate)
        self.order.currentIndexChanged.connect(self.populate)
        self.rows = []

    def open_example(self):
        self.ui.open(self.example_path)

    def show_example(self, empty):
        available = empty and self.example_path.is_file()
        if available and self.preview is None:
            from viewport import View, scene
            from project import read_geometry_source
            from automotive import plan
            try:
                doc, blob = read_geometry_source(self.example_path.with_suffix(".glb"))
                parts, _ = scene(doc, blob, {}, 0)
                rows = plan(doc, {})
            except (OSError, KeyError, ValueError, IndexError, TypeError):
                self.example.hide()
                return
            self.preview = View()
            self.preview.setMinimumSize(240, 150)
            self.preview.set_source(self.example_path.with_suffix(".glb"),doc,blob)
            self.preview.parts, self.preview.rows = parts, rows
            self.preview.setToolTip("Drag to orbit · Scroll to zoom · Double-click to frame")
            self.area.insertWidget(1, self.preview, 1)
        if self.preview is not None:
            self.preview.setVisible(available)
        self.example.setVisible(available)
        self.title.setText("Kiri '86   /   Example project" if available else "Vehicle library")
        for control in (self.list, self.query, self.filter, self.order, self.folder, self.remove, self.compile, self.open):
            control.setVisible(not available)

    def show_installed(self):
        self.query.clear()
        self.filter.setCurrentIndex(2)
        self.filter.setFocus()

    def reload(self):
        ui = self.ui
        self.resume.setVisible(bool(ui.p))
        self.rows = []
        installed = {r["modelId"]:r for r in ui.packages}
        builds = {}
        package_notice = ""
        try:
            manifests = list(package_storage.builds(HOME).glob("*/native/package.json"))
        except (ValueError,OSError) as exc:
            manifests = []
            package_notice = str(exc)+" "
        for file in manifests:
            try:
                model = load(file)["modelId"]
                if isinstance(model,str) and (model not in builds or file.stat().st_mtime > builds[model].stat().st_mtime):
                    builds[model] = file
            except (OSError, ValueError, TypeError, KeyError):
                continue
        seen = set()
        recent = list(map(Path, ui.recent()))
        skipped = 0
        for file in project_paths(recent):
            try:
                p = load(file)
                name, kind = describe(p)
                model = p["model"]
                stamp = file.stat().st_mtime
                if not isinstance(model, str):
                    raise ValueError()
            except (OSError, ValueError, AttributeError, KeyError, TypeError):
                skipped += 1
                continue
            seen.add(model)
            self.rows.append((name, model, kind, file, stamp, model in installed,
                              model in builds, file in recent))
        for model, record in installed.items():
            if model not in seen:
                file = ui.package_library()/model/"package.json"
                self.rows.append((library.display_name(record["identity"]), model, "Package", None,
                                  file.stat().st_mtime if file.is_file() else 0, True, True, False))
        self.builds = builds
        for model in sorted(builds.keys()-installed.keys()-seen):
            try:
                stamp=builds[model].stat().st_mtime
            except OSError:
                continue
            self.rows.append((model,model,"Build",None,stamp,False,True,False))
            seen.add(model)
        self.notice = f"Skipped {skipped} unreadable project(s). " if skipped else ""
        for model in sorted(ui.package_states.keys()-installed.keys()-seen):
            self.rows.append((model,model,"Session",None,0,False,model in builds,False))
        from project_library import location
        try:
            path = location(HOME)
            if not path.is_dir() and (path != HOME/"Projects" or path.exists()):
                self.notice += "Project library unavailable. Reconnect its drive or change Settings. "
        except (OSError,ValueError,KeyError) as exc:
            self.notice += "Project library settings invalid: "+str(exc)+" "
        self.notice += package_notice
        self.notice += (ui.library_error or ui.session_note)+"\n"
        self.populate()

    def populate(self, *_):
        self.list.clear()
        self.show_example(not self.rows and self.filter.currentIndex()==0)
        q = self.query.text().casefold().strip()
        choice = self.filter.currentIndex()
        order = self.order.currentIndex()
        for row in sorted(self.rows, key=lambda r: (-r[4], r[0].casefold(), r[2])[order]):
            name, model, kind, file, stamp, installed, compiled, recent = row
            if not (True, recent, installed or model in self.ui.package_states, kind in ("GLB","GLTF"), kind.startswith("GTA V"), compiled)[choice]:
                continue
            if q not in " ".join((name, model, kind)).casefold():
                continue
            state = self.ui.package_states.get(model,"Compiled" if compiled else "Project")
            item = QTreeWidgetItem([name+"\n"+model, kind, state])
            item.setData(0, Qt.UserRole, row)
            try:
                image = thumbnail(file) if file else None
            except (OSError,ValueError,KeyError,TypeError):
                image = None
            if image and not image.is_file():
                image = file.with_suffix(".png")
            item.setIcon(0, QIcon(str(image)) if image and image.is_file() else icon(0xe804, "#64d9c2"))
            item.setToolTip(2,state)
            item.setToolTip(0, str(file or (self.builds[model].parent if kind=="Build" else self.ui.package_library()/model)))
            self.list.addTopLevelItem(item)
        self.list.setCurrentItem(self.list.topLevelItem(0))
        self.selected()

    def selected(self, *_):
        item = self.list.currentItem()
        row = item.data(0, Qt.UserRole) if item else None
        for b in (self.open, self.compile):
            b.setEnabled(bool(row and row[3]))
        self.folder.setEnabled(bool(row and (row[3] or row[5] or row[2]=="Build")))
        self.remove.setEnabled(bool(row and row[5]))
        message = ("No matches. Try another filter or search." if self.rows else
                   "Drop a project, GLB, glTF or GTA V archive here to begin.")
        if row:
            date = datetime.fromtimestamp(row[4]).strftime("%d %b %Y  %H:%M")
            message = date+"   ·   "+(str(row[3]) if row[3] else "Installed package only. Open the source project to edit.")
            if row[2]=="Build":
                message=date+" · Local build only. Open the source project to edit or recompile."
            if row[2]=="Session":
                message="Staged session only. Rebuild startup to apply removal."
            if row[3] and (row[5] or row[6]):
                message += "\nProject"+(" / Compiled" if row[6] else "")
                message += "\nStatus matches the model ID. Saved edits may need rebuilding."
        self.detail.setToolTip(message)
        self.detail.setText(self.notice+message)

    def edit(self, compile_now=False):
        item = self.list.currentItem()
        if item:
            path = item.data(0, Qt.UserRole)[3]
            if path and self.ui.open(path) and compile_now:
                self.ui.build(False)

    def show_files(self):
        item = self.list.currentItem()
        if not item:
            return
        row = item.data(0, Qt.UserRole)
        try:
            path = self.ui.package_library()/row[1] if row[5] else (row[3] or self.builds[row[1]]).parent
            if not path.is_dir():
                raise ValueError("Folder unavailable. Reopen the library to refresh.")
            open_path(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Vehicle library", str(exc))

    def uninstall(self):
        if self.ui.proc:
            QMessageBox.information(self, "Vehicle library", "Wait for the current job to finish.")
            return
        model = self.list.currentItem().data(0, Qt.UserRole)[1]
        for i in range(self.ui.installed.count()):
            if self.ui.installed.item(i).text().split()[0] == model:
                self.ui.installed.setCurrentRow(i)
                self.ui.uninstall()
                return
