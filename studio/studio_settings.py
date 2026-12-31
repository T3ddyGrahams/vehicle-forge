"""Studio preferences and the entry points to existing setup and recovery tools.

The editable settings are drafts. Explicit management actions keep their own
verification and confirmation flows. None of these options belong in a project.
"""
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (QObject, QRunnable, QSettings, QSignalBlocker, QSize,
                            Qt, QThreadPool, Signal)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
    QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget)

from design import COLORS, TYPE, XS, S, M, L, ICON, CONTROL, disclosure, icon
from property_controls import NumericField


def _integer(prefs, key, default, low, high):
    try:
        value = int(prefs.value(key, default))
        if low <= value <= high:
            return value
    except (ValueError, TypeError, OverflowError):
        pass
    return default


def antialias_samples(prefs=None):
    """Read the same bootstrap preferences before Qt creates the GL surface."""
    if prefs is None:
        prefs = QSettings("VehicleForge", "VehicleForge")
    samples = _integer(prefs, "viewportSamples", 4, 0, 8)
    return samples if samples in (0, 2, 4, 8) else 4


@dataclass(frozen=True)
class AudioPreferences:
    volume: int
    device: str
    interior: bool
    response: float


def audio_preferences(prefs):
    return AudioPreferences(
        _integer(prefs, "previewVolume", 35, 0, 100),
        prefs.value("previewDevice", "", type=str),
        prefs.value("previewInterior", False, type=bool),
        _integer(prefs, "previewResponse", 100, 50, 200) / 100.,
    )


def restore_startup(ui):
    """Called only on an ordinary start, after setup and command-line handling."""
    if ui.p or ui.proc or getattr(ui, "reading", False):
        return
    page = ui.prefs.value("startupPage", "library")
    if page == "installed":
        ui.landing.show_installed()
    elif page == "recent":
        from project import HOME, workspace_paths
        try:
            for name in ui.recent():
                path = Path(name)
                if (path.is_absolute() and path.suffix.lower() == ".vehicle"
                        and not workspace_paths.inactive_project(HOME, path)):
                    ui.open(path)
                    return
        except (OSError, ValueError, TypeError, KeyError) as exc:
            ui.activity.report(str(exc), error=True)


def apply_camera(ui):
    """Use the Studio camera command. It never writes to the model."""
    picker = ui.camera_picker
    index = _integer(ui.prefs, "cameraHome", 0, 0, picker.count() - 1)
    if 0 <= index < picker.count():
        picker.setCurrentIndex(index)
        ui.camera(index)


def dimension_text(ui, dims, *, fitted):
    """Raw coordinates are not necessarily metres. Only convert a known scale."""
    from donor_matching import reviewed
    metres = 1. if fitted else (reviewed(ui.p) or {}).get("metres")
    units = ui.prefs.value("displayUnits", "metric")
    german = ui.prefs.value("studioLanguage", "en") == "de"
    if type(metres) not in (int, float) or metres not in (1., .01, .001, .0254, 100.):
        factor, unit = 1., "Quelle" if german else "source units"
    elif units == "imperial":
        factor, unit = metres / .3048, "ft"
    else:
        factor, unit = metres, "m"
    label = " × ".join(f"{x*factor:.2f}" for x in dims) + " " + unit
    ui._display_dimensions = (tuple(dims), fitted, label)
    return label


# Only translate presentation strings. Keep keys, inspector tabs, shortcuts,
# combo data, model identifiers and the original diagnostic text unchanged.
_NAVIGATION = {
    "Game folder": "Spielordner", "Recent projects": "Letzte Projekte",
    "Open example": "Beispiel öffnen", "Clear filters": "Filter löschen",
    "Editor help": "Begriffshilfe",
    "File": "Datei", "Edit": "Bearbeiten", "View": "Ansicht", "Vehicle": "Fahrzeug",
    "Tools": "Werkzeuge", "Build": "Erstellen", "Help": "Hilfe",
    "Workspace": "Arbeitsbereich", "Scene": "Szene", "Settings": "Einstellungen", "Settings…": "Einstellungen…",
    "Local setup...": "Lokale Einrichtung…", "Preview support report...": "Supportbericht ansehen…",
    "Original game files && resources...": "Spieldateien und Ressourcen…",
    "Import GLB / glTF": "GLB / glTF importieren", "Import GTA V Vehicle": "GTA-V-Fahrzeug importieren",
    "Refresh GTA V textures as a copy": "GTA-V-Texturen als Kopie aktualisieren",
    "Import diagnostics": "Importdiagnose", "Export source package": "Quellpaket exportieren",
    "Auto Configure Vehicle": "Fahrzeug automatisch einrichten", "Lighting...": "Beleuchtung…",
    "Engine sound...": "Motorgeräusch…", "Inspect handling": "Fahrverhalten prüfen",
    "Validate project": "Projekt prüfen", "Open build directory": "Build-Ordner öffnen",
    "Quick Start Guide": "Schnelleinstieg", "GTA V import guide": "GTA-V-Importanleitung",
    "Microsoft runtime terms": "Bedingungen der Microsoft-Laufzeit",
    "Runner setup…": "Runner einrichten…", "Install a saved build…": "Gespeicherten Build installieren…",
    "Restore previous vehicle…": "Frühere Fahrzeugversion wiederherstellen…",
    "Check game startup": "Spielstart prüfen", "Compile and install": "Kompilieren und installieren",
    "Launch Game": "Spiel starten",
    "Preferences": "Einstellungen", "Welcome": "Startseite", "All vehicles": "Alle Fahrzeuge",
    "New vehicle": "Neues Fahrzeug", "New project…": "Neues Projekt…",
    "Open project…": "Projekt öffnen…", "Open project": "Projekt öffnen",
    "Save project": "Projekt speichern", "Duplicate project": "Projekt duplizieren",
    "Resume editing": "Weiter bearbeiten", "Import vehicle": "Fahrzeug importieren",
    "Installed vehicles": "Installierte Fahrzeuge", "Recover autosave…": "Sicherung laden…",
    "System": "System", "Runner setup": "Runner einrichten", "Quick start": "Schnellstart",
    "Undo edit": "Rückgängig", "Redo edit": "Wiederholen", "Restore layout": "Layout zurücksetzen",
    "Reset layout": "Layout zurücksetzen", "Viewport only": "Nur 3D-Ansicht",
    "Hierarchy": "Hierarchie", "Output panel": "Ausgabe", "Compile vehicle": "Kompilieren",
    "Overview": "Übersicht", "Import & Geometry": "Import & Geometrie", "Materials": "Materialien",
    "Wheels & Suspension": "Räder & Fahrwerk", "Lighting": "Beleuchtung", "Windows & Glass": "Scheiben",
    "Engine Sound": "Motorgeräusch", "Doors & Panels": "Türen & Klappen", "Interior & Seats": "Innenraum & Sitze",
    "Physics & Handling": "Physik & Fahrverhalten", "Donor Vehicle": "Spenderfahrzeug", "Launch game": "Spiel starten",
    "Damage & Collision": "Schaden & Kollision", "Build & Install": "Erstellen & Installieren",
}

