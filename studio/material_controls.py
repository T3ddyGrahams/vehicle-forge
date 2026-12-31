"""Compact, keyboard-accessible material controls. Colour factors stay linear in the project."""
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from design import COLORS, XS, XL, icon
from gta5_paint import linear
from native_materials import srgb
from property_controls import NumericField


_SEARCH = Qt.UserRole + 1


def describe_choice(combo, index, title, source):
    """Keep the original lookup in the completer without exposing it in every row."""
    combo.setItemText(index, title)
    combo.setItemData(index, source, Qt.ToolTipRole)
    combo.setItemData(index, title + " " + source, _SEARCH)
    if combo.completer().completionRole() != _SEARCH:
        combo.completer().setCompletionRole(_SEARCH)


def label(text="", style="muted"):
    result = QLabel(text)
    result.setWordWrap(True)
    result.setTextFormat(Qt.PlainText)
    result.setObjectName(style)
    if style == "warning":
        result.setStyleSheet("color:" + COLORS["issue"])
    result.setTextInteractionFlags(Qt.TextSelectableByMouse)
    result.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return result


def line(box):
    row = QHBoxLayout()
    row.setSpacing(XS)
    box.addLayout(row)
    return row


def compact(widget, title):
    widget.setMinimumWidth(0)
    widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    widget.setAccessibleName(title)
    widget.setToolTip(title)
    return widget


def menu(title, searchable=False):
    combo = compact(QComboBox(), title)
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    if searchable:
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.NoInsert)
        combo.completer().setCompletionMode(combo.completer().CompletionMode.PopupCompletion)
        combo.completer().setCaseSensitivity(Qt.CaseInsensitive)
        combo.completer().setFilterMode(Qt.MatchContains)
        combo.lineEdit().setPlaceholderText("Search…")
        combo.setProperty("assetSearch",True)
        # A partial search may not become the displayed property after focus leaves.
        def restore():
            if combo.currentIndex() >= 0:
                combo.setEditText(combo.itemText(combo.currentIndex()))
                combo.lineEdit().setCursorPosition(0)
        combo.lineEdit().editingFinished.connect(restore)
        combo.currentIndexChanged.connect(lambda _: combo.lineEdit().setCursorPosition(0))
    return combo


def revert(title):
    button = QToolButton()
    button.setObjectName("resetField")
    button.setFixedSize(XL, XL)
    button.setIcon(icon(0xe777))
    button.setToolTip("Restore " + title)
    button.setAccessibleName(button.toolTip())
    return button


def spin(title, lo, hi, decimals=4):
    field = compact(QDoubleSpinBox(), title)
    field.setDecimals(decimals)
    field.setRange(lo, hi)
    field.setKeyboardTracking(False)
    field.setSingleStep(.01 if decimals else 1)
    field.setButtonSymbols(QDoubleSpinBox.NoButtons)
    field.setAlignment(Qt.AlignCenter)
    return field


class Control(QWidget):
    changed = Signal(object)
    begin = Signal()
    finish = Signal()
    cancelled = Signal()

    def __init__(self, title, *, reset=True):
        super().__init__()
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(0, 0, 0, 0)
        self.layout_box.setSpacing(0)
        self.title = label(title, "")
        self.title.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        if reset:
            self.reset = revert(title)

    def update_status(self, changed, details):
        self.reset.setEnabled(changed)
        self.setToolTip(details)
        self.title.setToolTip(details)


class Numeric(Control):
    """The slider has a practical working range. The field permits the whole range."""
    def __init__(self, title, low=0., high=1., slider_max=None, *, logarithmic=False):
        super().__init__(title, reset=False)
        self.row = line(self.layout_box)
        self.title.setFixedWidth(90)
        self.row.addWidget(self.title)
        self.field = spin(title, low, high)
        self.field.setButtonSymbols(QDoubleSpinBox.UpDownArrows)
        self.number = NumericField(self.field, self.title, reset=None, logarithmic=logarithmic,
                                   slider_range=(low, slider_max) if slider_max is not None else None)
        self.slider, self.reset = self.number.slider, self.number.reset
        self.row.addWidget(self.number, 1)
        self.number.begin.connect(self.begin)
        self.number.cancelled.connect(self.cancelled)
        self.number.finish.connect(self.finish)
        self.field.valueChanged.connect(self._typed)

    def update_status(self, changed, details):
        # A reset removes the authored override rather than baking today's auto value.
        self.number.set_reset_action(self.restore if changed else None)
        full = self.title.text() + "\n" + details
        self.title.setToolTip(full)
        self.field.setToolTip(full)
        self.slider.setToolTip(full + "\nShift + arrows for fine steps. Esc cancels dragging.")

    def restore(self):
        self.changed.emit(None)

    def _typed(self, value):
        self.changed.emit(value)

    def set_value(self, value):
        self.number.set_value(value)


