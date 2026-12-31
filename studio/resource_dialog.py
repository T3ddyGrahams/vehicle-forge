"""Manage local resource profiles without running game executables."""
from functools import partial
import os
import traceback
from pathlib import Path
from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QFormLayout, QLineEdit, QFileDialog, QPlainTextEdit,
    QWidget, QScrollArea, QMessageBox, QProgressBar, QInputDialog, QSizePolicy)
import design
import game_resources as resources
from reference_data import prepare


def provider_port():
    port = os.environ.get("VEHICLE_FORGE_STOCK_PORT", "")
    return port if port.isascii() and port.isdecimal() and len(port)<=5 and 1<=int(port)<=65535 else None


EXPORT_REQUIRED = ("The startup file in common.rpf is protected. Select your authorized "
                   "ccs_core_vehicle_nonrpf.meta, equivalent XML or provider ZIP once. "
                   "Studio saves the verified export in this workspace.")


def export_only():
    from tools.setup_sources import image_only
    return not provider_port() and image_only()


def authorization_control(parent, layout):
    from PySide6.QtWidgets import QCheckBox
    box = QCheckBox("Allow local processing of protected game files")
    layout.addWidget(box)
    note = QLabel("Confirm only if you have the necessary rights for the selected folder.\n"
                  "Leave unchecked to use clear files or an authorized export." +
                  (f" This includes the configured local provider on port {provider_port()}." if provider_port() else ""))
    if export_only():
        box.setEnabled(False)
        box.hide()
        note.setText("This version reads clear game files. Protected startup data requires a separate "
                     "authorized META/XML export.")
    note.setWordWrap(True)
    note.setObjectName("muted")
    layout.addWidget(note)
    parent.permission_scope = None
    def remember(checked):
        from PySide6.QtCore import QSettings
        if parent.permission_scope:
            QSettings("Vehicle Forge","Resource permissions").setValue(parent.permission_scope, checked)
    box.toggled.connect(remember)
    return box


def set_authorization_scope(parent, directory):
    import hashlib
    from PySide6.QtCore import QSettings, QSignalBlocker
    if not parent.authorization.isEnabled():
        return False
    key = hashlib.sha256((str(Path(directory).resolve()).casefold()+"|"+str(provider_port())).encode()).hexdigest()
    if parent.permission_scope != key:
        parent.permission_scope = key
        parent.approved_port = provider_port()
        with QSignalBlocker(parent.authorization):
            parent.authorization.setChecked(QSettings("Vehicle Forge","Resource permissions").value(key, False, type=bool))
    return parent.authorization.isChecked()


def authorize_scan(parent, *, require_helper=False):
    from PySide6.QtCore import QSettings
    approved = (parent.authorization.isChecked() and bool(parent.permission_scope)
                and provider_port() == parent.approved_port)
    if parent.permission_scope:
        QSettings("Vehicle Forge","Resource permissions").setValue(parent.permission_scope, approved)
    if approved or require_helper:
        from tools.setup_sources import encoder_ready
        if not encoder_ready():
            from runner_setup import check_build_tools
            if not check_build_tools(parent,encoder_only=True):
                return None
    return parent.approved_port if approved else None, approved, False


def scan_resources(directory,name,vise="",*,authorized_provider_port=None,
                   authorized_protected_read=False,manual_changeset=None,progress=lambda message:None,title_hint=None,layered=False):
    """One preparation path for the wizard and advanced resource editor."""
    manual=None
    if manual_changeset and layered:
        raise ValueError("Select the original VISE 0.9.7 profile to use a startup export.")
    if manual_changeset:
        from provider_inputs import remember_export, selected_export
        manual=str(remember_export(selected_export(manual_changeset)))
    if layered:
        title_hint = title_hint or resources.detect_title(directory, require_complete=True)
    previous=resources.read()
    prior=previous["profiles"].get(name,{})
    if manual and previous["active"]==name and prior.get("changeset")==manual and prior.get("directory") and Path(prior["directory"]).resolve()==Path(directory).resolve():
        from reference_data import environment
        try:
            environment(resources.home())
        except (OSError,ValueError,KeyError):
            pass
        else:
            return dict(prior),["Selected startup META/XML verified. Existing resources reused."]
    progress("Detecting game files…")
    if layered:
        row, notes = resources.layered_inputs(directory, title_hint, progress)
    else:
        row, notes = resources.discover(
            directory, authorized_provider_port=authorized_provider_port,
            authorized_protected_read=authorized_protected_read,progress=progress,title_hint=title_hint)
    if manual:
        row["changeset"]=manual
        notes.append("Selected startup META/XML verified and cached in the workspace.")
    # A previous complete profile for the same title can still serve 0.9.7.
    # No provider, export inbox or stock XML lookup is needed on first use.
    notes.extend(resources.reuse_selected_originals(row, prior))
    # A verified export can satisfy the scan even when the archive itself is protected.
    from local_game_resources import STARTUP_CONSENT_REQUIRED
    protected = f"Could not prepare the stock startup META/XML: {STARTUP_CONSENT_REQUIRED}"
    if protected in notes:
        if row.get("changeset") or layered:
            notes.remove(protected)
        elif export_only():
            notes[notes.index(protected)] = EXPORT_REQUIRED
    notes.extend(resources.diagnostics(row, layered=True) if layered else resources.diagnostics(row))
    if not row.get("title"):
        return row, notes + ["Profile unchanged. Offline editing remains available."]
    if not row.get("vise") and vise:
        row["vise"] = vise
    try:
        progress("Preparing vehicle data…")
        prepare(row["title"], row.get("catalog",""), row.get("changeset",""),
                profile=row, allow_partial=True,reuse=True,progress=progress)
        notes.append("Prepared three reference tiers and the stock identity index.")
        if not row.get("catalog") or (not layered and not row.get("changeset")):
            if (prior.get("catalog") and prior.get("changeset")) or (
                    not previous["active"] and resources.has_index(resources.home())):
                return row, notes + ["Existing profile preserved. Use New to save a partial profile."]
            notes.append("Catalog prepared. Compile packages locally. Installation and startup require the original changeset."
                         if row.get("catalog") else "Partial setup only. Native compilation requires the original component catalog.")
        resources.save(name, row)
    except (OSError, ValueError, KeyError) as exc:
        return row, notes + [str(exc), "Preparation failed. Profile unchanged."]
    return row, notes + ["Active profile: " + name]