_CONTRAST = """
QLabel#muted, QLabel#eyebrow {color:%(ink)s}
QLineEdit:enabled,QAbstractSpinBox:enabled,QComboBox:enabled,QTreeView:enabled,
QListView:enabled,QPushButton:enabled {border-color:%(edge)s}
QLineEdit:focus,QAbstractSpinBox:focus,QComboBox:focus,QTreeView:focus,
QListView:focus,QPushButton:focus,QToolButton:focus {border-color:%(accent)s}
""" % COLORS


def apply_application(ui):
    """Use only the current Studio window. Do not change the system locale or theme."""
    ui.pause.setChecked(ui.prefs.value("pauseScroll", False, type=bool))
    german = ui.prefs.value("studioLanguage", "en") == "de"
    contrast = ui.prefs.value("strongContrast", False, type=bool)
    style = ui.styleSheet().removesuffix(_CONTRAST) + (_CONTRAST if contrast else "")
    if style != ui.styleSheet():
        ui.setStyleSheet(style)
    if german != getattr(ui, "_german_nav", False):
        def translate(key):
            return _NAVIGATION.get(key, key) if german else key

        ui.workspace_title.setText(translate("Workspace"))
        ui.scene_title.setText(translate("Scene"))
        for name, menu in [("Vehicle Forge", ui.forge_menu), *ui.menus.items()]:
            menu.setTitle(translate(name))
            for action in menu.actions():
                original = action.property("studioCaption") or action.text()
                if original in _NAVIGATION:
                    action.setProperty("studioCaption", original)
                    # These are also toolbar commands. Compact mode uses iconText.
                    short = action.iconText()
                    action.setText(translate(original))
                    action.setIconText(short)
                    control = ui.tools.widgetForAction(action)
                    if control:
                        control.setAccessibleName(translate(original))
        for button in ui.landing.findChildren(QPushButton):
            original = button.property("studioCaption") or button.text()
            if original in _NAVIGATION:
                button.setProperty("studioCaption", original)
                button.setText(translate(original))
        for index in range(ui.nav.count()):
            item = ui.nav.item(index)
            original = item.data(Qt.UserRole + 31) or item.text()
            name = original.strip()
            if name in _NAVIGATION:
                item.setData(Qt.UserRole + 31, original)
                item.setText(original.replace(name, translate(name)))
                description = item.data(Qt.UserRole + 32) or item.data(Qt.AccessibleTextRole)
                item.setData(Qt.UserRole + 32, description)
                item.setData(Qt.AccessibleTextRole, translate(name) if german else description)
                if index < ui.section_picker.count():
                    ui.section_picker.setItemText(index, translate(name))
                    ui.section_picker.setItemData(index, translate(name), Qt.AccessibleTextRole)
        if ui.nav.currentItem():
            ui.heading.setText(ui.nav.currentItem().text().strip())
        ui.section_picker.setItemText(ui.nav.count(), translate("Hierarchy"))
        ui._german_nav = german
    wheels=getattr(ui,"wheel_panel",None)
    if wheels and wheels.active() and wheels.frame is not None:
        wheels.draw(*wheels.frame)
    # Refresh read-only captions without generating geometry or syncing edits.
    if ui.p and hasattr(ui, "_display_dimensions"):
        dims, fitted, old = ui._display_dimensions
        new = dimension_text(ui, dims, fitted=fitted)
        if old != new:
            for field in (ui.stats, ui.lod_info):
                if old in field.text():
                    field.setText(field.text().replace(old, new, 1))
            if old in ui.stats.toolTip():ui.stats.setToolTip(ui.stats.toolTip().replace(old,new,1))
            report = ui.resources.toPlainText().splitlines()
            if len(report) > 1 and old in report[1]:
                report[1] = report[1].replace(old, new, 1)
                ui.resources.setPlainText("\n".join(report))


def runner_snapshot(home, key):
    """Reuse the active resource profile and the launcher's status formatter."""
    import game_resources
    from runner_status import format_status, unavailable_status
    from runner_confirm import profile_caption
    from runner_setup import task_for
    from vehicle_runtime import runners
    from workspace import saved_runner_labels

    paths, issues = {}, []
    try:
        resources = game_resources.read(home)
        paths["game"] = resources["profiles"].get(resources["active"], {}).get("directory")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append(str(exc))
    try:
        paths["profiles"] = "\n".join(saved_runner_labels(key))
        if key != runners.REFERENCE or (runners.directory(key) / "multi-host.json").is_file():
            info = runners.inspect(key, display=True)
            conflict = runners.target_conflict(key, info)
            paths["runner"] = str(Path(info.get("original_path") or info["path"]).parent)
            row = dict(info, error=conflict) if conflict else info
            paths["name"] = profile_caption(row)
            paths["unverified"] = bool(row.get("origin_unverified"))
            paths["experimental"] = row.get("compatibility") == "Experimental"
            paths["problem"] = row.get("error") or row.get("installation_issue") or row.get("native_game_error")
            paths["status"] = format_status(row)
            if not paths["problem"]:
                bound = row.get("game") not in (None, "unknown", "unavailable", "unconfigured")
                paths["action"] = task_for(row, bound)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append(str(exc))
    if issues:
        paths["problem"] = "\n".join(map(str, filter(None, (paths.get("problem"), *issues))))
        paths["status"] = "\n".join(filter(None, (paths.get("status"), unavailable_status("\n".join(issues)))))
    return paths


class _Reply(QObject):
    ready = Signal(int, object)


