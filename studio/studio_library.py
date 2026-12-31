"""Local project index. Installed packages never substitute for editable sources."""
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTreeWidget,
    QTreeWidgetItem, QHeaderView, QLineEdit, QComboBox, QMessageBox, QSizePolicy,
    QScrollArea, QBoxLayout, QPushButton, QToolButton)

from project import workspace_paths, HOME, package_storage, load
from glass_attributes import STREAM_REVISION
from vehicle_runtime import library, runners, studio_history
from vehicle_runtime.package_status import revision
from project_library import thumbnail_name
from vehicle_runtime.platform_support import open_path
from workspace import WorkspacePages, text, button
from editor_widgets import Caption
from design import COLORS, XS, S, M, L, XL, ICON, icon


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


class ActionStrip(QWidget):
    """Keep related commands together when the library gets narrow."""
    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.row = QHBoxLayout(self)
        self.row.setSpacing(S)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.left = QHBoxLayout()
        self.right = QHBoxLayout()
        for group in (self.left, self.right):
            group.setSpacing(S)
            self.row.addLayout(group)

    def reflow(self):
        margins = self.row.contentsMargins()
        needed = (self.left.minimumSize().width() + self.right.minimumSize().width()
                  + self.row.spacing() + margins.left() + margins.right())
        direction = QBoxLayout.TopToBottom if self.width() < needed else QBoxLayout.LeftToRight
        if self.row.direction() != direction:
            self.row.setDirection(direction)
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def event(self, event):
        if event.type() == QEvent.LayoutRequest and hasattr(self, "right"):
            self.reflow()
        return super().event(event)


