# SPDX-License-Identifier: GPL-3.0-only
"""One explicit runner decision, independent of the installation worker."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout,
    QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

import design
from project import load
from resource_dialog import fit_setup
import runner_space
from vehicle_runtime import managed_player, player, runner_adapters as adapters, runners, stock_player


class PathLabel(QLabel):
    def __init__(self, value, display=None):
        super().__init__()
        self.full_text = str(value if display is None else display)
        self.setTextFormat(Qt.PlainText)
        self.setText(self.full_text)
        self.setToolTip(str(value))
        self.setAccessibleName(str(value))
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.full_text, Qt.ElideMiddle, self.width()))


def runner_name(row):
    target = row.get("stock_target") or row.get("profile_id")
    if target and adapters.adapter(target):
        return adapters.label(target).partition(" ·")[0]
    return row.get("name") or Path(row["path"]).stem


def profile_caption(row):
    """The picker identifies a saved installation, its technical report lives elsewhere."""
    name = runner_name(row).removesuffix(" stock").partition(" ·")[0]
    version = row.get("version")
    if version and version not in name and version not in ("unknown", "unverified"):
        name += " " + version
    if row.get("required_layered") is not None:
        name += " with " + (stock_player.FORGE_NAME if row["required_layered"] else "VISE 0.9.7")
    return name


def distinguish(combo, rows):
    """Add the shortest useful distinction only where two choices would read alike."""
    labels = {}
    for i in range(combo.count()):
        if combo.itemData(i) in rows:
            labels.setdefault(combo.itemText(i), []).append(i)
    for name, indexes in labels.items():
        if len(indexes) < 2:
            continue
        def labels_for(i):
            row = rows[combo.itemData(i)]
            folder = Path(row["path"]).parent
            runtime = ("Vise Forge" if row.get("layered_vfs") else "VISE 0.9.7")
            method = runtime if row.get("original_vfs") and not runner_space.is_mod(row) else runner_space.method(row)
            return [method, folder.name, str(Path(folder.parent.name) / folder.name), str(folder)]
        candidates = [labels_for(i) for i in indexes]
        suffixes = next((items for items in zip(*candidates) if len(set(items)) == len(indexes)), None)
        for pos, index in enumerate(indexes):
            suffix = suffixes[pos] if suffixes else "Profile " + str(pos + 1)
            combo.setItemText(index, f"{name} ({suffix})")


def _fixed_runtime(key, row):
    target = row.get("stock_target")
    if row.get("required_layered") is not None:
        return row["required_layered"]
    if adapters.is_darner(target) or adapters.dynamic(target):
        return True
    record = load(runners.directory(key) / "runner.json")
    if "managedSourceSha256" in record:
        return record.get("layeredVfs") is True
    return None


def _label(value, role="", *, wrap=False):
    label = QLabel()
    label.setObjectName(role)
    label.setTextFormat(Qt.PlainText)
    label.setText(value)
    label.setWordWrap(wrap)
    return label


class RunnerInstall(QDialog):
    """Show the actual scope of consent. Do not persist anything until accepted."""
    def __init__(self, parent, row, *, mod):
        super().__init__(parent)
        self.row, self.key, self.home = row, parent.key, parent.home
        self.game = parent.requested_folder or parent.folder
        self.setWindowTitle("Runner setup")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        local = bool(row.get("origin_unverified"))
        repair = mod and bool(row.get("native_repair"))
        updating = row.get("runner_update") and (row.get("native_bound") or not mod)
        action = "Update" if updating else "Repair" if repair else "Set up"
        self.path = Path(row["native_offer"]["path"] if mod else row["path"])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(design.L, design.L, design.L, design.L)
        outer.setSpacing(design.L)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        surface = QWidget()
        body = QVBoxLayout(surface)
        body.setContentsMargins(0, 0, design.XS, 0)
        body.setSpacing(design.M)
        self.scroll.setWidget(surface)
        outer.addWidget(self.scroll, 1)

        self.title = _label(f"{action} {runner_name(row)}?", "hero", wrap=True)
        body.addWidget(self.title)
        self.warning = _label("This installation hasn’t been verified.\nOnly continue if you trust its source.",
                              "trust", wrap=True)
        self.warning.setStyleSheet("color:" + design.COLORS["issue"])
        self.warning.setVisible(local)
        body.addWidget(self.warning)
        if repair or updating:
            notice = ("Close the game. Only Vehicle Forge files will be replaced." if mod else
                      "Your vehicles and settings will be kept. The previous installation can be restored.")
            body.addWidget(_label(notice, wrap=True))
        grid = QGridLayout()
        grid.setHorizontalSpacing(design.L)
        grid.setVerticalSpacing(design.S)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)
        self.folder = PathLabel(self.path.parent)
        grid.addWidget(_label("Installation folder", "muted"), 0, 0)
        grid.addWidget(self.folder, 0, 1)
        self.amounts = []
        for i in range(2):
            caption = _label("", "muted")
            value = _label("", wrap=True)
            grid.addWidget(caption, i + 1, 0, Qt.AlignTop)
            grid.addWidget(value, i + 1, 1)
            self.amounts.append((caption, value))
        self.low = _label("", "error", wrap=True)
        body.addWidget(self.low)
        self.note = _label("", wrap=True)
        body.addWidget(self.note)

        self.extra = QWidget()
        options = QVBoxLayout(self.extra)
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(design.S)
        self.method = QComboBox()
        self.method.setAccessibleName("Installation method")
        if mod:
            self.method.addItem("Mods folder (recommended)", True)
        if not mod or (not adapters.direct_title(row.get("profile_id")) and not repair
                       and not row.get("native_bound") and row.get("stock_target")
                       and row.get("support_available") and row.get("prepare_original")
                       and not row.get("runner_component")):
            self.method.addItem("Separate player", False)
        self.method.setEnabled(self.method.count() > 1)
        options.addWidget(self.method)
        # A recorded profile must never switch runtimes implicitly.
        self.fixed = _fixed_runtime(self.key, row) if self.method.findData(False) >= 0 else True
        self.choice = QCheckBox("Use Vise Forge (recommended)")
        self.choice.setObjectName("layeredVfs")
        self.choice.setChecked(self.fixed is not False)
        self.choice.setToolTip("Clear to use official VISE 0.9.7 with separate startup data.")
        options.addWidget(self.choice)
        self.runtime = _label("", "muted", wrap=True)
        options.addWidget(self.runtime)
        self.show_details = QPushButton("Technical details")
        self.show_details.setAutoDefault(False)
        self.show_details.setCheckable(True)
        options.addWidget(self.show_details)
        self.details = QPlainTextEdit()
        self.details.setAccessibleName("Installation details and checksums")
        self.details.setReadOnly(True)
        self.details.setMinimumWidth(0)
        self.details.setFixedHeight(self.fontMetrics().height() * 8)
        self.details.hide()
        options.addWidget(self.details)
        self.extra.hide()
        body.addWidget(self.extra)
        body.addStretch()

        actions = QHBoxLayout()
        self.cancel = QPushButton("Cancel")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.more = QPushButton("More options")
        self.more.setAutoDefault(False)
        self.more.setCheckable(True)
        verb = action if repair or updating else "Install"
        self.install = QPushButton("Trust && " + verb if local else verb)
        self.install.setAutoDefault(False)
        self.install.setObjectName("primary")
        self.install.clicked.connect(self.accept)
        actions.addStretch()
        for button in (self.cancel, self.more, self.install):
            actions.addWidget(button)
        outer.addLayout(actions)
        self.more.toggled.connect(self.extra.setVisible)
        self.show_details.toggled.connect(self.details.setVisible)
        self.more.toggled.connect(self.refresh)
        self.show_details.toggled.connect(self.refresh)
        self.method.currentIndexChanged.connect(self.refresh)
        self.choice.toggled.connect(self.refresh)
        self.resize(min(460, int(self.screen().availableGeometry().width() * .90)), 240)
        self.cancel.setFocus()
        self.refresh()

    @property
    def mod(self):
        return self.method.currentData() is True

    @property
    def layered(self):
        return self.mod or self.choice.isChecked()

    def refresh(self):
        row = self.row
        space = runner_space.requirements(self.home, self.key, self.game, row, mod=self.mod)
        issues = []
        for i, (caption, value) in enumerate(self.amounts):
            caption.setVisible(i < len(space))
            value.setVisible(i < len(space))
            if i < len(space):
                name, amount, dest = space[i]
                caption.setText(name)
                value.setText(runner_space.compact(amount))
                if amount and dest:
                    try:
                        free = runner_space.available(dest)
                    except (OSError, ValueError):
                        free = None
                    if free is not None and free < amount:
                        issues.append(f"Only {runner_space.compact(free)} free on {Path(dest).anchor}")
        self.low.setText("\n".join(issues))
        self.low.setVisible(bool(issues))
        self.install.setEnabled(not issues)
        self.choice.setVisible(not self.mod and self.fixed is None)
        layered = self.layered
        self.runtime.setText(stock_player.FORGE_NAME if layered else "Original VISE 0.9.7")
        note = ""
        if not self.mod:
            note = ("A separate player uses a private copy of the game archive." if layered else
                    "Original VISE 0.9.7 requires a readable META/XML file.")
        elif adapters.direct_title(row.get("profile_id")):
            note = "Experimental direct player. Start it with Launch Game in Studio. The original LMB launcher stays separate."
        elif row.get("graphics_action"):
            method = "Microsoft NuGet download" if row.get("graphics_download") else "Local Microsoft package"
            note = f'{row["graphics_action"]} {method}. Existing runner files are kept.'
        self.note.setText(note)
        self.note.setVisible(bool(note))
        # Never leave the previous choice's pin or installation target on screen.
        if self.show_details.isChecked():
            self.details.setPlainText(self._report())
        elif self.details.toPlainText():
            self.details.clear()
        fit_setup(self, self.scroll)

    def _report(self):
        row = self.row
        source, notice = runner_space.runtime_source(self.layered)
        lines = [str(self.path), self.runtime.text(), source, notice]
        if self.mod:
            pair = row["native_offer"]
            pin, parts = pair["archiveSha256"], pair["components"]
            lines += [pair["mods"], "Runner SHA-256 " + pair["hostSha256"],
                      "Runtime files " + str(pair["runtime"]), runner_space.mod_space(row, details=True)]
        else:
            if self.layered:
                pin, parts = player.LAYERED_PIN, stock_player.FORGE_0910
                lines.append("No separate META/XML export needed.")
            else:
                pin, parts = player.PIN, player.UPSTREAM_097
                lines.append("Original VISE requires a readable startup META/XML file or a verified export.")
            lines += [row.get("native_unavailable") or row.get("native_note", ""),
                      "Runner SHA-256 " + row["sha256"],
                      "Private player " + str(managed_player.folder_for(self.key)),
                      runner_space.managed_space(self.home, self.key, self.game, row)]
        lines += [row.get("error"), "ZIP SHA-256 " + pin]
        lines.extend(f"{k}  {v}" for k, v in parts.items())
        return "\n".join(filter(None, lines))