class _Inspect(QRunnable):
    """No file digest or candidate probe on the event loop."""
    def __init__(self, generation, home, key):
        super().__init__()
        self.reply = _Reply()
        self.generation, self.home, self.key = generation, home, key

    def run(self):
        try:
            result = runner_snapshot(self.home, self.key)
        except Exception as exc:
            result = {"status": str(exc), "problem": str(exc) or type(exc).__name__}
        self.reply.ready.emit(self.generation, result)


class _IdentifyDecoder(QRunnable):
    """Fingerprint a selected file. Choosing it never executes it."""
    def __init__(self, generation, path):
        super().__init__()
        self.reply = _Reply()
        self.generation, self.path = generation, path

    def run(self):
        from engine_sound.references import decoder_id
        try:
            result = (self.path, decoder_id(self.path), "")
        except (ValueError, OSError) as exc:
            result = ("", "", str(exc))
        self.reply.ready.emit(self.generation, result)


_SECTIONS = (
    ("general", "settings", "General", "Allgemein"),
    ("workspace", "folder", "Workspace", "Arbeitsbereich"),
    ("runners", "play", "Game & Runners", "Spiel & Runner"),
    ("viewport", "cube", "Viewport", "3D-Ansicht"),
    ("audio", "sound", "Audio", "Audio"),
    ("advanced", "diagnostics", "Advanced", "Erweitert"),
)


def _line(message="", role="muted", *, selectable=False):
    item = QLabel()
    item.setTextFormat(Qt.PlainText)
    item.setText(message)
    item.setObjectName(role)
    item.setWordWrap(True)
    item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    if selectable:
        item.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
    return item


def _button(layout, name, action, *, role="", glyph=None):
    button = QPushButton(name)
    button.setAutoDefault(False)
    if role:
        button.setObjectName(role)
    if glyph:
        button.setIcon(icon(glyph, COLORS["muted"]))
    button.clicked.connect(lambda: action())
    layout.addWidget(button)
    return button


def _form(layout):
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    form.setHorizontalSpacing(L)
    form.setVerticalSpacing(S)
    layout.addLayout(form)
    return form


def _choice(form, name, pairs, selected, *, key=""):
    box = QComboBox()
    box.setAccessibleName(name)
    box.setObjectName(key)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(8)
    box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    for title, value in pairs:
        box.addItem(title, value)
    box.setCurrentIndex(max(0, box.findData(selected)))
    form.addRow(name, box)
    return box


def _check(layout, name, checked):
    option = QCheckBox(name)
    option.setChecked(checked)
    layout.addWidget(option)
    return option


def _number(form, title, low, high, value, reset, suffix):
    field = QSpinBox()
    field.setRange(low, high)
    field.setSuffix(suffix)
    field.setValue(value)
    field.setKeyboardTracking(False)
    form.addRow(title, NumericField(field, title, reset=reset))
    return field


def _actions(layout):
    line = QHBoxLayout()
    line.setSpacing(S)
    layout.addLayout(line)
    return line


class _FolderEdit(QLineEdit):
    """Keep the original value for editing, copying and storage validation."""
    def paintEvent(self, event):
        if self.hasFocus() or self.fontMetrics().horizontalAdvance(self.text()) <= self.width() - 6:
            return super().paintEvent(event)
        from PySide6.QtWidgets import QStyle, QStyleOptionFrame, QStylePainter
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_LineEditContents, option, self).adjusted(2, 0, -2, 0)
        with QStylePainter(self) as painter:
            painter.drawPrimitive(QStyle.PE_PanelLineEdit, option)
            painter.setPen(self.palette().text().color())
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                             self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, rect.width()))


