"""Motion inspector. Travel edits are temporary until a pivot is reviewed separately."""
from dataclasses import replace
import math

from PySide6.QtCore import QElapsedTimer, QObject, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget)

from design import S, XS, disclosure, icon
from editor_widgets import Caption, SectionTabs
from hinge_preview import frame_travel, guides
from property_controls import NumericField


def _note(text=""):
    note = QLabel(text)
    note.setWordWrap(True)
    note.setObjectName("muted")
    note.setTextFormat(Qt.PlainText)
    return note


def _bar(layout):
    bar = QHBoxLayout()
    bar.setSpacing(XS)
    layout.addLayout(bar)
    return bar


def _area(parent):
    widget = QWidget()
    parent.addWidget(widget)
    area = QVBoxLayout(widget)
    area.setContentsMargins(0, 0, 0, 0)
    area.setSpacing(S)
    return area


def _menu(title, hint):
    menu = QComboBox()
    menu.setAccessibleName(title)
    menu.setToolTip(hint)
    menu.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    menu.setMinimumContentsLength(1)
    menu.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return menu


def _number(title, units, low, high, step, default, tip, decimals=0):
    field = QDoubleSpinBox() if decimals else QSpinBox()
    if decimals:
        field.setDecimals(decimals)
    field.setKeyboardTracking(False)
    field.setRange(low, high)
    field.setSingleStep(step)
    field.setSuffix(units)
    return NumericField(field, title, reset=default, tip=tip)


