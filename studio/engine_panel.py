"""Per-vehicle engine sound, independent of drive profile and handling."""
from copy import deepcopy
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSlider, QVBoxLayout, QWidget)

from design import S, COLORS, icon
from engine_sound.settings import MODE, SYNTH, OPTIONS, automatic, source_values, gameplay_note
from engine_sound.design import LAYOUTS, NUMBERS, read_engine
from engine_sound.audition import Audition, Controls


def preview_issue():
    if sys.platform != "win32":
        return "Live preview requires Windows."
    from engine_sound.synth import library_path
    try:
        library_path()
    except OSError:
        return "This Studio installation lacks the optional preview module. You can still save engine settings."
    return ""


def note(text):
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def _source_facts(project, doc):
    """Explicit source facts only. Keep estimates in the synthesis editor."""
    from drive_selection import targets, number
    raw = source_values(project, doc)
    source = targets(project)
    if source["engine"]:
        yield "Sound", source["engine"]
    for key, title, unit in (("layout","Layout",""), ("cylinders","Engine"," cylinders"),
                             ("displacement_l","Displacement"," L"), ("aspiration","Aspiration",""),
                             ("redline_rpm","Redline"," RPM")):
        if key in raw:
            value = raw[key]
            yield title, (f"{value:g}" if isinstance(value,(int,float)) else
                          value.replace("_"," ").replace("-"," ").capitalize()) + unit
    if source["ratios"] and source["ratios"]>0:
        yield "Gears", f'{source["ratios"]:g}'
    inertia = number(project.get("gta5",{}).get("sourceHandling",{}).get("fDriveInertia"))
    if inertia and inertia>0:
        yield "Inertia", f"{inertia:g}"


def imported_sound_details(project, doc):
    return "\n".join(f"{key}    {value}" for key, value in _source_facts(project, doc)) or "No engine data"


