"""Manual overrides for the same native articulation plan used by all LODs."""
from collections import Counter
from copy import deepcopy

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

import articulation as motion
import occupant_rig as cabin
from design import COLORS, M, S, disclosure, icon

BODY = {"door_left": "Left front door", "door_right": "Right front door",
        "door_left_rear": "Left rear door", "door_right_rear": "Right rear door",
        "hood": "Hood", "trunk": "Trunk or tailgate", "front_bumper": "Front bumper",
        "rear_bumper": "Rear bumper", "chassis": "Chassis"}
GLASS = {"windscreen": "Windscreen", "windscreen_r": "Rear windscreen",
         "window_lf": "Left front glass", "window_rf": "Right front glass",
         "window_lr": "Left rear glass", "window_rr": "Right rear glass",
         "window_quarter_lr": "Left quarter glass", "window_quarter_rr": "Right quarter glass",
         "windscreen_rm": "Rear centre glass"}
CABIN = {"rear_left": "Rear left seat", "rear_right": "Rear right seat",
         "accelerator": "Accelerator", "brake": "Brake pedal"}
TITLES = {**BODY, **GLASS, **CABIN}


def source_nodes(doc):
    """Only uniquely named roots in the active scene can be addressed by name."""
    pending = list(doc["scenes"][doc.get("scene", 0)]["nodes"])
    nodes, seen, names = doc["nodes"], set(), Counter()
    while pending:
        index = pending.pop()
        if index in seen:
            raise ValueError("A part appears more than once. Give each copy its own node.")
        seen.add(index)
        node = nodes[index]
        if node.get("name"):
            names[node["name"]] += 1
        pending.extend(node.get("children", ()))
    return sorted((name for name, count in names.items() if count == 1), key=str.casefold)


def point(text, key):
    if not text.strip():
        return None
    try:
        p = [float(s.strip()) for s in text.split(",")]
    except ValueError:
        p = []
    if len(p) != 3 or not all(-4 <= n <= 4 for n in p):
        raise ValueError(TITLES[key] + " needs X, Y, Z in metres, each between -4 and 4.")
    return p


def check(config, names):
    settings = motion.options(config)
    cabin.options(config)
    roles = {}
    if settings.get("mode") == "legacy" or config.get("retain_donor_windows"):
        if any(settings.get(k) for k in ("parts", "pivots", "colliders")):
            raise ValueError("Reset custom part settings before selecting legacy bindings.")
        return
    for field in ("parts", "colliders"):
        for role, name in settings.get(field, {}).items():
            if not name:
                continue
            if name not in names:
                raise ValueError(TITLES[role] + " requires a unique source node.")
            if name in roles:
                raise ValueError(f"{name} already serves as {TITLES[roles[name]]}. Choose another node.")
            roles[name] = role
            if field == "parts" and role in config.get("panels", {}):
                raise ValueError("Review the existing " + TITLES[role] + " assignment under Donor Vehicle.")
    for role, name in settings.get("parts", {}).items():
        if name == "" and any(role in settings.get(f, {}) for f in ("pivots", "colliders")):
            raise ValueError("Reset the pivot and collision guide before excluding " + TITLES[role] + ".")
    if settings.get("collision") == "original" and settings.get("colliders"):
        raise ValueError("Clear custom collision guides or choose Fit collision.")


def label(message):
    result = QLabel(message)
    result.setWordWrap(True)
    result.setTextFormat(Qt.PlainText)
    return result


def chooser(title, entries, hint):
    box = QComboBox()
    box.setAccessibleName(title)
    box.setToolTip(hint)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(12)
    for name, key in entries:
        box.addItem(name, key)
    return box


def node_picker(title, names, visual):
    entries = [("Automatic", None)]
    if visual:
        entries.append(("Exclude from automatic matching", ""))
    box = chooser(title, entries, "Type to find a part. Its attached parts are included.")
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.NoInsert)
    for name in names:
        box.addItem(name, name)
    box.completer().setFilterMode(Qt.MatchContains)
    box.completer().setCaseSensitivity(Qt.CaseInsensitive)
    return box


def node_value(box):
    index = box.currentIndex()
    if index < 0 or box.currentText() != box.itemText(index):
        if not box.currentText().strip():
            return None
        return box.currentText()
    return box.itemData(index)


def set_node(box, name):
    index = next((i for i in range(box.count()) if box.itemData(i) == name), -1)
    box.setCurrentIndex(index)
    if index < 0:
        box.setEditText(name)