class VehicleList(QTreeWidget):
    """Give the vehicle name priority over metadata on compact displays."""
    def __init__(self):
        super().__init__()
        self.setRootIsDecorated(False)
        self.setObjectName("library")
        self.setIconSize(QSize(56, 35))
        self.setHeaderLabels(["Vehicle", "Source", "Status", "Last modified"])
        self.setAccessibleName("Vehicle library")
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setStyleSheet("QTreeWidget#library::item {padding:4px 8px}")
        # The table and rail already own their vertical scrolling. Reserving
        # their full size hints would push the actions off a short screen.
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.setMinimumHeight(96)
        self.setTextElideMode(Qt.ElideRight)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in (1, 2, 3):
            header.setSectionResizeMode(i, QHeaderView.Fixed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        fm = self.fontMetrics()
        source = fm.horizontalAdvance("GTA V Enhanced") + XL
        date = fm.horizontalAdvance("30 Sep 2026  18:58") + XL
        self.setColumnHidden(3, width < source + date + 460)
        self.setColumnHidden(1, width < source + 318)
        self.setColumnWidth(1, source)
        self.setColumnWidth(2, min(242, max(120, width // 3)))
        self.setColumnWidth(3, date)


class DropArea(QWidget):
    """The icon and caption belong to the same drop receiver."""
    def __init__(self, ui):
        super().__init__()
        self.ui, self.hover = ui, False
        self.setAcceptDrops(True)
        self.setAccessibleName("Drop vehicle here")
        self.setToolTip("Drop one project, vehicle folder, archive, GLB, glTF or OBJ file.")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(42)
        self.setMaximumHeight(120)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QPen, QColor
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tint = COLORS["accent" if self.hover else "muted"]
        border = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(tint if self.hover else COLORS["edge"]), 1, Qt.DashLine))
        if self.hover:
            p.setBrush(QColor(COLORS["selected"]))
        p.drawRoundedRect(border, XS, XS)
        p.setPen(QColor(tint))
        if self.height() >= 70:
            icon("import", tint, XL).paint(p, (self.width()-XL)//2, self.height()//2-XL, XL, XL)
            border.adjust(0, XL+XS, 0, 0)
        p.drawText(border, Qt.AlignCenter, "Drop vehicle here")
        p.end()

    def dragEnterEvent(self, event):
        event.ignore()
        self.ui.dragEnterEvent(event)
        self.hover = event.isAccepted()
        self.update()

    def dragLeaveEvent(self, event):
        self.hover = False
        self.update()
        event.accept()

    def dropEvent(self, event):
        self.hover = False
        self.update()
        self.ui.dropEvent(event)


def command(box, title, action, glyph, hint, *, role=""):
    control = button(box, title, action)
    if role:
        control.setObjectName(role)
    control.setIcon(icon(glyph, COLORS["dark" if role == "primary" else "ink"], ICON))
    control.setIconSize(QSize(ICON, ICON))
    control.setToolTip(hint)
    return control


class StudioLibrary(QWidget):
    def __init__(self, ui):
        super().__init__()
        self.ui = ui
        self.system = None
        self.preview = None
        self.rows = []
        self.notice = ""
        self.notice_details = ""
        self.example_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))/"examples/kiri86/kiri86.vehicle"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.toolbar = self._toolbar()
        outer.addWidget(self.toolbar)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        body.addWidget(self._navigation())
        self.pages = WorkspacePages()
        self.pages.addWidget(self._library())
        body.addWidget(self.pages, 1)

    def _toolbar(self):
        from import_dialog import auto_import
        bar = ActionStrip()
        bar.setObjectName("viewBar")
        bar.setAttribute(Qt.WA_StyledBackground)
        bar.row.setContentsMargins(S, S, S, S)
        bar.row.setSpacing(XS)
        bar.left.setSpacing(XS)
        self.runner = command(bar.left, "Runner setup", self.configure_runner, "build",
                              "Choose the app that runs your game. You can edit offline.")
        def arrow():
            marker = QLabel()
            marker.setPixmap(icon("chevron-right", COLORS["dim"], M).pixmap(M, M))
            marker.setFixedWidth(M)
            bar.left.addWidget(marker)

        arrow()
        self.game = command(bar.left, "Game folder", self.configure_game, "folder",
                            "Choose your game folder if Studio couldn't find it.")
        arrow()
        self.import_vehicle = command(bar.left, "Import vehicle", lambda: auto_import(self.ui), "import",
                                      "Choose a model or archive. Studio finds a vehicle to supply the moving parts.",
                                      role="primary")
        bar.left.addStretch()
        self.settings = command(bar.right, "Settings", self.ui.settings_dialog, "settings",
                                "Manage your workspace, saved runners and Studio preferences.")
        self.launch = command(bar.right, "Launch game", self.ui.launch_game, "play",
                              "Play with installed vehicles. Install your latest edits first.")
        return bar

    def _navigation(self):
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setStyleSheet("QWidget#rail QPushButton {padding:5px 8px}")
        actions = QVBoxLayout(rail)
        actions.setContentsMargins(M, S, M, S)
        actions.setSpacing(XS)

        def link(title, action, glyph, hint):
            return command(actions, title, action, glyph, hint, role="ghost")

        actions.addWidget(heading("Workspace"))
        self.resume = link("Resume editing", lambda: self.ui.stack.setCurrentIndex(0), "chevron-right",
                           "Return to the open vehicle with your current edits.")
        link("Open project…", self.ui.open_file, "open", "Open a saved vehicle project.")
        link("New project…", self.ui.wizard, "new", "Start a new project from a GLB or glTF model.")
        link("Recover autosave…", self.ui.recover, "reset", "Open a backup as a new document.")
        actions.addSpacing(M)
        actions.addWidget(heading("Library"))
        self.all_button = link("All vehicles", self.show_all, "overview", "Show all projects, builds and installed vehicles.")
        self.recent_button = link("Recent projects", self.show_recent, "undo", "Find projects you recently opened.")
        self.installed_button = link("Installed vehicles", self.show_installed, "cube",
                                     "See installed vehicles and pending changes for the selected runner.")
        self.drop_target = DropArea(self.ui)
        actions.addSpacing(S)
        actions.addWidget(self.drop_target, 1)
        actions.addStretch()
        self.system_button = link("System", self.show_system, "diagnostics", "Check local tools and runtime requirements.")
        link("Quick start", self.ui.guide, "info", "Follow the steps from importing a model to driving it in the game.")
        from application_panel import updates, initial_version
        self.update_info = self.update_request = None
        self.update_button = link("Check for Updates", lambda: updates(self.ui, initial=self.update_info),
                                  "reset", "Review Studio releases")
        self.version = heading(initial_version(), "muted")
        actions.addWidget(self.version)
        for control in self._navigation_buttons():
            control.setCheckable(True)
            control.setStyleSheet("QPushButton:checked {background:%(selected)s;color:%(active)s}" % COLORS)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(rail)
        scroll.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Ignored)
        scroll.setFixedWidth(max(212, actions.minimumSize().width() + L))
        return scroll

    def show_update(self, info=None, *, request=None):
        """Keep the original sidebar action and its tab position across all states."""
        self.update_info, self.update_request = info, request
        control = self.update_button
        available = info is not None
        checking = request is not None
        title = "New Update Available" if available else "Checking for Updates..." if checking else "Check for Updates"
        control.setText(title)
        control.setAccessibleName(title)
        control.setToolTip("Review "+info["tag"] if available else title if checking else "Review Studio releases")
        control.setEnabled(not checking)
        role = "primary" if available else "ghost"
        if control.objectName() != role:
            control.setObjectName(role)
            # Studio's import glyph is the downward arrow over a download tray.
            control.setIcon(icon("import" if available else "reset", COLORS["dark" if available else "ink"], ICON))
            control.style().unpolish(control)
            control.style().polish(control)
            control.update()

    def _navigation_buttons(self):
        return self.all_button, self.recent_button, self.installed_button, self.system_button

    def _update_navigation(self):
        choice = self.filter.currentIndex()
        index = 3 if self.pages.currentIndex() else choice if choice in (1, 2) else 0
        for i, control in enumerate(self._navigation_buttons()):
            control.setChecked(i == index)

    def _library(self):
        page = QWidget()
        self.area = area = QVBoxLayout(page)
        area.setContentsMargins(L, M, L, M)
        area.setSpacing(M)
        top = QHBoxLayout()
        self.title = heading("Vehicle library", "hero")
        top.addWidget(self.title)
        self.total = heading("", "muted")
        top.addWidget(self.total)
        self.context = Caption(style="muted")
        self.context.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(self.context, 1)
        self.issue = QLabel()
        self.issue.setPixmap(icon("warning", COLORS["issue"], ICON).pixmap(ICON, ICON))
        top.addWidget(self.issue)
        area.addLayout(top)
        self.intro = text("")
        self.intro.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        area.addWidget(self.intro)

        self.search_bar = ActionStrip()
        self.query = QLineEdit()
        self.query.addAction(icon("search", COLORS["muted"], L), QLineEdit.LeadingPosition)
        self.query.setPlaceholderText("Search vehicles")
        self.query.setAccessibleName("Search vehicles")
        self.query.setToolTip("Search by vehicle name, model ID or source format.")
        self.query.setClearButtonEnabled(True)
        for control in self.query.findChildren(QToolButton):
            control.setObjectName("tool")
        self.query.setMinimumWidth(128)
        self.filter = QComboBox()
        self.filter.setAccessibleName("Show vehicles")
        self.filter.addItems(["All vehicles", "Recent projects", "Installed", "GLB / glTF", "GTA V", "Compiled"])
        self.filter.setToolTip("Choose which vehicles appear in this library.")
        self.order = QComboBox()
        self.order.setAccessibleName("Sort vehicles")
        self.order.addItems(["Last modified", "Name A–Z", "Source type"])
        self.order.setToolTip("Sort by modification time, name or source type.")
        self.search_bar.left.addWidget(self.query, 1)
        self.search_bar.right.addWidget(self.filter)
        self.search_bar.right.addWidget(self.order)
        area.addWidget(self.search_bar)
        self.list = VehicleList()
        area.addWidget(self.list, 1)
        self.empty = QWidget()
        empty = QVBoxLayout(self.empty)
        empty.setSpacing(S)
        empty.addStretch()
        self.empty_message = heading("", "head")
        self.empty_message.setAlignment(Qt.AlignCenter)
        self.empty_message.setWordWrap(True)
        empty.addWidget(self.empty_message)
        self.clear = QPushButton("Clear filters")
        self.clear.setToolTip("Show the full library and clear the search box.")
        self.clear.clicked.connect(self.show_all)
        empty.addWidget(self.clear, 0, Qt.AlignCenter)
        empty.addStretch()
        area.addWidget(self.empty, 1)
        self.example_bar = QWidget()
        sample = QHBoxLayout(self.example_bar)
        sample.setContentsMargins(0, 0, 0, 0)
        sample.setSpacing(L)
        self.sample_name = heading("Example project", "panelTitle")
        sample.addWidget(self.sample_name)
        sample.addWidget(Caption("Drag to rotate. Scroll to zoom.", "muted"), 1)
        self.example = command(sample, "Open example", self.open_example, "open",
                               "Explore this sample project before importing your own vehicle.")
        area.addWidget(self.example_bar)

        self.detail = text("")
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        area.addWidget(self.detail)
        self.commands = ActionStrip()
        area.addWidget(self.commands)
        row = self.commands.left
        self.folder = command(row, "Show files", self.show_files, "folder", "Open the project or package folder.")
        self.reinstall = command(row, "Install build…", self.reinstall_selected, "build",
                                 "Install a saved build after reviewing it.")
        self.remove = command(row, "Remove…", self.uninstall, "trash",
                              "Remove the installed vehicle after confirmation. Your editable project is kept.",
                              role="remove")
        row.addStretch()
        row = self.commands.right
        row.addStretch()
        self.compile = command(row, "Compile && Install", lambda: self.edit(True), "cube",
                               "Open the project, check it, then build and install it for the selected runner.")
        self.open = command(row, "Open project", self.edit, "open", "Continue editing the selected source project.",
                            role="primary")
        self.list.itemActivated.connect(lambda *_: self.edit())
        self.list.currentItemChanged.connect(self.selected)
        self.query.textChanged.connect(self.populate)
        self.filter.currentIndexChanged.connect(self.populate)
        self.order.currentIndexChanged.connect(self.populate)
        return page

    def _configure(self, dialog):
        if self.ui.proc or getattr(self.system, "job", None) or getattr(self.ui, "reading", False):
            self.ui.statusBar().showMessage("Wait for the current task before changing setup.", 5000)
            return
        dialog()

    def configure_runner(self):
        self._configure(self.ui.runner_dialog)

    def configure_game(self):
        self._configure(self.ui.prepare_references)

    def open_example(self):
        self.ui.open(self.example_path)

    def show_example(self, empty):
        available = empty and self.example_path.is_file()
        if available and self.preview is None:
            from viewport import View, scene
            from project import read_geometry_source
            from automotive import plan
            try:
                name = describe(load(self.example_path))[0]
                doc, blob = read_geometry_source(self.example_path.with_suffix(".glb"))
                parts, _ = scene(doc, blob, {}, 0)
                rows = plan(doc, {})
            except (OSError, KeyError, ValueError, IndexError, TypeError, AttributeError):
                available = False
            else:
                self.sample_name.setText(name)
                self.preview = View()
                self.preview.setMinimumSize(240, 130)
                self.preview.set_source(self.example_path.with_suffix(".glb"),doc,blob)
                self.preview.parts, self.preview.rows = parts, rows
                self.preview.setAccessibleName("Example vehicle preview")
                self.preview.setToolTip("Drag to rotate. Scroll to zoom. Double-click to fit.")
                self.area.insertWidget(2, self.preview, 1)
        if self.preview is not None:
            self.preview.setVisible(available)
        self.example_bar.setVisible(available)
        self.intro.setVisible(bool(self.intro.text()))
        self.search_bar.setVisible(not empty)
        self.total.setVisible(not empty)
        self.title.setText("Import your first vehicle" if empty else "Vehicle library")

    def show_system(self):
        if self.system is None:
            from system_page import SystemPage
            self.system = SystemPage(self)
            self.pages.addWidget(self.system)
        else:
            self.system.refresh()
        self.pages.setCurrentWidget(self.system)
        self._update_navigation()

    def show_library(self):
        self.pages.setCurrentIndex(0)
        self._update_navigation()

    def _select_filter(self, index):
        self.show_library()
        with QSignalBlocker(self.query), QSignalBlocker(self.filter):
            self.query.clear()
            self.filter.setCurrentIndex(index)
        self.populate()
        if self.list.isVisible():
            self.list.setFocus()
        elif self.clear.isVisible():
            self.clear.setFocus()
        else:
            self.import_vehicle.setFocus()

    def show_all(self):
        self._select_filter(0)

    def show_recent(self):
        self._select_filter(1)

    def show_installed(self):
        self._select_filter(2)

    def reload(self):
        ui = self.ui
        self.resume.setVisible(bool(ui.p))
        self.rows = []
        # A long setup or recovery message must not be clipped inside the runner name.
        full = ui.library_error or ui.session_note or "Local workspace"
        label, _, action = full.partition(" · ")
        if ui.library_error:
            label = "Check runner"
            action = "Can't verify installed vehicles. Check Runner setup."
        elif label == "Offline":
            action = "Set up a runner to install and play."
        self.context.setText(label)
        self.context.setToolTip(full)
        self.intro.setText(action.replace(" · ", "\n"))
        self.intro.setToolTip(full)
        self.issue.setVisible(bool(ui.library_error))
        self.issue.setToolTip(ui.library_error)
        ui.profile_button.setText(ui.fontMetrics().elidedText(label,Qt.ElideRight,176))
        ui.profile_button.setToolTip(full+"\nChange runner")
        installed = {r["modelId"]:r for r in ui.packages}
        self.installed = installed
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
            # A matching model ID alone is not evidence that a specific source
            # produced an installed package. Old installations have no receipt.
            linked = False
            if model in installed:
                try:
                    linked = studio_history.owns(runners.directory(ui.runner_key), model,
                                                 studio_history.key_for(file), revision(installed[model]))
                except (ValueError, OSError, RuntimeError):
                    pass
            if linked or model not in installed:
                seen.add(model)
            self.rows.append((name, model, kind, file, stamp, linked,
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
        self.notice = ("Couldn't open one project. " if skipped == 1 else
                       f"Couldn't open {skipped} projects. " if skipped else "")
        self.notice_details = package_notice
        if package_notice:
            self.notice += "Can't read saved builds. Check your workspace in Settings. "
        for model in sorted(ui.package_states.keys()-installed.keys()-seen):
            self.rows.append((model,model,"Session",None,0,False,model in builds,False))
        from project_library import location
        try:
            path = location(HOME)
            if not path.is_dir() and (path != HOME/"Projects" or path.exists()):
                self.notice += "Can't find your projects. Reconnect the drive or check Settings. "
        except (OSError,ValueError,KeyError) as exc:
            self.notice += "Check your project folder in Settings. "
            self.notice_details = (package_notice + "\n" + str(exc)).strip()
        if self.notice:self.notice+="\n"
        self.populate()

    def populate(self, *_):
        previous = self.list.currentItem()
        selected = previous.data(0, Qt.UserRole) if previous else None
        keep = None
        blocker = QSignalBlocker(self.list)
        self.list.clear()
        q = self.query.text().casefold().strip()
        choice = self.filter.currentIndex()
        order = self.order.currentIndex()
        welcome = not self.rows and not q and choice == 0
        self.show_example(welcome)
        self._update_navigation()
        for row in sorted(self.rows, key=lambda r: (-r[4], r[0].casefold(), r[2])[order]):
            name, model, kind, file, stamp, installed, compiled, recent = row
            if not (True, recent, installed or kind=="Session", kind in ("GLB","GLTF"), kind.startswith("GTA V"), compiled)[choice]:
                continue
            if q not in " ".join((name, model, kind)).casefold():
                continue
            state = self.ui.package_states.get(model,"Compiled" if compiled else "Project")
            if file and not installed and model in self.installed:
                state = "ID in use (unlinked)"
            date = datetime.fromtimestamp(stamp).strftime("%d %b %Y  %H:%M") if stamp else "—"
            item = QTreeWidgetItem([name, kind, state, date])
            item.setData(0, Qt.UserRole, row)
            try:
                image = thumbnail(file) if file else None
            except (OSError,ValueError,KeyError,TypeError):
                image = None
            if image and not image.is_file():
                image = file.with_suffix(".png")
            item.setIcon(0, QIcon(str(image)) if image and image.is_file() else icon("wheels", COLORS["muted"]))
            version = self.installed[model]["identity"]["version"] if installed else None
            item.setToolTip(2, f"{state}\nVersion    {version}" if version else state)
            location = file or (self.builds[model].parent if kind == "Build" else self.ui.package_library()/model)
            item.setToolTip(0, f"{name}\nModel ID    {model}\nSource    {kind}\nLast modified    {date}\n{location}")
            self.list.addTopLevelItem(item)
            # Equal model IDs alone cannot distinguish a project and an unlinked package.
            if selected and (model, file, kind) == (selected[1], selected[3], selected[2]):
                keep = item
        count = self.list.topLevelItemCount()
        self.total.setText(f"{count} of {len(self.rows)}" if count != len(self.rows)
                           else f"{count} item" + ("" if count == 1 else "s"))
        self.list.setVisible(bool(count))
        self.empty.setVisible(not count and (not welcome or self.example_bar.isHidden()))
        self.clear.setVisible(not welcome)
        if not count:
            message = "No matching vehicles"
            if welcome:
                message = "Drop a vehicle here or choose Import vehicle."
            elif not q and choice == 1:
                message = "No recently opened projects"
            elif not q and choice == 2:
                message = "Check your installation" if self.ui.library_error else "No installed vehicles to show"
            self.empty_message.setText(message)
        self.list.setCurrentItem(keep or self.list.topLevelItem(0))
        blocker.unblock()
        self.selected()

    def selected(self, *_):
        item = self.list.currentItem()
        row = item.data(0, Qt.UserRole) if item else None
        self.commands.setVisible(bool(row))
        for control, available in (
                (self.open, row and row[3]), (self.compile, row and row[3]),
                (self.folder, row and (row[3] or row[5] or row[2] == "Build")),
                (self.remove, row and row[5]), (self.reinstall, row and row[1] in self.builds)):
            control.setEnabled(bool(available))
            control.setVisible(bool(available))
        self.compile.setText("Update vehicle" if row and row[5] else "Compile && Install")
        self.reinstall.setText("Reinstall…" if row and row[5] else "Install build…")
        message = ""
        if row:
            if not row[3]:
                message = "Open the original project to edit this vehicle."
            if row[2] == "Build":
                message = "Saved build. Open the original project to edit it."
            if row[2] == "Session":
                message = "Rebuild game startup to finish removal."
            if row[3] and not row[5] and row[1] in self.installed:
                message += "\nAnother installation uses this ID. Check it before replacing the vehicle."
            elif row[3] and (row[5] or row[6]):
                manifest = self.ui.package_library()/row[1]/"package.json" if row[5] else self.builds[row[1]]
                if manifest.is_file() and row[4] > manifest.stat().st_mtime:
                    message += "\nYour project has newer edits. Rebuild to include them."
                if row[5]:
                    rig = self.installed[row[1]].get("nativeArticulation")
                    streams = rig.get("glassStreams") if isinstance(rig,dict) else None
                    if type(streams) is int and 0 < streams < STREAM_REVISION:
                        message += "\nChoose Update vehicle to replace the older glass or lamp layout."
        detail = (self.notice + message).strip()
        self.detail.setToolTip("\n".join(filter(None, (detail, self.notice_details,
                                                      item.toolTip(0) if item else ""))))
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))

    def edit(self, compile_now=False):
        item = self.list.currentItem()
        if item:
            path = item.data(0, Qt.UserRole)[3]
            if path and self.ui.open(path) and compile_now:
                self.ui.build(True)

    def reinstall_selected(self):
        row=self.list.currentItem().data(0,Qt.UserRole)
        self.ui.install_build(model=row[1])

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
            self.ui.say("Wait for the current job to finish before removing a vehicle.", "warning")
            return
        model = self.list.currentItem().data(0, Qt.UserRole)[1]
        for i in range(self.ui.installed.count()):
            if self.ui.installed.item(i).data(Qt.UserRole) == model:
                self.ui.installed.setCurrentRow(i)
                self.ui.uninstall()
                return