class EnginePanel:
    def __init__(self, ui, body):
        from design import disclosure
        from editor_widgets import InfoRows, SectionTabs
        self.ui, self.dialog = ui, None
        self.mode = QComboBox()
        self.mode.setAccessibleName("Engine sound source")
        self.mode.addItem("In-game audio", "donor")
        self.mode.addItem("Qurt23 synth", SYNTH)
        self.mode.setItemData(0, "Use the default donor sound or a separate native vehicle voice.",Qt.ToolTipRole)
        self.mode.setItemData(1, "Edit a synthesized engine and preview its waveform. Experimental in game.",Qt.ToolTipRole)
        self.mode.activated.connect(self.select)
        self.tabs = SectionTabs(self.mode)
        self.tabs.setEnabled(False)
        body.addWidget(self.tabs)

        self.synth = QWidget()
        synth = QVBoxLayout(self.synth)
        synth.setContentsMargins(0,0,0,0)
        synth.setSpacing(S)
        group = disclosure(synth,"Engine preview",True)
        self.recipe = InfoRows()
        self.info = note("Experimental in game. Your selected sound stays available as a fallback.")
        self.info.setToolTip(gameplay_note())
        self.edit = QPushButton("Edit engine && preview…")
        self.edit.setObjectName("primary")
        self.edit.setIcon(icon("sound",COLORS["dark"],size=16))
        self.edit.setToolTip("Edit a draft or choose a preset and listen at idle, under load or while revving.")
        self.edit.clicked.connect(self.configure)
        for widget in (self.recipe,self.edit,self.info):
            group.addWidget(widget)
        self.synth.hide()
        body.addWidget(self.synth)

        native = disclosure(body,"Game sound", True)
        ui.audio_summary = QLabel()
        ui.audio_summary.setWordWrap(True)
        ui.audio_summary.setTextFormat(Qt.PlainText)
        native.addWidget(ui.audio_summary)
        self.library = QPushButton("Compare sounds…")
        self.library.setIcon(icon("search", COLORS["dark"], size=16))
        self.library.setObjectName("primary")
        self.library.clicked.connect(lambda:ui.choose_drive(sound=True))
        self.library.setToolTip("Search by class or sound, compare your local samples and choose a profile. "
                                "The donor vehicle and handling stay unchanged.")
        native.addWidget(self.library)
        self.reset = QPushButton("Restore donor sound")
        self.reset.setIcon(icon("reset",size=16))
        self.reset.setToolTip("Restore the default in-game voice. The synthesis settings stay in this project.")
        self.reset.clicked.connect(lambda:self.apply(self.snapshot()[0], None))
        native.addWidget(self.reset)
        source = disclosure(body,"Imported engine data")
        self.facts = InfoRows()
        source.addWidget(self.facts)
        self.no_facts = note("No engine data in this import.")
        source.addWidget(self.no_facts)
        self.audio_preferences = QPushButton("Audio settings…")
        self.audio_preferences.setIcon(icon("settings",size=16))
        self.audio_preferences.setToolTip("Choose the output, sample folder or FFmpeg for local previews.")
        self.audio_preferences.clicked.connect(lambda: self.ui.settings_dialog("audio"))
        body.addWidget(self.audio_preferences)

    def cancel(self):
        if self.dialog is not None:
            self.dialog.reject()

    def refresh(self):
        self.cancel()
        cfg = self.ui.p["config"]
        self.tabs.setEnabled(True)
        self.mode.setCurrentIndex(self.mode.findData(cfg.get(MODE, "donor")))
        selected = self.mode.currentData() == SYNTH
        self.synth.setVisible(selected)
        self.edit.setVisible(selected)
        if selected:
            try:
                engine, _ = read_engine(cfg.get("engine"))
                self.recipe.set_rows((
                    ("Layout", f"{engine['layout'].replace('-', ' ').title()} {engine['cylinders']}"),
                    ("Displacement", f"{engine['displacement_l']:g} L"),
                    ("Speed", f"{engine['idle_rpm']:,.0f}–{engine['redline_rpm']:,.0f} RPM"),
                    ("Aspiration", engine['aspiration'].replace('_',' ').capitalize())))
            except ValueError as exc:
                self.recipe.set_rows((("Review engine", str(exc)),))
        profile = self.ui.p["fit"].get("native_audio")
        self.reset.setEnabled(bool(profile))
        self.reset.setVisible(bool(profile))
        self.library.setObjectName("" if selected else "primary")
        self.library.setIcon(icon("search",COLORS["ink" if selected else "dark"],size=16))
        self.library.style().unpolish(self.library)
        self.library.style().polish(self.library)
        self.ui.audio_summary.setText(("In-game fallback    " if selected else "") +
                                      (profile or "Default donor sound"))
        facts = list(_source_facts(self.ui.p, getattr(self.ui, "doc", None)))
        self.facts.set_rows(facts)
        self.no_facts.setVisible(not facts)

    def snapshot(self):
        cfg = self.ui.p["config"]
        return {k: deepcopy(cfg[k]) for k in (MODE, "engine") if k in cfg}, self.ui.p["fit"].get("native_audio")

    def restore(self, state):
        settings, profile = state
        cfg, fit = self.ui.p["config"], self.ui.p["fit"]
        for key in (MODE, "engine"):
            cfg.pop(key, None)
        cfg.update(deepcopy(settings))
        if profile is None:
            fit.pop("native_audio", None)
        else:
            fit["native_audio"] = profile
        self.refresh()
        self.ui.update_status()

    def apply(self, settings, profile):
        if self.ui.proc:
            self.refresh()
            self.ui.say("Wait for the current build to finish.")
            return
        before, after = self.snapshot(), (settings, profile)
        if before != after:
            self.restore(after)
            self.ui.edits.append(("engine", before, after))
            self.ui.redos.clear()
            self.ui.say("Engine sound updated. Compile to apply it in game.")
        else:
            self.refresh()

    def select(self, index):
        self.cancel()
        if self.ui.proc:
            self.refresh()
            self.ui.say("Wait for the current build to finish.")
            return
        cfg, profile = self.snapshot()
        if self.mode.itemData(index) == SYNTH:
            cfg[MODE] = SYNTH
            if "engine" not in cfg:
                cfg["engine"] = automatic(source_values(self.ui.p, self.ui.doc))
        else:
            cfg.pop(MODE, None)
        self.apply(cfg, profile)

    def configure(self):
        if self.ui.proc:
            self.ui.say("Wait for the current build to finish.")
            return
        self.ui.sync()
        cfg, voice = self.snapshot()
        model = self.ui.p["model"]
        self.dialog = dlg = EngineDialog(self.ui, model, cfg["engine"], source_values(self.ui.p, self.ui.doc))
        try:
            if dlg.exec() == QDialog.Accepted:
                self.dialog = None
                cfg["engine"] = dlg.raw
                self.apply(cfg, voice)
        finally:
            dlg.stop()
            self.dialog = None
            dlg.deleteLater()