class MotionDialog(QDialog):
    def __init__(self, owner, config, doc):
        super().__init__(owner)
        self.setWindowTitle("Moving parts, windows and collision")
        self.setMinimumWidth(340)
        screen = self.screen().availableGeometry()
        self.resize(min(548, screen.width()-48), min(438, screen.height()-80))
        self.original = config
        self.names = source_nodes(doc)
        self.saved = {}
        self.role = None
        self.settings = motion.options(config)
        self.seats = cabin.options(config)
        self.retained = bool(config.get("retain_donor_windows"))
        root = QVBoxLayout(self)
        root.setContentsMargins(M, M, M, M)
        root.setSpacing(S)
        heading = label("Part assignments")
        heading.setObjectName("head")
        root.addWidget(heading)
        self.description = label("Changes apply to all detail levels.")
        self.description.setObjectName("muted")
        root.addWidget(self.description)
        scroll = QScrollArea()
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidgetResizable(True)
        root.addWidget(scroll)
        panel = QWidget()
        scroll.setWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S)
        form = self.form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(S)
        panel_settings = disclosure(layout, "Component", True)
        panel_settings.addLayout(form)
        policies = QFormLayout()
        policies.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        policies.setRowWrapPolicy(QFormLayout.WrapLongRows)
        policies.setVerticalSpacing(S)
        self.mode = chooser("Part mapping", [("Automatic with overrides", "auto"),
            ("Manual assignments only", "manual"), ("Legacy assignments", "legacy")],
            "Automatic includes attached parts. Manual uses only your assignments.")
        self.collision = chooser("Collision", [("Fit collision", "fit"), ("Use original bounds", "original")],
            "Fit the collision shape to the model or a guide. The donor keeps its original structure.")
        self.cabin = chooser("Cabin", [("Fit supported mounts", "auto"), ("Original seat mounts", "original"),
            ("Legacy positioning", "legacy")], "Change the front seats in Interior & Seats. Entry paths and steering stay in place.")
        for box, title, source, field in [(self.mode, "Moving parts", self.settings, "mode"),
                                         (self.collision, "Collision", self.settings, "collision"),
                                         (self.cabin, "Cabin", self.seats, "mode")]:
            policies.addRow(title, box)
            box.setCurrentIndex(box.findData(source.get(field, box.itemData(0))))
        if self.retained:
            self.mode.setEnabled(False)
            self.collision.setEnabled(False)
            panel_settings.addWidget(label("This setup keeps donor glass. Change moving parts in Donor Vehicle."))
        self.part = chooser("Part", [(title, key) for key, title in TITLES.items()
            if key in CABIN or not self.retained], "Choose a part. Edits are kept when switching parts.")
        form.addRow("Part", self.part)
        self.source = node_picker("Model part", self.names, True)
        form.addRow("Model part", self.source)
        self.pivot = QLineEdit()
        self.pivot.setAccessibleName("Position in metres")
        self.pivot.setPlaceholderText("Automatic")
        self.pivot.setToolTip("Enter X, Y, Z in metres from the model origin. X points right, Y forward and Z up.")
        form.addRow("Pivot or centre", self.pivot)
        self.guide = node_picker("Collision guide", self.names, False)
        self.guide.setToolTip("Select a separate shape. This part and its children will be hidden in game.")
        form.addRow("Collision guide", self.guide)
        self.hint = label("")
        self.hint.setObjectName("muted")
        panel_settings.addWidget(self.hint)
        self.reset = QPushButton(icon("reset"), "Reset this part")
        self.reset.setToolTip("Restore the automatic assignment, pivot and collision guide.")
        self.reset.setAutoDefault(False)
        panel_settings.addWidget(self.reset)
        defaults = disclosure(layout, "Vehicle defaults", any(
            box.currentIndex()>0 for box in (self.mode,self.collision,self.cabin)))
        defaults.addLayout(policies)
        layout.addStretch()
        self.summary = label("")
        root.addWidget(self.summary)
        self.error = label("")
        self.error.setStyleSheet("color:" + COLORS["warning"])
        self.error.hide()
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        root.addWidget(buttons)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.submit)
        self.reset.clicked.connect(self.reset_part)
        self.part.currentIndexChanged.connect(self.change)
        for box in (self.mode, self.collision, self.cabin):
            box.currentIndexChanged.connect(self.enable_fields)
        for box in (self.source, self.guide):
            box.currentTextChanged.connect(self.count)
        self.pivot.textEdited.connect(self.count)
        self.change()

    def initial(self, key):
        p = self.seats.get(key) if key in CABIN else self.settings.get("pivots", {}).get(key)
        return (self.settings.get("parts", {}).get(key), ", ".join(map(str, p or [])),
                self.settings.get("colliders", {}).get(key))

    def store(self):
        if self.role:
            self.saved[self.role] = (node_value(self.source), self.pivot.text(), node_value(self.guide))

    def change(self):
        self.store()
        self.role = self.part.currentData()
        self.load(self.saved.get(self.role, self.initial(self.role)))

    def load(self, values):
        root, centre, guide = values
        with QSignalBlocker(self.source), QSignalBlocker(self.guide):
            set_node(self.source, root)
            self.pivot.setText(centre)
            set_node(self.guide, guide)
        self.enable_fields()

    def reset_part(self):
        self.load((None, "", None))

    def enable_fields(self):
        mount = self.role in CABIN
        editable = self.mode.currentData() != "legacy" and not self.retained
        self.source.setEnabled(editable and not mount and self.role != "chassis")
        self.pivot.setEnabled(self.cabin.currentData() == "auto" if mount else self.source.isEnabled())
        self.guide.setEnabled(editable and not mount and self.collision.currentData() == "fit")
        chassis = self.role == "chassis"
        self.form.setRowVisible(self.source, not mount and not chassis)
        self.form.setRowVisible(self.pivot, not chassis)
        self.form.setRowVisible(self.guide, not mount)
        self.form.labelForField(self.pivot).setText(
            "Position (m)" if mount else "Centre (m)" if self.role in GLASS else "Pivot (m)")
        if mount:
            hint = "Requires a matching seat row and fitted mounts."
        elif chassis:
            hint = "Use a separate shape to guide body collisions."
        elif self.role in GLASS:
            hint = "Select glass. Opening and breakage depend on the donor."
        else:
            hint = "Choose the outer part to include its trim. The donor sets the motion axis."
        self.source.setToolTip(hint+" Type to filter the parts.")
        self.pivot.setToolTip(hint+" Enter X, Y, Z in metres. X points right, Y forward and Z up.")
        self.count()

    def count(self):
        self.store()
        count = sum(any(v is not None and v != "" for v in values) or values[0] == ""
                    for key in TITLES for values in [self.saved.get(key, self.initial(key))])
        self.summary.setText("1 custom part" if count == 1 else f"{count} custom parts")
        self.summary.setVisible(bool(count))
        if self.role not in CABIN and node_value(self.guide):
            message = "The collision guide and its attached parts will be hidden in game."
        elif self.role in GLASS:
            message = "Opening and breakage depend on the donor."
        elif self.role in CABIN and not self.pivot.isEnabled():
            message = "Choose Fit supported mounts under Vehicle defaults to edit this position."
        elif self.role not in CABIN and self.mode.currentData() == "legacy":
            message = "Switch from Legacy assignments under Vehicle defaults to edit this part."
        else:
            message = ""
        self.hint.setText(message)
        self.hint.setVisible(bool(message))

    def candidate(self):
        self.store()
        row, occupants = deepcopy(self.settings), deepcopy(self.seats)
        for key, (root, xyz, guide) in self.saved.items():
            value = point(xyz, key)
            if key in CABIN:
                if value is None:
                    occupants.pop(key, None)
                else:
                    occupants[key] = value
                continue
            for field, part in (("parts", root), ("pivots", value), ("colliders", guide)):
                table = row.setdefault(field, {})
                if part is None:
                    table.pop(key, None)
                else:
                    table[key] = part
                if not table:
                    row.pop(field)
        for dest, key, box in ((row, "mode", self.mode), (row, "collision", self.collision),
                               (occupants, "mode", self.cabin)):
            if box.currentIndex() or key in dest:
                dest[key] = box.currentData()
        candidate = dict(self.original)
        for key, group in (("articulation", row), ("cabin", occupants)):
            if group or key in candidate:
                candidate[key] = group
        check(candidate, self.names)
        return candidate

    def submit(self):
        try:
            self.result_config = self.candidate()
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
        else:
            self.accept()