class Work(QThread):
    def __init__(self, owner, task):
        super().__init__(owner)
        self.task = task
        self.error = None
        self.failure = None
        self.diagnostics = ""

    def run(self):
        try:
            self.result = self.task()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self.diagnostics = traceback.format_exc()
            self.failure = exc.with_traceback(None)


def fit_setup(dialog, scroll):
    """Fit the current page and keep navigation above the taskbar as details open."""
    dialog.layout().activate()
    body = scroll.widget()
    margins = dialog.layout().contentsMargins()
    width = max(300, dialog.width() - margins.left() - margins.right())
    height = body.layout().totalHeightForWidth(width)
    if height < 0:
        height = body.sizeHint().height()
    target = height + dialog.height() - scroll.height() + design.S
    area = dialog.screen().availableGeometry()
    dialog.resize(dialog.width(), min(max(192, target), int(area.height() * .88)))
    if dialog.isVisible():
        frame = dialog.frameGeometry()
        x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
        y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
        if (x, y) != (frame.left(), frame.top()):
            dialog.move(x, y)


class Resources(QDialog):
    def __init__(self, parent, *, close_when_ready=False):
        super().__init__(parent)
        self.close_when_ready=close_when_ready
        self.setWindowTitle("Original game files & resources")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(design.L, design.M, design.L, design.M)
        layout.setSpacing(design.S)
        title = QHBoxLayout()
        title.setSpacing(design.S)
        symbol = QLabel()
        symbol.setPixmap(design.icon("cube", design.COLORS["accent"]).pixmap(design.XL, design.XL))
        title.addWidget(symbol)
        heading = QLabel("Game resources")
        heading.setObjectName("hero")
        title.addWidget(heading, 1)
        layout.addLayout(title)
        self.instructions = QLabel("Browse to prepare your authorized game files, or paste the folder path "
                                   "and choose Scan and prepare.")
        self.instructions.setWordWrap(True)
        self.instructions.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        layout.addWidget(self.instructions)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.scroll.setMinimumHeight(96)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.controls = QWidget()
        self.scroll.setWidget(self.controls)
        layout.addWidget(self.scroll, 1)
        body = QVBoxLayout(self.controls)
        body.setContentsMargins(0, design.XS, design.S, 0)
        body.setSpacing(design.S)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setSpacing(design.S)
        body.addLayout(form)

        def button(row, text, callback, tip, symbol=""):
            b = QPushButton(text)
            b.setAutoDefault(False)
            if symbol:
                b.setIcon(design.icon(symbol))
            b.setToolTip(tip)
            b.clicked.connect(callback)
            row.addWidget(b)
            return b

        bar = QHBoxLayout()
        self.names = QComboBox()
        self.names.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.names.setMinimumContentsLength(12)
        self.names.setAccessibleName("Resource profile")
        self.names.setToolTip("A profile keeps the game paths for one installation together.")
        bar.addWidget(self.names, 1)
        button(bar, "New", self.new, "Create a separate set of paths.", "add")
        self.remove_profile = button(bar, "Remove", self.remove,
                                     "Remove the profile. Game files and cached data stay in place.")
        form.addRow("Resource profile", bar)
        self.fields = {}
        self.advanced = QWidget()
        advanced_form = QFormLayout(self.advanced)
        compact = self.screen().availableGeometry().height() < 520
        advanced_form.setContentsMargins(0, 0, 0, design.M if compact else 0)
        advanced_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        advanced_form.setHorizontalSpacing(design.S)
        advanced_form.setVerticalSpacing(design.XS)
        self.advanced.hide()
        for key, label in zip(resources.FIELDS, resources.LABELS):
            row = QHBoxLayout()
            row.setSpacing(design.S)
            field = self.fields[key] = QLineEdit()
            field.setAccessibleName(label)
            row.addWidget(field, 1)
            browse = button(row, "Browse…", partial(self.browse, key), "Select " + label.lower() + ".")
            browse.setAccessibleName("Browse for " + label.lower())
            if key == "directory":
                self.browse_directory = browse
                browse.setToolTip("Select the original game folder to detect the version and prepare its resources locally.")
                field.setPlaceholderText("Choose a folder or paste its path")
                form.addRow(label, row)
            else:
                advanced_form.addRow(label, row)
        self.authorization = authorization_control(self, body)
        self.toggle = QPushButton("Advanced · separate files and profiles")
        self.toggle.setCheckable(True)
        self.toggle.setAutoDefault(False)
        self.toggle.setToolTip("Choose individual resources when they are stored in separate locations.")
        self.toggle.setIcon(design.icon("chevron-right"))
        self.toggle.setStyleSheet("QPushButton {text-align:left; font-weight:600}")
        self.toggle.toggled.connect(self.show_advanced)
        body.addWidget(self.toggle)
        body.addWidget(self.advanced)
        manual = QPushButton("Prepare from selected files")
        manual.setAutoDefault(False)
        manual.setToolTip("Prepare resources from the paths above instead of scanning a folder.")
        manual.clicked.connect(partial(self.start, "prepare"))
        advanced_form.addRow(manual)
        body.addStretch()

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.output = QPlainTextEdit()
        self.output.setAccessibleName("Resource status")
        self.output.setReadOnly(True)
        self.output.setFixedHeight((2 if compact else 3) * self.output.fontMetrics().lineSpacing() + 20)
        layout.addWidget(self.output)
        footer = QHBoxLayout()
        footer.setSpacing(design.S)
        self.close_action = button(footer, "Close", self.reject, "Close this dialog without starting a new scan.")
        self.close_action.setObjectName("ghost")
        footer.addStretch()
        self.action_bar = QWidget()
        actions = QHBoxLayout(self.action_bar)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(design.S)
        button(actions, "Check files", partial(self.start, "check"), "Check the selected paths without saving.")
        button(actions, "Save and activate", partial(self.start, "save"),
               "Save these paths as the active profile. Prepare resources before compiling.")
        self.scan = button(actions, "Scan and prepare", partial(self.start, "discover"),
                           "Detect the game version and prepare verified resources locally.")
        footer.addWidget(self.action_bar)
        layout.addLayout(footer)
        self.fields["directory"].textChanged.connect(lambda value: set_authorization_scope(self, value))
        self.fields["directory"].textChanged.connect(self.update_primary)
        set_authorization_scope(self, self.fields["directory"].text())
        self.update_primary("")
        self.task = None
        self.names.currentTextChanged.connect(self.load)
        self.reload()
        self.resize(min(688, int(self.screen().availableGeometry().width() * .92)), 390)
        fit_setup(self, self.scroll)

    def update_primary(self, value):
        # Browsing starts discovery directly. A pasted path uses the footer action.
        selected = bool(value.strip())
        if self.scan.objectName() == "primary" and selected:
            return
        for button, primary in ((self.browse_directory, not selected), (self.scan, selected)):
            name = "primary" if primary else ""
            if button.objectName() != name:
                button.setObjectName(name)
                button.style().unpolish(button)
                button.style().polish(button)
        color = design.COLORS["ink" if selected else "dark"]
        self.browse_directory.setIcon(design.icon("folder", color))

    def show_advanced(self, visible):
        self.instructions.setVisible(not visible)
        self.advanced.setVisible(visible)
        self.toggle.setIcon(design.icon("chevron-down" if visible else "chevron-right"))
        fit_setup(self, self.scroll)
        if visible:
            QTimer.singleShot(0, self.align_advanced)
        else:
            self.scroll.verticalScrollBar().setValue(0)

    def align_advanced(self):
        if self.toggle.isChecked():
            self.scroll.verticalScrollBar().setValue(max(0, self.toggle.y() - design.XS))

    def set_controls_enabled(self, enabled):
        self.controls.setEnabled(enabled)
        self.action_bar.setEnabled(enabled)

    def reload(self):
        try:
            self.data = resources.read()
        except (ValueError, OSError) as exc:
            self.output.setPlainText(str(exc))
            self.set_controls_enabled(False)
            return
        self.names.blockSignals(True)
        self.names.clear()
        self.names.addItems(sorted(self.data["profiles"]) or ["Default"])
        self.names.setCurrentText(self.data["active"])
        self.names.blockSignals(False)
        self.load(self.names.currentText())

    def load(self, name):
        row = self.data["profiles"].get(name, {})
        self.remove_profile.setEnabled(name in self.data["profiles"])
        for key, field in self.fields.items():
            field.setText(row.get(key, ""))
        self.output.setPlainText("Active profile: " + (self.data["active"] or "none") +
            "\nYou can import and edit vehicles offline without game files.")

    def new(self):
        name, ok = QInputDialog.getText(self, "New profile", "Profile name")
        name = name.strip()
        if ok and name:
            if self.names.findText(name) < 0:
                self.names.addItem(name)
            self.names.setCurrentText(name)

    def remove(self):
        name = self.names.currentText()
        if name in self.data["profiles"] and QMessageBox.question(
                self, "Remove profile", "Remove this configuration? Source files and generated caches will remain.") == QMessageBox.Yes:
            try:
                resources.save(name, {}, remove=True)
            except (ValueError, KeyError, OSError) as exc:
                self.output.setPlainText(str(exc))
                return
            self.reload()

    def browse(self, key):
        directory = self.fields["directory"].text()
        if key in ("directory", "vise"):
            value = QFileDialog.getExistingDirectory(self, "Select folder", directory)
        else:
            value = QFileDialog.getOpenFileName(self, "Select original resource", directory)[0]
        if value:
            self.fields[key].setText(value)
            if key == "directory":
                self.start("discover")

    def start(self, op):
        fields = {k: v.text().strip() for k,v in self.fields.items()}
        name = self.names.currentText()
        authorized_provider_port=None
        authorized_protected_read=False
        if op=="discover" and fields["directory"]:
            set_authorization_scope(self,fields["directory"])
            authorization=authorize_scan(self)
            if authorization is None:
                self.output.setPlainText("Resource preparation cancelled. Install the listed tools or select an existing authorized META/XML file.")
                return
            authorized_provider_port,authorized_protected_read,_=authorization
        def run():
            if op == "discover":
                if not fields["directory"]:
                    raise ValueError("Select a game data directory first.")
                return scan_resources(fields["directory"],name,fields.get("vise",""),
                                      authorized_provider_port=authorized_provider_port,
                                      authorized_protected_read=authorized_protected_read)
            if op == "check":
                return None, resources.diagnostics(fields)
            if op == "prepare":
                if not Path(fields["title"]).is_absolute():
                    raise ValueError("Select the matching title executable first.")
                if any(fields[k] and not Path(fields[k]).is_absolute() for k in ("catalog", "changeset")):
                    raise ValueError("Select an absolute path for each original resource you provide.")
                prepare(fields["title"], fields["catalog"], fields["changeset"], profile=fields,
                        allow_partial=True)
                notes = ["Prepared three reference tiers and the stock identity index."]
                notes.extend(resources.diagnostics(fields))
            else:
                notes = ["Saved. Prepare before native compilation."]
            resources.save(name, fields)
            return None, ["Active profile: " + name, *notes]
        self.set_controls_enabled(False)
        self.close_action.setEnabled(False)
        self.progress.show()
        self.output.setPlainText("Checking local inputs and preparing references…"
                                 if op in ("discover","prepare") else "Working…")
        self.task = Work(self, run)
        self.task.finished.connect(self.finish_work)
        self.task.start()

    def finish_work(self):
        worker, self.task = self.task, None
        worker.deleteLater()
        self.progress.hide()
        self.close_action.setEnabled(True)
        self.set_controls_enabled(True)
        if worker.error:
            self.output.setPlainText("Resource preparation could not finish. Check the selected files and build requirements, then retry.")
            dialog=QMessageBox(self)
            dialog.setIcon(QMessageBox.Warning)
            dialog.setWindowTitle("Resource preparation failed")
            dialog.setText(self.output.toPlainText())
            dialog.setDetailedText(worker.diagnostics)
            dialog.exec()
            return
        row, notes = worker.result
        if row is not None:
            for k, field in self.fields.items():
                field.setText(row.get(k, ""))
        try:
            self.data = resources.read()
            self.remove_profile.setEnabled(self.names.currentText() in self.data["profiles"])
        except (OSError, ValueError) as exc:
            notes.append(str(exc))
        self.output.setPlainText("\n".join(notes))
        if self.close_when_ready:
            from runner_setup import resources as ready_resources
            if not ready_resources(resources.home())[1]:
                self.accept()

    def reject(self):
        if self.task is None:
            super().reject()

    def closeEvent(self, event):
        if self.task is not None:
            event.ignore()
        else:
            super().closeEvent(event)