class Settings(QDialog):
    def __init__(self, ui, home, section="general"):
        super().__init__(ui)
        self.ui, self.home, self.prefs = ui, home, ui.prefs
        self.german = self.prefs.value("studioLanguage", "en") == "de"
        self.generation = 0
        self.probed = self.devices_loaded = False
        t = self._t
        self.setObjectName("studioSettings")
        self.setWindowTitle(t("Vehicle Forge settings", "Vehicle Forge Einstellungen"))
        self.setStyleSheet("""
            QListWidget#settingsCategories {background:%(rail)s; border:1px solid %(rail)s}
            QListWidget#settingsCategories:focus {border-color:%(edge)s}
            QListWidget#settingsCategories::item {padding:6px 8px; border-left:3px solid transparent}
            QListWidget#settingsCategories::item:selected {border-left-color:%(accent)s}
            QLabel#settingsTitle {font-size:%(section)dpt; font-weight:600}
            QWidget#settingsFooter {border-top:1px solid %(line)s}
        """ % {**COLORS, **TYPE})
        area = self.screen().availableGeometry()
        self.resize(min(836, area.width()-32), min(598, area.height()-64))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = _actions(outer)
        body.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsCategories")
        self.nav.setAccessibleName(t("Settings categories", "Einstellungskategorien"))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.nav.setIconSize(QSize(ICON, ICON))
        self.pages = QStackedWidget()
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        for key, glyph, en, de in _SECTIONS:
            title = t(en, de)
            item = QListWidgetItem(icon(glyph, COLORS["muted"]), "  " + title, self.nav)
            item.setSizeHint(QSize(0, CONTROL + S))
            item.setData(Qt.UserRole, key)
            item.setData(Qt.AccessibleTextRole, title)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setObjectName(key)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            panel = QWidget()
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(L, L, L, L)
            layout.setSpacing(S)
            layout.addWidget(_line(title, "settingsTitle"))
            getattr(self, "_" + key)(layout)
            layout.addStretch()
            scroll.setWidget(panel)
            self.pages.addWidget(scroll)
        longest = max(self.nav.fontMetrics().horizontalAdvance(self.nav.item(i).text())
                      for i in range(self.nav.count()))
        self.nav.setFixedWidth(max(178, longest + ICON + 3*L))
        footer = QWidget()
        footer.setObjectName("settingsFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(L, M, L, M)
        actions.setSpacing(S)
        self.message = _line()
        actions.addWidget(self.message, 1)
        _button(actions, t("Cancel", "Abbrechen"), self.reject)
        self.save = _button(actions, t("Save settings", "Speichern"), self.accept, role="primary")
        self.save.setToolTip(t("Save preferences", "Einstellungen speichern") + "\nCtrl+Enter")
        outer.addWidget(footer)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.save.click)
        for key, step in (("Ctrl+PgUp", -1), ("Ctrl+PgDown", 1)):
            QShortcut(QKeySequence(key), self, activated=lambda d=step:
                      self.nav.setCurrentRow((self.nav.currentRow() + d) % self.nav.count()))
        self.nav.currentRowChanged.connect(self._select)
        self.folder.currentTextChanged.connect(self._destination)
        self._destination()
        self.go("workspace" if self.unavailable and section == "general" else section)
        self.nav.setFocus()

    def _t(self, english, german):
        return german if self.german else english

    def go(self, key):
        self.nav.setCurrentRow(next((i for i in range(self.nav.count())
                                    if self.nav.item(i).data(Qt.UserRole) == key), 0))

    def _select(self, row):
        if row < 0:
            return
        self.pages.setCurrentIndex(row)
        key = self.pages.currentWidget().objectName()
        if key == "runners" and not self.probed:
            self._inspect()
        elif key == "audio" and not self.devices_loaded:
            self._devices()

    def _busy(self):
        return bool(self.ui.proc or getattr(self.ui, "reading", False)
                    or getattr(self.ui.landing.system, "job", None))

    def _general(self, layout):
        t = self._t
        form = _form(disclosure(layout, t("Application", "Anwendung"), True))
        self.language = _choice(form, t("Language", "Sprache"),
                                [("English", "en"), ("Deutsch", "de")],
                                self.prefs.value("studioLanguage", "en"), key="studioLanguage")
        form.addRow(_line(t("Settings and navigation only. Tools stay in English.",
                             "Nur für Einstellungen und Navigation. Werkzeuge bleiben englisch.")))
        self.appearance = _choice(form, t("Appearance", "Design"),
            [(t("Studio dark", "Studio dunkel"), False), (t("Higher contrast", "Mehr Kontrast"), True)],
            self.prefs.value("strongContrast", False, type=bool), key="strongContrast")
        self.units = _choice(form, t("Display units", "Anzeigeeinheiten"),
            [(t("Metric", "Metrisch"), "metric"), ("Imperial", "imperial")],
            self.prefs.value("displayUnits", "metric"), key="displayUnits")
        self.units.setToolTip(t("Metres and centimetres or feet and inches. Display only.",
                                 "Meter und Zentimeter oder Fuß und Zoll. Nur für die Anzeige."))
        self.startup = _choice(form, t("On startup", "Beim Start"),
            [(t("Vehicle library", "Fahrzeugbibliothek"), "library"),
             (t("Last saved project", "Letztes gespeichertes Projekt"), "recent"),
             (t("Installed vehicles", "Installierte Fahrzeuge"), "installed")],
            self.prefs.value("startupPage", "library"), key="startupPage")
        editing = disclosure(layout, t("Editing and recovery", "Bearbeitung und Wiederherstellung"), True)
        self.seconds = _number(_form(editing), t("Autosave interval", "Sicherungsintervall"),
                                15, 3600, _integer(self.prefs, "autosave", 120, 15, 3600), 120, " s")
        self.seconds.setToolTip(t("Recovery copies are separate from saved projects.",
                                   "Sicherungen liegen getrennt vom gespeicherten Projekt."))
        self.context = _check(editing, t("Show seat and wheel guides", "Hilfslinien für Sitze und Räder"),
                              self.prefs.value("contextGuides", True, type=bool))
        self.manual = _check(editing, t("Check vehicle and donor on GLB or glTF import",
                                        "Bei GLB oder glTF Fahrzeug und Spender prüfen"),
                             self.prefs.value("reviewImport", False, type=bool))
        from application_panel import add_settings
        add_settings(self, layout)
        bar = _actions(layout)
        self.reset_layout = _check(bar, t("Reset layout on save", "Layout beim Speichern zurücksetzen"), False)
        _button(bar, t("General defaults", "Standardwerte"), self._general_defaults)
        bar.addStretch()

    def _general_defaults(self):
        for box in (self.language, self.units, self.startup, self.appearance):
            box.setCurrentIndex(0)
        self.seconds.setValue(120)
        self.context.setChecked(True)
        self.manual.setChecked(False)

    def _workspace(self, layout):
        from project_library import location
        from vehicle_runtime import package_storage
        import workspace_paths
        from studio_recovery import selection
        from storage_review import show_review

        t, home = self._t, self.home
        self.state = selection(home)
        self.current = Path(self.state["locations"].get(self.state["active"], home))
        self.unavailable = False
        group = disclosure(layout, t("Workspace location", "Speicherort"), True)
        try:
            workspace_paths.root(home)
            projects, builds = location(home), package_storage.builds(home)
            self.unavailable = not projects.is_dir() and projects != home/"Projects"
        except (OSError, ValueError, TypeError, KeyError):
            self.unavailable = True
        if self.unavailable:
            group.addWidget(_line(t("Workspace not found. Reconnect the drive or choose a folder.",
                                    "Arbeitsbereich fehlt. Laufwerk verbinden oder Ordner wählen."), "error"))
        from runner_confirm import PathLabel
        self.active_folder = PathLabel(self.current)
        self.active_folders = _form(group)
        self.active_folders.addRow(t("Active folder", "Aktiver Ordner"), self.active_folder)
        self.folder = folder = QComboBox()
        folder.setAccessibleName(t("Workspace location", "Arbeitsbereich"))
        folder.setObjectName("workspaceLocation")
        folder.setMinimumContentsLength(12)
        folder.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        folder.setEditable(True)
        folder.setLineEdit(_FolderEdit())
        folder.view().setTextElideMode(Qt.ElideMiddle)
        folder.setInsertPolicy(QComboBox.NoInsert)
        folder.setCompleter(None)
        folder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for path in (home, *self.state["locations"].values(), self.current):
            self._pick(path)
        row = _actions(group)
        row.addWidget(folder, 1)
        _button(row, t("Browse…", "Auswählen…"), self._browse, glyph="open")
        self.note = _line()
        group.addWidget(self.note)
        bar = _actions(group)
        _button(bar, t("Open folder", "Ordner öffnen"), self._reveal, glyph="folder")
        _button(bar, t("Use default folder", "Standardordner"), lambda: self._pick(home))
        bar.addStretch()
        if self.unavailable:
            _button(layout, t("Recovery options", "Wiederherstellung"), lambda: self.go("advanced"))
            return
        actions = disclosure(layout, t("Storage and recovery", "Speicher und Sicherungen"), True)
        row = _actions(actions)
        review = _button(row, t("Review storage…", "Speicher prüfen…"),
                         lambda: show_review(self, home, editing=bool(self.ui.p)), role="reviewStorage")
        review.setEnabled(not self._busy())
        restore = _button(row, t("Recover autosave…", "Sicherung laden…"), self.ui.recover)
        restore.setEnabled(not self._busy())
        row.addStretch()
        review.setToolTip(t("Review usage and removable cache files before deleting.",
                             "Belegung und entbehrliche Cachedateien vor dem Löschen prüfen."))
        folders = _form(disclosure(layout, t("Folders and caches", "Ordner und Caches")))
        for name, path in (
            (t("Projects", "Projekte"), projects),
            (t("Compiled packages", "Kompilierte Pakete"), builds),
            (t("Recovery", "Sicherungen"), self.current/"Recovery"),
            (t("Dependencies", "Abhängigkeiten"), self.current/"Studio"/"wheels"),
            (t("Startup data", "Startdaten"), self.current/"Compression"),
            (t("Qt shaders", "Qt-Shader"), home/"cache"),
        ):
            folders.addRow(name, _line(str(path), selectable=True))

    def _pick(self, path):
        label = str(path)
        if self.folder.findText(label) < 0:
            self.folder.addItem(label)
        self.folder.setCurrentText(label)
        self.folder.lineEdit().setCursorPosition(0)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, self._t("Choose workspace folder",
                                                               "Arbeitsbereich wählen"), self.folder.currentText())
        if path:
            self._pick(Path(path))

    def _reveal(self):
        import workspace_storage
        from vehicle_runtime import package_storage
        from vehicle_runtime.platform_support import open_path
        try:
            open_path(package_storage.check_folder(self._target()))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, self._t("Workspace", "Arbeitsbereich"), workspace_storage.message(exc))

    def _target(self):
        return Path(self.folder.currentText().strip())

    def _destination(self):
        import workspace_storage
        target = self._target()
        self.folder.setToolTip(str(target))
        changed = target != self.current
        self.active_folders.setRowVisible(self.active_folder, changed)
        message, error = "", False
        if changed:
            try:
                kind, _ = workspace_storage.destination(self.home, target, self.state)
                message = (self._t("Save to open this workspace without copying.",
                                   "Zum Öffnen ohne Kopieren speichern.") if kind == "open" else
                           self._t("Choose move, copy or start empty after saving.",
                                   "Nach dem Speichern verschieben, kopieren oder leer beginnen."))
            except (OSError, ValueError) as exc:
                message, error = workspace_storage.message(exc), True
        self.note.setText(message)
        self.note.setVisible(changed)
        self.message.setText(self._t("Check the workspace location.", "Speicherort prüfen.") if error else
                             self._t("Workspace change pending.", "Arbeitsbereich wird gewechselt.") if changed else "")
        self.save.setEnabled(not error)

    def activate_workspace(self):
        """Keep the original validation, migration, path rebasing and cleanup checks."""
        import workspace_paths
        import workspace_storage
        from workspace import workspace_choice
        from storage_review import storage_task
        target = self._target()
        if target == self.current:
            return True
        if self._busy():
            raise ValueError(self._t("Finish the current job before switching workspaces.",
                                     "Vor dem Wechsel den aktuellen Vorgang beenden."))
        state = workspace_paths.state(self.home)
        if state != self.state:
            raise ValueError(self._t("Storage changed. Reopen Settings.", "Speicherort geändert. Einstellungen neu öffnen."))
        kind, _ = workspace_storage.destination(self.home, target, state)
        mode = workspace_choice(self.ui, target, kind == "open")
        if mode is None:
            return False
        mappings = storage_task(self.ui, self._t("Checking and activating workspace…",
                                                  "Arbeitsbereich prüfen und öffnen…"),
                                lambda: workspace_storage.activate(self.home, target, action=mode))
        previous, self.current = self.current, target
        self.state = workspace_paths.state(self.home)
        self.ui.refresh_storage(mappings)
        if mode == "move":
            self.ui.offer_workspace_cleanup(previous, target, mappings)
        return True


    def _runners(self, layout):
        t = self._t
        from vehicle_runtime import platform_support
        self.runner_notice = _line(role="error", selectable=True)
        self.runner_notice.hide()
        layout.addWidget(self.runner_notice)
        setup = disclosure(layout, t("Selected runner", "Aktiver Runner"), True)
        self.runner_summary = _line()
        setup.addWidget(self.runner_summary)
        row = _actions(setup)
        can_edit = platform_support.IS_WINDOWS and not self._busy()
        _button(row, t("Choose folder…", "Ordner wählen…"),
                lambda: self._configure(browse=True), glyph="folder").setEnabled(can_edit)
        _button(row, t("Saved runners…", "Gespeicherte Runner…"),
                lambda: self._configure(saved=True)).setEnabled(can_edit)
        row.addStretch()
        integration = disclosure(layout, t("Setup and repair", "Einrichtung und Reparatur"), True)
        row = _actions(integration)
        _button(row, t("Game files…", "Spieldateien…"),
                lambda: self._configure(game=True)).setEnabled(not self._busy())
        _button(row, t("Runner setup…", "Runner einrichten…"),
                self._configure).setEnabled(can_edit)
        self.retry = _button(row, t("Recheck", "Neu prüfen"), self._inspect)
        row.addStretch()
        details = disclosure(layout, t("Folders and diagnostics", "Ordner und Diagnose"))
        self.paths = {}
        form = _form(details)
        for key, title in (("game", t("Original game", "Originalspiel")),
                           ("runner", t("Runner folder", "Runner-Ordner")),
                           ("profiles", t("Saved runners", "Gespeicherte Runner"))):
            value = self.paths[key] = _line(selectable=True)
            form.addRow(title, value)
        self.status = _line(selectable=True)
        details.addWidget(self.status)

    def _inspect(self):
        self.probed = True
        self.generation += 1
        self.runner_summary.setText(self._t("Checking files…", "Dateien werden geprüft…"))
        self.runner_summary.setToolTip("")
        self.runner_notice.setText(self.ui.library_error)
        self.runner_notice.setVisible(bool(self.ui.library_error))
        for label in self.paths.values():
            label.clear()
        self.retry.setEnabled(False)
        self.status.setText(self._t("Checking local files…", "Lokale Dateien werden geprüft…"))
        job = _Inspect(self.generation, self.home, self.ui.runner_key)
        job.reply.ready.connect(self._checked, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    def _checked(self, generation, result):
        if self.generation != generation:
            return
        self.retry.setEnabled(True)
        for key, label in self.paths.items():
            label.setText(result.get(key) or self._t("Not configured", "Nicht eingerichtet"))
        t = self._t
        self.status.setText(result.get("status") or t("No runner selected.", "Kein Runner gewählt."))
        messages = [self.ui.library_error]
        if result.get("unverified"):
            messages.append(t("Runner origin unverified. Gameplay unconfirmed.",
                              "Herkunft des Runners ungeprüft. Spielbetrieb unbestätigt."))
        elif result.get("experimental"):
            messages.append(t("Experimental compatibility.", "Kompatibilität experimentell."))
        messages.append(result.get("problem"))
        if not result.get("problem"):
            messages.append({
                "source": t("Check runner support in setup.", "Runner-Unterstützung in der Einrichtung prüfen."),
                "repair": t("Check the installed components.", "Installierte Komponenten prüfen."),
                "runtime": t("Runner files are missing or incompatible.", "Runner-Dateien fehlen oder sind inkompatibel."),
                "check": t("Check the runner installation.", "Runner-Installation prüfen."),
                "bind": t("Check the game folder.", "Spielordner prüfen."),
            }.get(result.get("action")))
        notice = "\n".join(dict.fromkeys(map(str, filter(None, messages))))
        self.runner_notice.setText(notice)
        self.runner_notice.setVisible(bool(notice))
        name = result.get("name")
        note = self.ui.session_note if name else ""
        if note.startswith("Offline · "):
            note = ""
        elif " · " in note:
            note = note.partition(" · ")[2].replace(" · ", "\n")
        self.runner_summary.setText("\n".join(filter(None, (name, note))) or
                                    t("Choose a runner to install and play.", "Runner zum Installieren und Spielen wählen."))
        self.runner_summary.setToolTip(result.get("runner") or "")

    def _configure(self, *, game=False, browse=False, saved=False):
        if self._busy():
            return
        if game:
            self.ui.prepare_references()
        else:
            self.ui.runner_dialog(browse, saved=saved)
        self._inspect()

    def _viewport(self, layout):
        t = self._t
        world = self.ui.environment_panel
        quality = disclosure(layout, t("Studio preview", "Studio-Vorschau"), True)
        form = _form(quality)
        self.quality = self._borrow(form, t("Preview quality", "Vorschauqualität"), world.level)
        self.samples = _choice(form, t("Anti-aliasing", "Kantenglättung"),
            [(t("Off", "Aus"), 0), ("2× MSAA", 2), ("4× MSAA", 4), ("8× MSAA", 8)],
            antialias_samples(self.prefs), key="viewportSamples")
        self.samples.setToolTip(t("Requires graphics driver support.", "Benötigt Unterstützung durch den Grafiktreiber."))
        restart = _line(t("Restart Studio to apply anti-aliasing.", "Für die Kantenglättung Studio neu starten."))
        restart.hide()
        quality.addWidget(restart)
        initial = self.samples.currentIndex()
        self.samples.currentIndexChanged.connect(lambda index: restart.setVisible(index != initial))
        self.options = {}
        translations = {"backdrop": "Hintergrund anzeigen", "shadows": "Dynamische Schatten", "glossy": "Detaillierte Reflexionen",
                        "filtering": "Umgebung filtern", "ao": "Umgebungsverdeckung",
                        "bloom": "Leuchtende Lampen", "extra": "Zusätzliche Lichtprojektionen"}
        from PySide6.QtWidgets import QGridLayout
        grid = QGridLayout()
        grid.setVerticalSpacing(XS)
        quality.addLayout(grid)
        for key, source in world.switches.items():
            if key in ("indicator", "markings"):
                continue
            option = QCheckBox(t(source.text(), translations.get(key, source.text())))
            option.setChecked(source.isChecked())
            grid.addWidget(option, *divmod(len(self.options), 2))
            self.options[key] = option
        camera = _form(disclosure(layout, t("Camera and selection", "Kamera und Auswahl"), True))
        self.selection = self._borrow(camera, t("Selection style", "Auswahlstil"), self.ui.selection_style)
        self.camera = self._borrow(camera, t("Home view", "Startansicht"), self.ui.camera_picker)
        self.camera.setCurrentIndex(_integer(self.prefs, "cameraHome", 0, 0, self.camera.count()-1))
        self.camera.setToolTip(t("Used when opening a model or resetting the camera.",
                                 "Beim Öffnen eines Modells und beim Zurücksetzen der Kamera."))
        self.lift_cm = float(world.world.height)
        self.lift = QDoubleSpinBox()
        self.lift.setKeyboardTracking(False)
        self._lift_units()
        self.lift_control = NumericField(self.lift, t("Ground lift", "Bodenhöhe"), reset=0.)
        camera.addRow(self.lift.accessibleName(), self.lift_control)
        self.lift.valueChanged.connect(self._set_lift)
        self.units.currentIndexChanged.connect(self._lift_units)


    def _set_lift(self, value):
        self.lift_cm = max(-50., min(50., value * self.cm_per_unit))

    def _lift_units(self):
        imperial = self.units.currentData() == "imperial"
        self.cm_per_unit = 2.54 if imperial else 1.
        with QSignalBlocker(self.lift):
            self.lift.setDecimals(3 if imperial else 2)
            self.lift.setRange(-50. / self.cm_per_unit, 50. / self.cm_per_unit)
            self.lift.setSingleStep(.1 if imperial else .5)
            self.lift.setSuffix(" in" if imperial else " cm")
            self.lift.setValue(self.lift_cm / self.cm_per_unit)
        if hasattr(self, "lift_control"):
            self.lift_control.sync()

    def _borrow(self, form, name, source):
        # The toolbar owns the model. Only the draft selection is independent.
        box = QComboBox()
        box.setAccessibleName(name)
        box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(8)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if self.german:
            labels = {"Low":"Niedrig", "Medium":"Mittel", "High":"Hoch",
                      "Perspective":"Perspektive", "Front":"Vorne", "Rear":"Hinten",
                      "Left":"Links", "Right":"Rechts", "Top":"Oben",
                      "Wireframe Overlay (Default)":"Drahtgitter (Standard)",
                      "Outline Only":"Nur Umriss", "Solid Highlight":"Auswahl füllen"}
            for i in range(source.count()):
                caption = source.itemText(i)
                box.addItem(source.itemIcon(i), labels.get(caption, caption), source.itemData(i))
        else:
            box.setModel(source.model())
        box.setCurrentIndex(source.currentIndex())
        form.addRow(name, box)
        return box

    def _audio(self, layout):
        t = self._t
        prefs = audio_preferences(self.prefs)
        output = disclosure(layout, t("Playback", "Wiedergabe"), True)
        form = _form(output)
        self.device = _choice(form, t("Output device", "Ausgabegerät"),
                              [(t("System default", "Systemstandard"), "")], "", key="previewDevice")
        self.device_key = prefs.device
        self.volume = _number(form, t("Preview volume", "Lautstärke"), 0, 100, prefs.volume, 35, " %")
        self.interior = _check(output, t("Listen from inside the cabin", "Im Fahrzeuginnenraum hören"),
                               prefs.interior)
        self.device_note = _line()
        output.addWidget(self.device_note)
        synth = disclosure(layout, t("Engine synthesis", "Motorsynthese"), True)
        self.response = _number(_form(synth), t("RPM response", "Drehzahlreaktion"), 50, 200,
                                 round(prefs.response * 100), 100, " %")
        self.response.setToolTip(t("Higher values change RPM faster during preview.",
                                    "Höhere Werte ändern die Drehzahl in der Vorschau schneller."))
        self.audio_status = _line()
        synth.addWidget(self.audio_status)
        clips = disclosure(layout, t("Local samples", "Lokale Hörproben"), True)
        from editor_widgets import Caption
        self.fx_dir = self.prefs.value("engineSampleRoot", "", type=str)
        self.decoder_path = self.prefs.value("engineDecoderPath", "", type=str)
        self.decoder_hash = self.prefs.value("engineDecoderDigest", "", type=str)
        self.decoder_generation = 0
        row = _actions(clips)
        self.fx_text = Caption()
        row.addWidget(self.fx_text, 1)
        choose = _button(row,t("Choose folder…","Ordner wählen…"),self._sample_folder,glyph="folder")
        choose.setToolTip(t("Use one subfolder per sound profile. Samples stay on this computer.",
                            "Pro Klangprofil einen Unterordner wählen. Dateien bleiben auf diesem Computer."))
        self.fx_clear = _button(row,t("Clear","Lösen"),lambda:self._sample_folder(clear=True))
        self.fx_clear.setAccessibleName(t("Clear sample folder","Hörprobenordner lösen"))
        row = _actions(clips)
        self.decoder_text = Caption()
        row.addWidget(self.decoder_text,1)
        self.decoder_choose = _button(row,t("Choose FFmpeg…","FFmpeg wählen…"),self._decoder)
        self.decoder_choose.setToolTip(t("Optional for XMA2 and Opus. Studio checks the selected program before each use.",
                                         "Optional für XMA2 und Opus. Studio prüft das Programm vor jeder Verwendung."))
        self.decoder_clear = _button(row,t("Clear","Lösen"),self._clear_decoder)
        self.decoder_clear.setAccessibleName(t("Forget FFmpeg","FFmpeg entfernen"))
        clips.addWidget(_line(t("WAV works directly. XMA2 and Opus use FFmpeg.",
                                "WAV funktioniert direkt. XMA2 und Opus benötigen FFmpeg.")))
        self._describe_samples()

    def _describe_samples(self):
        self.fx_text.setText((Path(self.fx_dir).name or self.fx_dir) if self.fx_dir else
                             self._t("No sample folder", "Kein Hörprobenordner"))
        self.fx_text.setToolTip(self.fx_dir)
        self.fx_clear.setEnabled(bool(self.fx_dir))
        self.decoder_text.setText(Path(self.decoder_path).name if self.decoder_path else
                                  self._t("No decoder selected", "Kein Decoder gewählt"))
        self.decoder_text.setToolTip(self.decoder_path + "\nSHA-256  "+self.decoder_hash if self.decoder_hash else "")
        self.decoder_clear.setEnabled(bool(self.decoder_path))

    def _sample_folder(self, *, clear=False):
        if clear:
            self.fx_dir = ""
        else:
            folder = QFileDialog.getExistingDirectory(self,self._t("Local engine samples","Lokale Motoraufnahmen"))
            if not folder:
                return
            self.fx_dir = folder
        self._describe_samples()

    def _clear_decoder(self):
        self.decoder_generation += 1
        self.decoder_path = self.decoder_hash = ""
        self.decoder_choose.setEnabled(True)
        self._describe_samples()

    def _decoder(self):
        name, _ = QFileDialog.getOpenFileName(self, self._t("Choose installed FFmpeg", "Installiertes FFmpeg wählen"),
                                              "", "FFmpeg (ffmpeg.exe ffmpeg)")
        if not name:
            return
        self.decoder_generation += 1
        self.decoder_choose.setEnabled(False)
        self.decoder_text.setText(self._t("Reading file…", "Datei wird gelesen…"))
        job = _IdentifyDecoder(self.decoder_generation, name)
        job.reply.ready.connect(self._decoder_identified, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    def _decoder_identified(self, generation, result):
        if self.decoder_generation != generation or not self.isVisible():
            return
        self.decoder_choose.setEnabled(True)
        self._describe_samples()
        name, digest, error = result
        if error:
            self.decoder_text.setText(error)
            return
        box=QMessageBox(QMessageBox.Question,"FFmpeg",self._t(
            "Allow this local program to decode compressed engine previews?",
            "Dieses Programm zum Dekodieren komprimierter Motoraufnahmen zulassen?"),
            QMessageBox.Yes | QMessageBox.No,self)
        box.setDefaultButton(QMessageBox.No)
        box.setTextFormat(Qt.PlainText)
        box.setInformativeText(name)
        box.setDetailedText("SHA-256  " + digest)
        if box.exec()==QMessageBox.Yes:
            self.decoder_path,self.decoder_hash=name,digest
            self._describe_samples()

    def _devices(self):
        from engine_sound.player import preview_devices
        from engine_panel import preview_issue
        self.devices_loaded = True
        try:
            devices = preview_devices()
        except (OSError, AttributeError):
            devices = {}
        for key, (_, label) in devices.items():
            self.device.addItem(label, key)
        self.missing_device = bool(self.device_key and self.device_key not in devices)
        if self.missing_device:
            self.device.addItem(self._t("Saved output unavailable", "Gespeichertes Gerät fehlt"), self.device_key)
        self.device.setCurrentIndex(self.device.findData(self.device_key))
        self.device.currentIndexChanged.connect(self._device_info)
        self._device_info()
        issue = preview_issue()
        if issue == "Live preview requires Windows.":
            issue = self._t("Live preview requires Windows.", "Die Audiovorschau benötigt Windows.")
        elif issue == "This Studio installation lacks the optional preview module. You can still save engine settings.":
            issue = self._t("Preview module missing. You can still save settings.",
                            "Vorschaumodul fehlt. Speichern bleibt möglich.")
        self.audio_status.setText(issue)
        self.audio_status.setVisible(bool(issue))

    def _device_info(self):
        key = self.device.currentData()
        unavailable = self.missing_device and key == self.device_key
        self.device_note.setText(self._t("Reconnect the output or choose another device.",
                                         "Gerät anschließen oder eine andere Ausgabe wählen."))
        self.device_note.setVisible(unavailable)
        self.device.setToolTip(self._t("Changes only the output for Studio previews.",
                                       "Ändert nur das Ausgabegerät der Studio-Vorschau."))

    def _advanced(self, layout):
        from support_report import preview
        t = self._t
        support = disclosure(layout, t("Diagnostics and logs", "Diagnose und Protokolle"), True)
        self.pause = _check(support, t("Pause scrolling in build output", "Scrollen in der Ausgabe pausieren"),
                            self.ui.pause.isChecked())
        row = _actions(support)
        _button(row, t("Export Diagnostic Report", "Diagnosebericht exportieren"), lambda: preview(self.ui, parent=self))
        _button(row, t("Export build output…", "Ausgabe exportieren…"), self.ui.export_log)
        row.addStretch()
        tools = disclosure(layout, t("Maintenance", "Wartung"), True)
        dependencies = _button(tools, t("Manage components…", "Komponenten verwalten…"),
                               self._dependencies, glyph="build")
        dependencies.setEnabled(not self._busy())
        dependencies.setToolTip(t("Check Studio requirements, the texture encoder and the GTA V reader.",
                                  "Studio, Texturencoder und GTA-V-Reader prüfen."))
        from application_panel import add_maintenance
        add_maintenance(self, layout)
        recovery = disclosure(layout, t("Recovery", "Wiederherstellung"), True)
        reset = _button(recovery, t("Reset Studio…", "Studio zurücksetzen…"),
                        lambda: self.ui.recovery_dialog(self), role="remove")
        reset.setEnabled(not self._busy())
        reset.setToolTip(t("Review what will change before resetting. Source models stay in place.",
                          "Änderungen vor dem Zurücksetzen prüfen. Quelldateien bleiben erhalten."))

    def _dependencies(self):
        from system_page import FeatureSetup
        if self._busy():
            return
        dialog = FeatureSetup(self, None)
        dialog.setWindowTitle(self._t("Studio dependencies", "Studio-Abhängigkeiten"))
        area = self.screen().availableGeometry()
        dialog.resize(min(836, area.width()-32), min(598, area.height()-64))
        dialog.exec()
        dialog.deleteLater()

    def commit(self):
        from application_panel import channel
        ui, prefs = self.ui, self.prefs
        if channel(ui) != self.channel.currentData():
            ui.landing.show_update()
        world = ui.environment_panel
        reset_guides = self.context.isChecked() != prefs.value("contextGuides", True, type=bool)
        for key, value in (
            ("updates/channel", self.channel.currentData()), ("updates/startup", self.startup_updates.isChecked()),
            ("autosave", self.seconds.value()), ("contextGuides", self.context.isChecked()),
            ("reviewImport", self.manual.isChecked()), ("studioLanguage", self.language.currentData()),
            ("strongContrast", self.appearance.currentData()), ("displayUnits", self.units.currentData()),
            ("startupPage", self.startup.currentData()), ("cameraHome", self.camera.currentIndex()),
            ("viewportSamples", self.samples.currentData()), ("previewVolume", self.volume.value()),
            ("previewDevice", self.device.currentData() if self.devices_loaded else self.device_key),
            ("previewInterior", self.interior.isChecked()), ("previewResponse", self.response.value()),
            ("engineSampleRoot", self.fx_dir), ("engineDecoderPath", self.decoder_path),
            ("engineDecoderDigest", self.decoder_hash), ("pauseScroll", self.pause.isChecked()),
        ):
            prefs.setValue(key, value)
        if self.reset_layout.isChecked():
            ui.restore_layout()
        ui.backup.start(self.seconds.value()*1000)
        ui.selection_style.setCurrentIndex(self.selection.currentIndex())
        if world.level.currentIndex() != self.quality.currentIndex():
            world.level.setCurrentIndex(self.quality.currentIndex())
            world.change("quality", self.quality.currentIndex())
        for key, option in self.options.items():
            world.switches[key].setChecked(option.isChecked())
        if self.lift_cm != world.world.height:
            world.controls["height"][0].setValue(self.lift_cm)
        if world.save_timer.isActive():
            world.save_timer.stop()
            world.save()
        if ui.p and reset_guides:
            ui.overlay_preference = None
            ui.context_guides(ui.active_section)
        apply_application(ui)


def show_settings(ui, home, section="general"):
    import workspace_storage
    dialog = Settings(ui, home, section)
    try:
        while dialog.exec():
            try:
                if dialog.activate_workspace():
                    dialog.commit()
                return
            except (OSError, ValueError, KeyError, TypeError) as exc:
                QMessageBox.warning(ui, dialog._t("Storage settings", "Speichereinstellungen"),
                                    workspace_storage.message(exc))
                dialog.go("workspace")
                dialog._destination()
    finally:
        dialog.deleteLater()