def edit(ui, *, role=None, pivot=None):
    if not ui.p:
        return
    ui.sync()
    dialog = MotionDialog(ui, ui.p["config"], ui.doc)
    if role and (index:=dialog.part.findData(role))>=0:
        dialog.part.setCurrentIndex(index)
    if pivot is not None:
        if role not in BODY or dialog.role != role or not dialog.pivot.isEnabled():
            return
        dialog.description.setText("Save changes the pivot at all detail levels. Travel stays in Studio.")
        dialog.pivot.setText(", ".join(format(value, ".9g") for value in pivot))
        dialog.pivot.setCursorPosition(0)
        dialog.count()

    while dialog.exec():
        if pivot is None or role not in dialog.result_config.get("articulation", {}).get("pivots", {}):
            break
        # A visual pivot can move beyond a supported damage region. Check
        # the same compiler plan before accepting an explicit preview edit.
        from activity import read_task, CancelledError
        from panel_preview import _assignments
        cfg = deepcopy(dialog.result_config)
        doc, blob, rows, donor = ui.doc, ui.data, ui.view.rows, ui.p["template"]
        try:
            read_task(ui, "Checking the pivot…", lambda: _assignments(
                doc, blob, cfg, donor, rows, preview_origins=False))
        except CancelledError:
            return
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            dialog.error.setText("Cannot apply this pivot. " + str(exc))
            dialog.error.show()
        else:
            break
    else:
        return
    before = deepcopy((ui.p["config"], ui.p["fit"]))
    after = deepcopy((dialog.result_config, ui.p["fit"]))
    if before != after:
        ui.restore_setup(after)
        ui.edits.append(("setup", before, after))
        ui.redos.clear()
        ui.say("Part assignments updated. Compile to check the fit.")
