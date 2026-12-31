"""Small shared rows for Studio's light inspector and its preview controls."""
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QLineEdit, QWidget)
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from design import XS, disclosure, icon
from editor_widgets import Caption, tool
from native_materials import srgb
from gta5_paint import linear
from property_controls import NumericField


def section(layout, title, expanded=False, accessory=None):
    """Use the Studio disclosure, optionally with an always visible action."""
    index = layout.count()
    body = disclosure(layout, title, expanded)
    body.setSpacing(XS)
    body.setContentsMargins(0, 0, 0, 0)
    header = layout.itemAt(index).widget()
    if accessory is not None:
        layout.removeWidget(header)
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(XS)
        h.addWidget(header, 1)
        h.addWidget(accessory)
        layout.insertLayout(index, h)
    return header, body


def column(widget):
    box = QVBoxLayout(widget)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(XS)
    return box


def row(body, *widgets):
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(XS)
    for widget in widgets:
        h.addWidget(widget)
    body.addLayout(h)
    return h


def button(text, tip, slot, glyph=None):
    control = QPushButton(text)
    control.setAccessibleName(text.replace("&&", "&"))
    control.setToolTip(tip)
    if glyph:
        control.setIcon(icon(glyph, size=16))
    control.clicked.connect(lambda: slot())
    return control


def combo(title, tip):
    control = QComboBox()
    control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    control.setMinimumContentsLength(4)
    control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    control.setAccessibleName(title)
    control.setToolTip(tip)
    return control


def caption(body, text=""):
    w = Caption(text, "muted")
    body.addWidget(w)
    return w


def form(body):
    grid = QGridLayout()
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(XS)
    grid.setColumnStretch(1, 1)
    body.addLayout(grid)
    return grid


def field(grid, title, widget):
    label = QLabel(title)
    label.setBuddy(widget)
    label.setToolTip(widget.toolTip())
    i = grid.rowCount() if grid.count() else 0
    grid.addWidget(label, i, 0)
    grid.addWidget(widget, i, 1)
    return label


def number(grid, title, limits, step, unit, value, tip, *, decimals=2, **options):
    spin = QDoubleSpinBox()
    spin.setDecimals(decimals)
    spin.setRange(*limits)
    spin.setKeyboardTracking(False)
    spin.setSingleStep(step)
    spin.setValue(value)
    spin.setSuffix(unit)
    label = QLabel(title)
    label.setToolTip(tip)
    control = NumericField(spin, label, tip=tip, **options)
    control.label = label
    control.preview_range = limits
    i = grid.rowCount() if grid.count() else 0
    grid.addWidget(label, i, 0)
    grid.addWidget(control, i, 1)
    return control


class Tint(QWidget):
    """Accessible RGB entry. Store linear values and convert only at input/output."""
    changed = Signal(list)

    def __init__(self,title,tip):
        super().__init__()
        self.setAccessibleName(title)
        self.setToolTip(tip)
        self.picker = tool(title,"picker",self.open,tip=tip)
        self.chip = QPushButton()
        self.chip.setAccessibleName(title)
        self.chip.setToolTip(tip)
        self.chip.setFixedWidth(52)
        self.chip.clicked.connect(self.open)
        self.entry = QLineEdit()
        self.entry.setAccessibleName(title+" in hexadecimal sRGB")
        self.entry.setToolTip("Enter six sRGB digits. The leading # is optional.")
        self.entry.setMaxLength(7)
        self.entry.editingFinished.connect(self.commit)
        self.entry.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setFocusProxy(self.entry)
        row(column(self),self.chip,self.entry,self.picker)
        self.display((1.,1.,1.))

    def display(self,color):
        tint = QColor(*(srgb(v) for v in color))
        self.entry.setPlaceholderText("")
        self.current = tint.name().upper()
        self.entry.setText(self.current)
        self.chip.setStyleSheet("background:"+self.current+";border:1px solid palette(mid);border-radius:4px")

    def commit(self):
        value = self.entry.text().strip().removeprefix("#")
        color = QColor("#"+value)
        if len(value)==6 and color.isValid():
            self.accept(color)
        else:
            self.entry.setText("" if self.entry.placeholderText() else self.current)

    def open(self):
        color = QColorDialog.getColor(QColor(self.current),self)
        if color.isValid():
            self.accept(color)

    def accept(self,color):
        if color.name().upper()!=self.current or self.entry.placeholderText():
            self.changed.emit([linear(v*255) for v in color.getRgbF()[:3]])
        self.entry.setText("" if self.entry.placeholderText() else self.current)

    def mixed(self):
        self.entry.setPlaceholderText("Mixed colours")
        self.entry.clear()
        self.current = "#FFFFFF"
        self.chip.setStyleSheet("background:palette(mid)")


def lamp_label(function, side=""):
    """Human-facing names. Keep the actual joint and source key in the tooltip."""
    from lamp_simulation import GROUPS
    name = {"low": "Headlight", "high": "High beam", "daytime": "Daytime light",
            "left": "Indicator", "right": "Indicator", "brake": "Brake light",
            "reverse": "Reverse light", "tail": "Taillight", "side": "Side indicator",
            "front": "Front indicator", "rear": "Rear indicator"}.get(function)
    if not name:
        name = GROUPS[function].name if function in GROUPS else "Surface"
    return name + {"left": " L", "right": " R", "center": " · centre"}.get(side, "")