class SurfaceWidth(Numeric):
    """Two editing scales for a single roughness value and undo history."""

    def __init__(self):
        super().__init__("Roughness")
        self.title.hide()
        self.flip = QToolButton()
        self.flip.setObjectName("tool")
        self.flip.setAutoRaise(True)
        self.flip.setFixedWidth(self.title.width())
        self.flip.setFocusPolicy(Qt.StrongFocus)
        self.flip.clicked.connect(self.toggle)
        self.row.insertWidget(0, self.flip)
        self.gloss = False
        self.preview = False
        self.describe(False)

    def toggle(self):
        value = self.field.value()
        roughness = 1 - value if self.gloss else value
        self.gloss = not self.gloss
        self.describe(self.preview)
        self.set_value(roughness)

    def describe(self, preview):
        self.preview = preview
        name = "Glossiness" if self.gloss else "Roughness"
        self.title.setText(name + (" (preview)" if preview else ""))
        self.flip.setText(name + " ⇄")
        self.flip.setAccessibleName("Use roughness" if self.gloss else "Use glossiness")
        self.flip.setToolTip(self.flip.accessibleName() + ". Glossiness is one minus roughness." +
                             (" Preview only." if preview else ""))
        for control in (self.field, self.slider):
            control.setAccessibleName(name)
            control.setToolTip(name)
        self.reset.setAccessibleName("Restore " + name.lower())
        self.reset.setToolTip(self.reset.accessibleName())

    def _typed(self, value):
        self.changed.emit(round(1 - value, self.field.decimals()) if self.gloss else value)

    def set_value(self, value):
        super().set_value(1 - value if self.gloss else value)


class Choice(Control):
    def __init__(self, title, options):
        super().__init__(title)
        row = line(self.layout_box)
        self.title.setFixedWidth(90)
        row.addWidget(self.title)
        self.combo = menu(title)
        self.title.setBuddy(self.combo)
        row.addWidget(self.combo, 1)
        row.addWidget(self.reset)
        for key, name in options.items():
            self.combo.addItem(name, key)
        self.combo.activated.connect(lambda _: self.changed.emit(self.combo.currentData()))

    def set_value(self, value):
        self.combo.setCurrentIndex(self.combo.findData(value))


class Vector(Control):
    def __init__(self, title, low, high):
        super().__init__(title)
        row = line(self.layout_box)
        self.title.setFixedWidth(68)
        row.addWidget(self.title)
        self.fields = []
        self.values = []
        for i, axis in enumerate("UV"):
            row.addWidget(QLabel(axis))
            field = spin(title + " " + axis, low, high)
            field.setToolTip(title + " " + axis + " for all editable textures")
            field.valueChanged.connect(lambda value, n=i: self.update_component(n, value))
            self.fields.append(field)
            row.addWidget(field, 1)
        row.addWidget(self.reset)

    def update_component(self, n, value):
        self.values[n] = value
        self.changed.emit(self.values.copy())

    def set_value(self, values):
        self.values = list(values)
        for field, value in zip(self.fields, values):
            with QSignalBlocker(field):
                field.setValue(value)