class EngineDialog(QDialog):
    """Edit a private engine draft. Only the owning panel applies the result."""
    from PySide6.QtGui import QUndoCommand

    class _Edit(QUndoCommand):
        def __init__(self, dialog, before, after):
            super().__init__()
            self.dialog, self.before, self.after = dialog, before, after

        def undo(self):
            self.dialog._load(self.before)

        def redo(self):
            self.dialog._load(self.after)

    def __init__(self, parent, model, data, measured):
        from PySide6.QtGui import QKeySequence, QShortcut, QUndoStack
        from PySide6.QtWidgets import QBoxLayout, QFrame, QSizePolicy
        from design import M, L, XS, icon
        from studio_settings import audio_preferences

        super().__init__(parent)
        self.model, self.measured, self.raw = model, dict(measured), deepcopy(data)
        self.worker = None
        self.unavailable = preview_issue()
        self.preferences = audio_preferences(parent.prefs)
        self.setWindowTitle("Qurt23 engine synthesizer")
        self.setWindowIcon(icon("sound"))
        self.history = QUndoStack(self)
        self.history.setUndoLimit(64)
        for key, action in ((QKeySequence.Undo, self.history.undo), (QKeySequence.Redo, self.history.redo)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(L, M, L, M)
        outer.setSpacing(M)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll, 1)
        panel = QWidget()
        self.columns = QBoxLayout(QBoxLayout.LeftToRight, panel)
        self.columns.setContentsMargins(0, 0, XS, 0)
        self.columns.setSpacing(L)
        self.left, self.right = QWidget(), QWidget()
        self.line = QFrame()
        self.line.setObjectName("rule")
        self.line.setFixedWidth(1)
        self.line.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.columns.addWidget(self.left, 10)
        self.columns.addWidget(self.line)
        self.columns.addWidget(self.right, 9)
        self._settings()
        self._playback()
        self.scroll.setWidget(panel)
        self.setMinimumSize(max(408, self.left.minimumWidth() + 4*L), 300)

        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.poll)
        QApplication.instance().aboutToQuit.connect(self.stop)
        footer = QHBoxLayout()
        notice = note("Studio preview. In-game synthesis is experimental.")
        notice.setToolTip(gameplay_note())
        footer.addWidget(notice, 1)
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        self.confirm = actions.button(QDialogButtonBox.Ok)
        self.confirm.setText("Apply settings")
        self.confirm.setToolTip("Apply the draft to the project. Save and compile to update the vehicle.")
        self.confirm.setObjectName("primary")
        footer.addWidget(actions)
        outer.addLayout(footer)
        self.refresh()
        space = self.screen().availableGeometry()
        self.resize(min(910, int(space.width()*.96)), min(524, int(space.height()*.93)))

    def resizeEvent(self, event):
        from PySide6.QtWidgets import QBoxLayout

        super().resizeEvent(event)
        # Stack only when the two inspectors no longer fit, reserving room for a scroll bar.
        available = self.width() - self.layout().contentsMargins().left() * 2
        needed = (max(self.left.minimumWidth(), self.left.minimumSizeHint().width()) +
                  max(self.right.minimumWidth(), self.right.minimumSizeHint().width()) +
                  self.columns.spacing()*2 + self.scroll.verticalScrollBar().sizeHint().width() + S)
        narrow = available < needed
        self.columns.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self.line.setVisible(not narrow)
        self.columns.setStretch(0, 0 if narrow else 10)
        self.columns.setStretch(2, 0 if narrow else 9)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent

        # Scrolling to the preview must not switch the entire recipe.
        if event.type() == QEvent.Wheel and isinstance(obj, QComboBox) and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def _settings(self):
        from design import XL, XS
        from editor_widgets import Caption, tool
        from property_controls import NumericField
        from synth_presets import engine_presets

        body = QVBoxLayout(self.left)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(S)
        heading = QHBoxLayout()
        heading.addWidget(Caption("Engine settings", "panelTitle"), 1)
        self.basis = note("")
        heading.addWidget(self.basis)
        self.undo = tool("Undo engine edit", "undo", self.history.undo)
        self.redo = tool("Redo engine edit", "redo", self.history.redo)
        self.undo.setEnabled(False)
        self.redo.setEnabled(False)
        self.history.canUndoChanged.connect(self.undo.setEnabled)
        self.history.canRedoChanged.connect(self.redo.setEnabled)
        heading.addWidget(self.undo)
        heading.addWidget(self.redo)
        body.addLayout(heading)

        baseline = automatic(self.measured)
        self.origins = {}
        if isinstance(self.raw, dict):
            for key, value in self.raw.items():
                if value is not None:
                    self.origins[key] = ("Source" if self.measured.get(key) == value else
                                         "Estimate" if baseline.get(key) == value else "Project")
        self.selected = "current"
        self._presets = {"current": (deepcopy(self.raw), self.origins.copy()),
                         "auto": (baseline, self._source_origins(baseline))}
        self.presets = QComboBox()
        self.presets.setAccessibleName("Starting values")
        self.presets.addItem("Current project", "current")
        self.presets.addItem("Source and estimates", "auto")
        for key, name, values in engine_presets():
            self.presets.addItem(name, key)
            self._presets[key] = values, dict.fromkeys(values, "Preset")
        self.presets.addItem("Custom settings", None)
        self.presets.model().item(self.presets.count()-1).setEnabled(False)
        self.presets.setToolTip("Use the engine values of a Qurt23 template as a starting point. "
                                "Missing values are estimated. Only Apply changes the project.")
        self.presets.activated.connect(self._use_preset)
        self.presets.installEventFilter(self)
        self.presets.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.presets.setMinimumContentsLength(12)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.setVerticalSpacing(XS)
        self.form.setHorizontalSpacing(S)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        body.addLayout(self.form)
        self.form.addRow("Preset", self.presets)
        self.fields, self.evidence, self.editors, self.restore_buttons = {}, {}, {}, {}
        widest = 0
        hints = {
            "layout": "Cylinder count and arrangement determine the firing order.",
            "displacement_l": "Total displacement in litres. Also influences estimated torque.",
            "idle_rpm": "Engine speed at idle. Sets the lowest preview target.",
            "redline_rpm": "Engine speed at the redline. Sets the highest preview target.",
            "torque_nm": "Peak torque in newton metres. Also influences estimated turbo boost.",
            "aspiration": "Choose a turbocharged engine to adjust boost pressure.",
            "boost_bar": "Turbo boost pressure in bar.",
            "engine_position": "Placement of the simulated engine and intake sound.",
            "exhaust": "Exhaust character, including muffling and afterfire.",
        }
        for key, title in (("layout", "Layout"), ("displacement_l", "Engine size (L)"),
                           ("idle_rpm", "Idle RPM"), ("redline_rpm", "Redline RPM"),
                           ("torque_nm", "Torque (Nm)"), ("aspiration", "Aspiration"),
                           ("boost_bar", "Boost (bar)"), ("engine_position", "Placement"),
                           ("exhaust", "Exhaust")):
            pair = QHBoxLayout()
            pair.setSpacing(XS)
            if key in NUMBERS:
                widget = QDoubleSpinBox()
                widget.setDecimals(0 if key.endswith("rpm") else 1 if key == "torque_nm" else 3)
                widget.setRange(*NUMBERS[key])
                widget.setSingleStep(50 if key.endswith("rpm") else 1 if key == "torque_nm" else .1)
                widget.setKeyboardTracking(False)
                control = NumericField(widget, title, live=False, reset=None, tip=hints[key])
                control.reset.setToolTip("Restore " + title + " from the source or its estimate")
                self.editors[key] = control
                widget.valueChanged.connect(lambda value, k=key: self.change(k, value))
                pair.addWidget(control, 1)
            else:
                widget = QComboBox()
                if key == "layout":
                    for count, layout in LAYOUTS:
                        widget.addItem(f"{layout.replace('-', ' ').title()} {count}", (count, layout))
                else:
                    for option in OPTIONS[key]:
                        widget.addItem(option.replace("_", " ").capitalize(), option)
                widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                widget.setMinimumContentsLength(11)
                widget.installEventFilter(self)
                widget.setToolTip(hints[key])
                widget.activated.connect(lambda _, k=key, w=widget: self.change(k, w.currentData()))
                pair.addWidget(widget, 1)
                reset = tool("Restore " + title, "reset", lambda k=key: self._restore(k), name="resetField")
                reset.setFixedSize(XL, XL)
                self.restore_buttons[key] = reset
                pair.addWidget(reset)
            widget.setAccessibleName(title)
            self.fields[key] = widget
            origin = QLabel()
            origin.setObjectName("muted")
            origin.setMinimumWidth(origin.fontMetrics().horizontalAdvance("Estimate") + XS)
            self.evidence[key] = origin
            pair.addWidget(origin)
            caption = QLabel(title)
            widest = max(widest, caption.sizeHint().width())
            caption.setBuddy(widget)
            self.form.addRow(caption, pair)
        # Leave room for the slider and its direct entry when side by side.
        self.left.setMinimumWidth(widest + S + 185 + XS + origin.minimumWidth())
        self.reset_all = QPushButton("Reset to import")
        self.reset_all.setToolTip("Use the imported values and estimate only the missing ones.")
        self.reset_all.setAutoDefault(False)
        self.reset_all.clicked.connect(self.reset)
        body.addWidget(self.reset_all)
        body.addStretch()

    def _source_origins(self, data):
        return {key: "Source" if key in self.measured else "Estimate" for key in data}

    def _playback(self):
        from audio_scope import AudioScope
        from design import COLORS, XS, icon
        from editor_widgets import Caption

        body = QVBoxLayout(self.right)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(S)
        body.addWidget(Caption("Studio preview", "panelTitle"))
        self.status = note("")
        self.status.setTextFormat(Qt.PlainText)
        body.addWidget(self.status)
        self.audition = QWidget()
        body.addWidget(self.audition, 1)
        playback = QVBoxLayout(self.audition)
        playback.setSpacing(S)
        playback.setContentsMargins(0, 0, 0, 0)
        self.scope = AudioScope(self, source="Qurt23")
        self.scope.setMinimumHeight(126)
        self.scope.setVisible(not self.unavailable)
        self.right.setMinimumWidth(296)
        playback.addWidget(self.scope, 1)

        def buttons(items):
            row = QHBoxLayout()
            playback.addLayout(row)
            result = []
            for title, action in items:
                button = QPushButton(title)
                button.setAutoDefault(False)
                button.clicked.connect(action)
                row.addWidget(button, 1)
                result.append(button)
            return result

        self.play, self.halt = buttons((("Play preview", self.start), ("Stop", self.stop)))
        self.play.setObjectName("primary")
        self.play.setIcon(icon("play", COLORS["dark"]))
        self.halt.setIcon(icon("stop"))
        self.play.setToolTip("Play the current draft. Changing engine settings stops playback.")
        self.halt.setToolTip("Stop the Studio preview and release the audio device.")
        live = QFormLayout()
        live.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        live.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        live.setVerticalSpacing(XS)
        live.setHorizontalSpacing(S)
        playback.addLayout(live)
        self.live = {}
        self.rpm = self.slider(live, "RPM target", 0)
        self.load = self.slider(live, "Throttle %", 0)
        self.volume = self.slider(live, "Volume %", self.preferences.volume)
        self.interior = QCheckBox("Listen from the cabin")
        self.interior.setChecked(self.preferences.interior)
        self.interior.toggled.connect(self.update_controls)
        playback.addWidget(self.interior)
        buttons((("Idle", self.idle), ("Rev up", lambda: self.rev(True)),
                 ("Release", lambda: self.rev(False))))
        if self.unavailable:
            playback.addStretch()

    def slider(self, layout, title, initial):
        from PySide6.QtWidgets import QSpinBox
        from property_controls import NumericField

        widget = QSpinBox()
        widget.setRange(0, 100)
        widget.setValue(initial)
        widget.setKeyboardTracking(False)
        editor = NumericField(widget, title, tip=title + "\nStudio preview only")
        self.live[widget] = editor
        widget.valueChanged.connect(self.update_controls)
        layout.addRow(title, editor)
        return widget

    def _store(self, data, origins, selected=None):
        before = self.raw, self.origins, self.selected
        after = data, origins, selected
        if before != after:
            self.history.push(self._Edit(self, before, after))

    def _load(self, state):
        self.raw, self.origins, self.selected = state
        self.refresh()

    def _use_preset(self, index):
        key = self.presets.itemData(index)
        if key in self._presets:
            data, origins = self._presets[key]
            self._store(deepcopy(data), origins.copy(), key)

    def reset(self):
        self._use_preset(self.presets.findData("auto"))

    def _restored(self, key):
        data, origins = self.raw.copy(), self.origins.copy()
        defaults, labels = self._presets["auto"]
        related = (key, "cylinders") if key == "layout" else (key,)
        if key == "aspiration":
            related = key, "boost_bar"
        for field in related:
            data.pop(field, None)
            origins.pop(field, None)
            if field in defaults:
                data[field], origins[field] = defaults[field], labels[field]
        return data, origins

    def _restore(self, key):
        self._store(*self._restored(key))

    def change(self, key, value):
        data, origins = self.raw.copy(), self.origins.copy()
        if key == "layout":
            data.update(cylinders=value[0], layout=value[1])
            origins["cylinders"] = "Edit"
        else:
            data[key] = value
        origins[key] = "Edit"
        if key == "aspiration" and value != "turbocharged":
            data.pop("boost_bar", None)
            origins.pop("boost_bar", None)
        self._store(data, origins)

    def refresh(self):
        from PySide6.QtCore import QSignalBlocker

        self.stop()
        self.scope.clear()
        custom = self.presets.count()-1
        self.presets.setCurrentIndex(custom if self.selected is None else self.presets.findData(self.selected))
        try:
            resolved, _ = read_engine(self.raw)
        except ValueError as exc:
            self.basis.hide()
            self.audition.setEnabled(False)
            self.audition.hide()
            self.reset_all.setEnabled(True)
            self.scope.hide()
            for i in range(len(self.fields)):
                self.form.setRowVisible(i+1, False)
            self.confirm.setEnabled(False)
            self.play.setEnabled(False)
            self.status.setText(f"{exc}. Choose another preset or cancel to keep your data.")
            self.status.show()
            return
        self.confirm.setEnabled(True)
        self.audition.show()
        self.audition.setEnabled(not self.unavailable)
        self.scope.setVisible(not self.unavailable)
        self.reset_all.setEnabled((self.raw, self.origins) != self._presets["auto"])
        self.play.setEnabled(not self.unavailable)
        for i, (key, widget) in enumerate(self.fields.items(), 1):
            value = resolved.get(key)
            self.form.setRowVisible(i, value is not None)
            if value is None:
                continue
            origin = self.origins.get(key, "Estimate")
            info = f"{widget.accessibleName()}\n{origin}"
            can_reset = self._restored(key) != (self.raw, self.origins)
            if key in NUMBERS:
                self.editors[key].set_value(value)
                callback = (lambda k=key: self._restore(k)) if can_reset else None
                self.editors[key].set_reset_action(callback)
            elif key == "layout":
                with QSignalBlocker(widget):
                    widget.setCurrentIndex(list(LAYOUTS).index((resolved["cylinders"], value)))
                count_origin = self.origins.get("cylinders", "Estimate")
                info = f"Cylinders  {count_origin}\nLayout  {origin}"
                if origin != count_origin:
                    origin = "Mixed"
            else:
                with QSignalBlocker(widget):
                    widget.setCurrentIndex(widget.findData(value))
            if key in self.restore_buttons:
                self.restore_buttons[key].setEnabled(can_reset)
            self.evidence[key].setText(origin)
            self.evidence[key].setToolTip(info)
            self.evidence[key].setAccessibleName(info)
        origins = {self.evidence[key].text() for key in self.fields if resolved.get(key) is not None}
        uniform = len(origins)==1 and "Mixed" not in origins
        self.basis.setText(next(iter(origins)) if uniform else "")
        self.basis.setToolTip("Source of all visible engine values")
        self.basis.setVisible(uniform)
        for key, label in self.evidence.items():
            label.setVisible(not uniform and resolved.get(key) is not None)
        self.scope.source.setText(self.fields["layout"].currentText())
        self.rpm.setRange(round(resolved["idle_rpm"]), round(resolved["redline_rpm"]))
        self.live[self.rpm].set_reset(self.rpm.minimum())
        self.idle()

    def idle(self):
        self.rpm.setValue(self.rpm.minimum())
        self.load.setValue(0)

    def rev(self, accelerate):
        self.rpm.setValue(self.rpm.maximum() if accelerate else self.rpm.minimum())
        self.load.setValue(100 if accelerate else 0)

    def controls(self):
        return Controls(self.rpm.value(), self.load.value()/100., self.volume.value()/100.,
                        self.interior.isChecked(), self.preferences.device, self.preferences.response)

    def update_controls(self):
        if self.worker:
            self.worker.controls = self.controls()

    def start(self):
        if self.worker or not self.confirm.isEnabled():
            return
        try:
            self.worker = Audition(self.model, self.raw, self.controls())
            self.scope.attach(getattr(self.worker, "levels", None))
            self.worker.start()
        except (OSError, ValueError, RuntimeError) as exc:
            self.stop()
            self.status.setText(f"Preview unavailable. {exc}")
            self.status.show()
            return
        self.status.hide()
        self.play.setEnabled(False)
        self.halt.setEnabled(True)
        self.timer.start()

    def poll(self):
        if self.worker and not self.worker.thread.is_alive():
            error = self.worker.error
            self.stop()
            if error:
                self.status.setText(error)
                self.status.show()

    def stop(self):
        self.timer.stop()
        if self.worker:
            self.worker.close()
            self.worker = None
            self.scope.stop()
        self.halt.setEnabled(False)
        self.play.setEnabled(not self.unavailable and self.confirm.isEnabled())
        self.status.setText(self.unavailable or "Preview stopped")
        self.status.setVisible(bool(self.unavailable))

    def done(self, result):
        self.stop()
        super().done(result)

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)