class HingeControls(QObject):
    changed = Signal()

    def __init__(self, ui, layout, labels):
        super().__init__(layout.parentWidget())
        self.ui, self.labels = ui, labels
        self.pose = self._guide_lines = None
        self._frame = self._show_role = None
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._step)
        self._stamp = QElapsedTimer()
        self._phase = None
        self.check = QPushButton(icon("doors"), "Preview openings")
        self.check.setToolTip("Find the doors, glass and lids that can move with this donor.")
        header = _bar(layout)
        header.addWidget(self.check)
        self.check.clicked.connect(self.prepare)
        ui.nav.currentRowChanged.connect(lambda _: self.clear() if self.pose else None)
        self.summary = _note()
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.summary, 1)
        self.issue = _note()
        layout.addWidget(self.issue)
        self.content = QWidget()
        layout.addWidget(self.content)
        body = QVBoxLayout(self.content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(S)
        self.section = _menu("Opening tools", "Choose controls for movement, travel limits or pivot position.")
        for title, hint in (("Motion", "Open and close panels together or individually."),
                            ("Travel", "Adjust range, mechanism and direction for this preview."),
                            ("Pivot", "Inspect hinge coordinates and compare the donor with the import.")):
            self.section.addItem(title)
            self.section.setItemData(self.section.count()-1, hint, Qt.ToolTipRole)
        body.addWidget(SectionTabs(self.section))
        self.overview = _area(body)
        controls = _bar(self.overview)
        self.open, self.close, self.reset = [QPushButton(text) for text in ("Open all", "Close all", "Reset all")]
        for button, slot, hint in (
                (self.open, lambda: self.all(True), "Show all components at their upper preview limits."),
                (self.close, lambda: self.all(False), "Return every component to its fully closed position."),
                (self.reset, self.reset_all, "Restore the fitted pivots and all original preview settings.")):
            button.setToolTip(hint)
            button.clicked.connect(slot)
            controls.addWidget(button, 1)
        self.buttons, self.sliders, self.angles = {}, {}, {}
        grid = QGridLayout()
        grid.setSpacing(XS)
        grid.setColumnStretch(1, 1)
        self.overview.addLayout(grid)
        for i, (role, title) in enumerate(labels.items()):
            glyph = "left" if "left" in role else "right" if "right" in role else role
            self.buttons[role] = button = QPushButton(icon(glyph), title if role != "trunk" else "Rear lid")
            button.setCheckable(True)
            self.sliders[role] = slider = QSlider(Qt.Horizontal)
            slider.setObjectName("parameter")
            slider.setAccessibleName(title + " opening")
            slider.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            slider.setRange(0, 100)
            slider.setFocusPolicy(Qt.StrongFocus)
            self.angles[role] = label = QLabel("—")
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance("300 cm"))
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(button, i, 0)
            grid.addWidget(slider, i, 1)
            grid.addWidget(label, i, 2)
            button.clicked.connect(lambda _=False, key=role: self._toggle(key))
            slider.sliderPressed.connect(lambda key=role: self._select(key))
            slider.valueChanged.connect(lambda value, key=role: self.move(key, value))

        bar = _bar(body)
        self.play = QPushButton(icon("play"), "Cycle")
        self.play.setToolTip("Run a synchronized open and close cycle. Isolate a panel to cycle it alone.")
        self.play.clicked.connect(self.toggle_cycle)
        bar.addWidget(self.play)
        self.speed = _number("Cycle speed", "×", .25, 4., .25, 1., "One cycle takes four seconds at 1×.", 2)
        self.speed.set_value(1.)
        bar.addWidget(self.speed, 1)

        active = _bar(body)
        self.part = _menu("Active component", "Select the component to inspect, isolate or adjust.")
        self.part.currentIndexChanged.connect(self._activate)
        active.addWidget(self.part, 1)
        self.solo = QPushButton(icon("isolate"), "Isolate")
        self.solo.setAccessibleName("Isolate component")
        self.solo.setCheckable(True)
        self.solo.toggled.connect(self._isolate)
        self.solo.setToolTip("Show only this part. Select again to restore the vehicle.")
        active.addWidget(self.solo)
        flags = _bar(body)
        self.axis_guide = QCheckBox("Pivot")
        self.axis_guide.setToolTip("Teal marks the hinge. Amber shows the direction.")
        self.axis_guide.setChecked(True)
        self.contacts = QCheckBox("Collision guides")
        self.contacts.setToolTip("Show contact areas in blue.")
        for flag in (self.axis_guide, self.contacts):
            flag.toggled.connect(self._draw)
            flags.addWidget(flag)
        flags.addStretch()
        self.details = QCheckBox("Details")
        self.details.setToolTip("Show the selected joint, part count and contact areas.")
        flags.addWidget(self.details)
        self.status = _note()
        self.status.hide()
        self.details.toggled.connect(self.status.setVisible)
        body.addWidget(self.status)
        self._properties(body)
        self.section.currentIndexChanged.connect(self._section)
        self._section()
        self.clear()

    def _section(self):
        page = self.section.currentIndex()
        self.overview.parentWidget().setVisible(page == 0)
        self.adjust.parentWidget().setVisible(page != 0)
        self.travel.parentWidget().setVisible(page == 1)
        self.pivot_group.parentWidget().setVisible(page == 2)

    def _properties(self, body):
        self.adjust = _area(body)
        row = _bar(self.adjust)
        self.opening = _number("Current opening", "°", 0, 180, 1, 0, "Set the exact preview position.")
        label = QLabel("Opening")
        label.setBuddy(self.opening.field)
        row.addWidget(label)
        row.addWidget(self.opening, 1)
        self.travel = _area(self.adjust)
        settings = disclosure(self.travel, "Preview travel", True)
        self.mechanism = _menu("Preview mechanism", "Try a movement in Studio. The donor sets the motion in game.")
        settings.addWidget(self.mechanism)
        self.mechanism.currentIndexChanged.connect(self._example)
        row = _bar(settings)
        row.addWidget(QLabel("Axis"))
        self.axis = _menu("Movement axis", "X points right, Y forward, Z up.")
        self.axis.addItems(("X right", "Y forward", "Z up"))
        self.axis.currentIndexChanged.connect(lambda index: self._edit(axis=index))
        row.addWidget(self.axis, 1)
        self.reverse = QCheckBox("Reverse")
        self.reverse.setToolTip("Invert the direction relative to this preview mechanism.")
        self.reverse.toggled.connect(self._direction)
        row.addWidget(self.reverse)
        grid = QGridLayout()
        grid.setSpacing(XS)
        grid.setColumnStretch(1, 1)
        settings.addLayout(grid)
        self.minimum = _number("Minimum opening", "°", 0, 179, 1, 0, "Start of the preview cycle. Close still returns to zero.")
        self.maximum = _number("Maximum opening", "°", 1, 180, 1, 90, "End of the preview cycle. The game sets the physical stop.")
        for i, (title, control) in enumerate((("Min", self.minimum), ("Max", self.maximum))):
            label = QLabel(title)
            label.setBuddy(control.field)
            grid.addWidget(label, i, 0)
            grid.addWidget(control, i, 1)
        self.minimum.field.valueChanged.connect(lambda v: self._edit(minimum=v))
        self.maximum.field.valueChanged.connect(lambda v: self._edit(maximum=v))
        self.opening.field.valueChanged.connect(self._input)

        self.pivot_group = _area(self.adjust)
        pivot = disclosure(self.pivot_group, "Pivot position", True)
        self.xyz = []
        for i, title in enumerate(("X", "Y", "Z")):
            row = _bar(pivot)
            label = QLabel(title)
            control = _number("Pivot "+title, " m", -4., 4., .005, 0.,
                              "Pivot in fitted metres. X points right, Y forward, Z up.", 3)
            label.setBuddy(control.field)
            control.field.valueChanged.connect(lambda value, k=i: self._coordinate(k, value))
            self.xyz.append(control)
            row.addWidget(label)
            row.addWidget(control, 1)
        self.review = QPushButton("Review project pivot…")
        self.review.clicked.connect(self._review)
        pivot.addWidget(self.review)

        self.restore_title = Caption("Reset this part to", "muted")
        self.adjust.addWidget(self.restore_title)
        row = _bar(self.adjust)
        self.origins = {}
        for key, title in (("fitted", "Fitted"), ("imported", "Imported"), ("donor", "Donor")):
            button = self.origins[key] = QPushButton(title)
            button.setAccessibleName("Reset preview to "+title.lower()+" pivot")
            button.clicked.connect(lambda _=False, origin=key: self._reset(origin))
            row.addWidget(button, 1)

    def active_role(self):
        return self.part.currentData() or "door_left"

    def _ready(self):
        return self.pose is not None and self.pose.parts is self.ui.view.parts

    def _item(self):
        if self._ready():
            return self.pose.travel.get(self.active_role())

    def clear(self):
        self._stop()
        if self.pose is not None:
            current = self._ready()
            if current:
                self.ui.view.parts = self.pose.base
                self._remove_guides()
                if self._frame is not None and self.ui.view._frame_shape is self._frame:
                    self.ui.view.request_frame()
                self._frame = None
            for role in self.pose.groups:
                self.pose.set(role, 0)
            self.pose = None
            if current:
                self.changed.emit()
                self.ui.view.update()
        self._show_role = None
        self._guide_lines = None
        self.content.hide()
        self.check.setText("Preview openings")
        self.summary.setText("")
        self.summary.setToolTip("The donor controls opening angles and window travel in game.")
        self.issue.hide()
        self.section.setCurrentIndex(0)
        for button in (self.open, self.close, self.reset):
            button.setEnabled(False)
        for role in self.labels:
            self._row_state(role, None, "Prepare the preview first.")
        with QSignalBlocker(self.part), QSignalBlocker(self.solo):
            self.part.clear()
            self.solo.setChecked(False)

    def bind(self, pose, cfg):
        self.pose = pose
        self._manual = not cfg.get("retain_donor_windows") and cfg.get("articulation", {}).get("mode") != "legacy"
        self.check.setText("Refresh")
        ready = bool(pose.groups)
        for button in (self.open, self.close, self.reset):
            button.setEnabled(ready)
        with QSignalBlocker(self.part):
            self.part.clear()
            for role, title in self.labels.items():
                self._row_state(role, pose.travel.get(role), pose.messages[role])
                if role in pose.groups:
                    self.part.addItem(title, role)
        self.content.setVisible(ready)
        missing = [title for role, title in self.labels.items() if role not in pose.groups]
        self.summary.setText("Preview only" if ready else "No moving parts")
        self.summary.setToolTip("The donor sets the movement in game. Only a reviewed pivot can be saved.")
        self.issue.setVisible(bool(missing))
        if missing:
            self.issue.setText("Unavailable in this view\n" + ", ".join(missing) if ready else
                               "No separate panels with a matching hinge in this view.")
            self.issue.setToolTip("\n".join(f"{title}    {pose.messages[role]}"
                                           for role, title in self.labels.items() if role not in pose.groups))
        if ready:
            self._frame = frame_travel(self.ui.view, self.pose)
            self._activate()

    def _row_state(self, role, travel, reason):
        slider = self.sliders[role]
        for widget in (self.buttons[role], slider, self.angles[role]):
            widget.setEnabled(travel is not None)
            widget.setToolTip(reason)
        if travel:
            self._display(role, 0)
        else:
            self.angles[role].setText("—")
            self.buttons[role].setChecked(False)
            with QSignalBlocker(slider):
                slider.setValue(0)

    def _display(self, role, value):
        travel = self.pose.travel[role]
        slider = self.sliders[role]
        with QSignalBlocker(slider):
            slider.setMaximum(travel.maximum)
            slider.setValue(value)
        label = f"{value}{travel.units}"
        self.angles[role].setText(label)
        slider.setAccessibleDescription(label)
        action = ("Close " if value else "Open ") + self.labels[role]
        button = self.buttons[role]
        button.setAccessibleName(action)
        button.setToolTip(action)
        slider.setToolTip("Adjust "+self.labels[role].lower()+" in the preview.")
        if self.part.currentData() == role:
            self.opening.set_value(value)

    def _select(self, role):
        self._stop()
        index = self.part.findData(role)
        if index >= 0:
            self.part.setCurrentIndex(index)

    def _activate(self):
        if not self._item():
            return
        self._stop()
        role = self.active_role()
        for key, button in self.buttons.items():
            button.setChecked(role == key)
        if self.solo.isChecked():
            self._isolate(True)
        self._refresh_fields()
        self._draw()

    def _refresh_fields(self):
        role, path = self.active_role(), self._item()
        fit = self.pose.fitted[role]
        with QSignalBlocker(self.mechanism), QSignalBlocker(self.axis), QSignalBlocker(self.reverse):
            if self._show_role != role:
                self.mechanism.clear()
                self.mechanism.addItem("Hinge", "hinge")
                if role.startswith("door"):
                    self.mechanism.addItem("Scissor", "scissor")
                    self.mechanism.addItem("Gullwing (estimated)", "gull")
                else:
                    self.mechanism.addItem("Opposite edge (estimated)", "reverse")
                self.mechanism.addItem("Slide", "slide")
                self._show_role = role
            self.mechanism.setCurrentIndex(self.mechanism.findData(path.mechanism))
            self.axis.setCurrentIndex(path.axis)
            sample = fit.example(role, path.mechanism, self.pose.bounds[role])
            self.reverse.setChecked(path.direction != sample.direction)
        for field, a, b, value, default in (
                (self.minimum, 0, path.maximum - 1, path.minimum, 0),
                (self.maximum, path.minimum + 1, 300 if path.sliding else 180, path.maximum, sample.maximum),
                (self.opening, 0, path.maximum, self.pose.values[role], 0)):
            with QSignalBlocker(field.field):
                field.field.setRange(a, b)
                field.field.setSuffix(path.units)
                field.field.setValue(value)
            field.set_reset(default)
        for i, control in enumerate(self.xyz):
            with QSignalBlocker(control.field):
                control.field.setRange(min(-4., path.pivot[i]), max(4., path.pivot[i]))
                control.field.setValue(path.pivot[i])
            control.set_reset(fit.pivot[i])
        self.review.setEnabled(self._manual and not path.sliding and all(abs(x) <= 4 for x in path.pivot))
        if not self._manual:
            reason = "This setup keeps the donor's hinges."
        elif path.sliding:
            reason = "Sliding is a preview only. Select a hinge to save a pivot."
        elif not self.review.isEnabled():
            reason = "Each coordinate must be between −4 and 4 metres."
        else:
            reason = "Review the pivot before saving. Travel and direction stay in Studio."
        self.review.setToolTip(reason)
        for key, button in self.origins.items():
            present = role in getattr(self.pose, key)
            button.setEnabled(present)
            button.setToolTip("Restore the "+key+" pivot and reset preview travel."
                              if present else "No confirmed "+key+" pivot is available for this part.")
        count = len(self.pose.contacts.get(role, ()))
        self.contacts.setEnabled(count > 0)
        if count:
            self.contacts.setToolTip("Blue shows contact areas. Impacts are not simulated.")
        else:
            self.contacts.setToolTip("No fitted contact bounds are available for this part.")
        self.status.setText(f"Surfaces    {len(self.pose.groups[role])}\nContact areas    {count}\n"+
                            self.pose.messages[role])
        self.restore_title.setText("Reset preview to")

    def _example(self):
        role = self.active_role()
        if path := self._item():
            fit = self.pose.fitted[role]
            sample = fit.example(role, self.mechanism.currentData(), self.pose.bounds[role])
            if not sample.sliding and not path.sliding:
                sample = replace(sample, minimum=path.minimum, maximum=path.maximum)
            self._apply(role, sample, 0 if sample.sliding != path.sliding else self.pose.values[role])

    def _input(self, value):
        if self._item():
            self.sliders[self.active_role()].setValue(value)

    def _edit(self, **changes):
        if path := self._item():
            role = self.active_role()
            value = self.pose.values[role]
            profile = replace(path, **changes)
            if value or "minimum" in changes:
                value = max(profile.minimum, min(profile.maximum, value))
            self._apply(role, profile, value)

    def _coordinate(self, i, value):
        if path := self._item():
            pivot = list(path.pivot)
            pivot[i] = value
            self._edit(pivot=tuple(pivot))

    def _direction(self):
        if path := self._item():
            self._edit(direction=-path.direction)

    def _apply(self, role, profile, value):
        self._stop()
        self.pose.set(role, value, travel=profile)
        self._display(role, value)
        self._refresh_fields()
        self._frame = frame_travel(self.ui.view, self.pose)
        self._changed()

    def _review(self):
        from motion_panel import edit
        if self.review.isEnabled() and (path := self._item()):
            self._stop()
            edit(self.ui, role=self.active_role(), pivot=path.pivot)

    def _reset(self, origin):
        if self._item():
            role = self.active_role()
            self._apply(role, getattr(self.pose, origin)[role], 0)

    def _isolate(self, checked):
        if not self._ready():
            return
        self._stop()
        try:
            self.ui.view.parts = self.pose.isolate(self.active_role() if checked else None)
        except ValueError as exc:
            with QSignalBlocker(self.solo):
                self.solo.setChecked(False)
            self.ui.view.parts = self.pose.isolate()
            self.summary.setText(str(exc))
        self._frame = frame_travel(self.ui.view, self.pose)
        self._changed()

    def _remove_guides(self):
        view = self.ui.view
        if self._guide_lines is not None and getattr(view, "lines", None) is self._guide_lines:
            view.lines = self._before
        self._guide_lines = None

    def _draw(self):
        if not self._ready():
            return
        view = self.ui.view
        self._remove_guides()
        role = self.part.currentData()
        if role and (self.axis_guide.isChecked() or self.contacts.isChecked()):
            boxes = self.pose.contacts.get(role, ()) if self.contacts.isChecked() else ()
            extra = guides(self.pose.space, self.pose.travel[role], self.pose.values[role],
                           boxes, self.axis_guide.isChecked())
            self._before = getattr(view, "lines", [])
            self._guide_lines = view.lines = [*self._before, *extra]
        view.update()

    def _changed(self):
        self.changed.emit()
        self._draw()

    def move(self, role, value):
        if self._ready() and role in self.pose.groups:
            self._select(role)
            self.pose.set(role, value)
            self._display(role, value)
            self._changed()

    def _toggle(self, role):
        if self._ready():
            slider = self.sliders[role]
            self._select(role)
            self.buttons[role].setChecked(True)
            slider.setValue(0 if slider.value() else slider.maximum())

    def _all(self, opened, reset):
        if not self._ready():
            return
        self._stop()
        if self.solo.isChecked():
            self.solo.setChecked(False)
        for role in self.pose.groups:
            value = self.pose.travel[role].maximum if opened else 0
            self.pose.set(role, value, travel=self.pose.fitted[role] if reset else None)
            self._display(role, value)
        if reset:
            self.speed.set_value(1.)
            self._frame = frame_travel(self.ui.view, self.pose)
            self._refresh_fields()
        self._changed()

    def all(self, opened):
        self._all(opened, False)

    def reset_all(self):
        self._all(False, True)

    def _stop(self, *, pause=False):
        if not pause:
            self._phase = None
        if self._timer.isActive():
            self._timer.stop()
            self.play.setText("Cycle")
            self.play.setIcon(icon("play"))

    def toggle_cycle(self):
        if self._timer.isActive():
            self._stop(pause=True)
            return
        if path := self._item():
            if self._phase is None:
                value = self.pose.values[self.active_role()]
                u = max(0., (value - path.minimum) / (path.maximum - path.minimum))
                self._phase = math.acos(1. - 2.*u) / math.tau
            self._stamp.start()
            self.play.setText("Pause")
            self.play.setIcon(icon("pause"))
            self._timer.start()

    def _step(self):
        if self._phase is None or not self._ready() or not self.ui.view.isVisible():
            self._stop()
            return
        self._phase = (self._phase + self._stamp.restart() * self.speed.field.value() / 4000.) % 1.
        self._animate(self._phase)

    def _animate(self, phase):
        u = .5 * (1. - math.cos(math.tau * phase))
        changed = False
        for role, travel in self.pose.travel.items():
            if self.pose.isolated and role != self.pose.isolated:
                continue
            value = round(travel.minimum + (travel.maximum - travel.minimum) * u)
            if value != self.pose.values[role]:
                self.pose.set(role, value)
                self._display(role, value)
                changed = True
        if changed:
            self._changed()