class Colour(Control):
    """Numeric input can use either space. Alpha is always a linear coverage factor."""
    def __init__(self, title, alpha=False):
        super().__init__(title)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.layout_box.setSpacing(XS)
        self.alpha = alpha
        self.values = [1.] * (4 if alpha else 3)
        self.encoded = False
        header = line(self.layout_box)
        header.addWidget(self.title, 1)
        self._swatch_code = None
        self.swatch = QPushButton()
        self.swatch.setFixedWidth(42)
        self.swatch.setAccessibleName(title + " colour picker")
        self.swatch.clicked.connect(self.pick)
        header.addWidget(self.swatch)
        self.hex = QLineEdit()
        self.hex.setFixedWidth(84)
        self.hex.setAlignment(Qt.AlignCenter)
        self.hex.setAccessibleName(title + " hex color")
        self.hex.setToolTip("Enter a color as #RRGGBB. Opacity stays unchanged.")
        self.hex.editingFinished.connect(self.from_hex)
        header.addWidget(self.hex)
        header.addWidget(self.reset)
        self.invalid = label("Use #RRGGBB. Color unchanged.", "warning")
        self.invalid.hide()
        self.layout_box.addWidget(self.invalid)
        row = line(self.layout_box)
        self.fields = []
        for i, name in enumerate("RGBA" if alpha else "RGB"):
            field = spin(title + " " + name, 0, 1)
            field.setToolTip(f"{title}\n{name}")
            field.setStyleSheet("QDoubleSpinBox { padding-left: 2px; padding-right: 2px; }")
            field.valueChanged.connect(lambda v, n=i: self._typed(n, v))
            self.fields.append(field)
            if name == "A":
                field.setButtonSymbols(QDoubleSpinBox.UpDownArrows)
                field.setStyleSheet("")
                opacity = line(self.layout_box)
                caption = QLabel("Opacity")
                caption.setFixedWidth(90)
                opacity.addWidget(caption)
                self.opacity = NumericField(field, caption, reset=1., tip="0 is transparent and 1 is opaque.")
                self.opacity.begin.connect(self.begin)
                self.opacity.cancelled.connect(self.cancelled)
                self.opacity.finish.connect(self.finish)
                opacity.addWidget(self.opacity, 1)
                continue
            field.setPrefix(name + "   ")
            row.addWidget(field, 1)
        self.refresh()

    def set_space(self, encoded):
        self.encoded = bool(encoded)
        self.refresh()

    def _typed(self, n, value):
        if self.encoded and n < 3:
            value = linear(value)
        self.values[n] = value
        self._paint()
        self.changed.emit(self.values.copy())

    def _paint(self):
        value = QColor(*(srgb(c) for c in self.values[:3]))
        code = value.name().upper()
        self.invalid.hide()
        if self.hex.text() != code:
            self.hex.setText(code)
        if self._swatch_code != code:
            self._swatch_code = code
            self.swatch.setToolTip("Choose a color\n" + code)
            self.swatch.setStyleSheet(f"QPushButton {{background:{code}; padding:4px;}}")
        return value

    def from_hex(self):
        digits = self.hex.text().strip().removeprefix("#")
        if len(digits) != 6 or any(c not in "0123456789abcdefABCDEF" for c in digits):
            self._paint()
            self.invalid.show()
            return
        rgb = list(bytes.fromhex(digits))
        if rgb == [srgb(c) for c in self.values[:3]]:
            # A focus change must not quantize a high-precision imported color.
            self._paint()
            return
        self.set_value([*(linear(channel) for channel in rgb), *self.values[3:]])
        self.changed.emit(self.values.copy())

    def refresh(self):
        for i, (field, component) in enumerate(zip(self.fields, self.values)):
            encoded = self.encoded and i < 3
            with QSignalBlocker(field):
                field.setDecimals(0 if encoded else 4)
                field.setMaximum(255 if encoded else 1.)
                field.setSingleStep(1 if encoded else .01)
                field.setValue(srgb(component) if encoded else component)
        if self.alpha:
            self.opacity.sync()
        self._paint()

    def set_value(self, value):
        self.values = list(value)
        self.refresh()

    def pick(self):
        original = self.values.copy()
        dialog = QColorDialog(self._paint(), self)
        dialog.setWindowTitle(self.swatch.accessibleName())
        dialog.setOption(QColorDialog.DontUseNativeDialog)
        def preview(c):
            self.set_value([*(linear(channel) for channel in c.getRgb()[:3]), *original[3:]])
            self.changed.emit(self.values.copy())
        dialog.currentColorChanged.connect(preview)
        self.begin.emit()
        try:
            if not dialog.exec() and self.values != original:
                self.set_value(original)
                self.cancelled.emit()
        finally:
            self.finish.emit()
            dialog.deleteLater()
