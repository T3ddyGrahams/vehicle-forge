"""Shared numeric inspector row. The original spin box remains the value authority."""
from math import asinh, exp, isfinite, log, sinh

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (QDoubleSpinBox, QGridLayout, QLabel, QLayout, QSizePolicy,
                               QSlider, QSpinBox, QStyle, QStyleOptionSpinBox, QToolButton, QWidget)

from design import XS, XL, icon


_INITIAL = object()
_SLIDER_KEYS = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down,
                Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown)


class NumericField(QWidget):
    """Wrap a configured spin box without replacing its model or valueChanged slots.

    Add this widget instead of the spin to a form. Pass an external QLabel or
    the label text. Use set_value for silent loads and set_reset for a new
    source value. A callable reset returns a value when invoked. on_reset
    delegates clearing an override to the host instead.

    begin and finish bracket one slider gesture. With live=False, only preview
    receives intermediate values and the spin commits once on release.
    slider_range limits mouse travel only. Direct input keeps the full range.
    """
    begin = Signal()
    finish = Signal()
    cancelled = Signal()
    preview = Signal(object)

    def __init__(self, field, title, *, reset=_INITIAL, on_reset=None, tip=None,
                 logarithmic=False, live=True, slider_range=None, parent=None):
        super().__init__(parent)
        if not isinstance(field, (QDoubleSpinBox, QSpinBox)):
            raise TypeError("NumericField needs a QDoubleSpinBox or QSpinBox")
        self.field = field
        self._integer = isinstance(field, QSpinBox)
        self.live = live
        self.logarithmic = logarithmic
        self._origin = None
        self._range = None
        self._reset_value = field.value() if reset is _INITIAL else reset
        self._on_reset = on_reset
        self._stretch = 100
        self._stacked = False
        self._observed = None
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setObjectName("parameter")
        self.slider.setFocusPolicy(Qt.StrongFocus)
        self.slider.setMinimumWidth(0)
        self.slider.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.reset = QToolButton()
        self.reset.setObjectName("resetField")
        self.reset.setIcon(icon(0xe777))
        self.reset.setFixedSize(XL, XL)
        self.reset.setFocusPolicy(Qt.StrongFocus)
        if not field.objectName():
            field.setObjectName("parameter")
        field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        field.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._row = QGridLayout(self)
        self._row.setSizeConstraint(QLayout.SetNoConstraint)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(XS)
        self._row.setColumnStretch(0, 1)
        self._row.addWidget(self.slider, 0, 0)
        self._row.addWidget(field, 0, 1)
        self._row.addWidget(self.reset, 0, 2)
        self.setFocusProxy(field)
        self.setTabOrder(self.slider, field)
        self.setTabOrder(field, self.reset)

        if isinstance(title, QLabel):
            title.setBuddy(field)
            title = title.text().replace("&", "")
        description = tip or field.toolTip() or title
        self.setAccessibleName(title)
        if not field.accessibleName():
            field.setAccessibleName(title)
        field.setToolTip(description)
        self.slider.setAccessibleName(title)
        self.slider.setToolTip(description + "\nShift + arrow keys for fine adjustment. Esc cancels dragging.")
        self.reset.setAccessibleName("Reset " + title)
        self.reset.setToolTip(self.reset.accessibleName())
        self.slider.sliderPressed.connect(self._begin)
        self.slider.sliderReleased.connect(self._finish)
        self.slider.valueChanged.connect(self._slide)
        self.reset.clicked.connect(self._restore)
        field.valueChanged.connect(self.sync)
        if slider_range is not None:
            self.set_slider_range(*slider_range)
        else:
            self.sync()
        field.installEventFilter(self)
        self.slider.installEventFilter(self)

    def set_value(self, value):
        """Show a model value, preserving precision and the current reset target."""
        with QSignalBlocker(self.field):
            self.field.setValue(value)
        self.sync()

    def set_reset(self, value):
        """A number, a getter, or None while no reset is available."""
        self._reset_value = value
        self.sync()

    def set_reset_action(self, action):
        """Use an editor's restore operation. None returns to the numeric target."""
        self._on_reset = action
        self.sync()

    def set_slider_range(self, low=None, high=None):
        """Use a practical span, or restore the whole spin range with no arguments."""
        if low is None and high is None:
            self._range = None
        elif low is None or high is None or not isfinite(low) or not isfinite(high) or low >= high:
            raise ValueError("The slider needs a finite increasing range.")
        else:
            self._range = low, high
        self.sync()

    def _restore(self):
        if self._on_reset is not None:
            self._on_reset()
        else:
            value = self._reset_value
            if callable(value):
                value = value()
            if value is not None and self.field.minimum() <= value <= self.field.maximum():
                self.field.setValue(value)
        self.sync()

    def _begin(self):
        if self._origin is None and self.slider.isEnabled():
            self._origin = self.field.value()
            self.begin.emit()

    def _finish(self):
        if self._origin is None:
            return
        start, end = self._origin, self.field.value()
        self._origin = None
        if not self.live and start != end:
            # Commit through the same validated setter and native Qt signals as typing.
            with QSignalBlocker(self.field):
                self.field.setValue(start)
            self.field.setValue(end)
        self.sync()
        self.finish.emit()

    def _cancel(self):
        start, self._origin = self._origin, None
        self.slider.setSliderDown(False)
        if self.live:
            self.field.setValue(start)
        else:
            self.set_value(start)
        self.preview.emit(self.field.value())
        self.cancelled.emit()
        self.finish.emit()

    def _preview(self, value):
        if not self.slider.isEnabled():
            self.sync()
            return
        old = self.field.value()
        if self._integer:
            value = round(value)
        if not self.live and self._origin is not None:
            self.set_value(value)
        else:
            self.field.setValue(value)
        if old != self.field.value():
            self.preview.emit(self.field.value())
        else:
            self.sync()

    def _scale(self, value):
        if not self.logarithmic:
            return value
        if self._low > 0:
            return log(value)
        # A smooth logarithmic scale through zero, also valid for signed ranges.
        return asinh(value / self._step)

    def _slide(self, position):
        if position <= 0:
            value = self._low
        elif position >= self.slider.maximum():
            value = self._high
        else:
            t = position / self.slider.maximum()
            value = (1 - t) * self._scale(self._low) + t * self._scale(self._high)
            if self.logarithmic:
                value = exp(value) if self._low > 0 else self._step * sinh(value)
        self._preview(value)

    def _state(self):
        f = self.field
        return f.value(), f.minimum(), f.maximum(), f.singleStep(), 0 if self._integer else f.decimals()

    def sync(self):
        """Read the actual, possibly rounded or externally reloaded, field value."""
        value, low, high, step, decimals = self._observed = self._state()
        self._step = max(step, 10. ** -decimals)
        self._low, self._high = low, high
        if self._range:
            start, end = max(low, self._range[0]), min(high, self._range[1])
            if start < end:
                self._low, self._high = start, end
        a, b = self._low, self._high
        # A keyboard step must advance by at least one displayable number.
        ticks = 1000000 if self._integer else 1000
        if not self.logarithmic:
            ticks = max(1, round(min(ticks, (b-a) / (10. ** -decimals))))
        # The slider is a view. Never round-trip its reduced precision into the field.
        x = self._scale(max(a, min(b, value)))
        origin = self._scale(a)
        span = self._scale(b) - origin
        position = round(ticks * ((x-origin) / span)) if span else 0
        increment = 1
        if self.logarithmic and span:
            # Near zero a single logarithmic tick may round straight back.
            precision = 10. ** -decimals
            interval = max(self._scale(min(b, max(a, value+precision)))-x,
                           x-self._scale(max(a, min(b, value-precision))))
            increment = max(1, round(ticks * interval / span))
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, ticks)
            self.slider.setSingleStep(increment)
            self.slider.setPageStep(max(increment, ticks // 10))
            self.slider.setValue(position)
        enabled = self.field.isEnabled() and not self.field.isReadOnly()
        self.slider.setEnabled(enabled and bool(span))
        default = self._reset_value
        can_reset = self._on_reset is not None or callable(default) or (
            default is not None and low <= default <= high and default != value)
        self.reset.setEnabled(enabled and can_reset)
        # Keep the grab point stable. No geometry change or layout work on
        # every move. Release, resize and normal field changes still refit.
        if self._origin is None:
            self.slider.setAccessibleDescription(self.field.text())
            self._fit()

    def _fit(self):
        # Size for the current text, including localized units. A long numeric
        # range alone must not make every coordinate editor hundreds of pixels wide.
        field = self.field
        metrics = field.fontMetrics()
        text = metrics.horizontalAdvance(field.text())
        option = QStyleOptionSpinBox()
        field.initStyleOption(option)
        edit = field.style().subControlRect(QStyle.CC_SpinBox, option, QStyle.SC_SpinBoxEditField, field)
        pad = max(0, option.rect.width()-edit.width()) + 2*XS
        # Reserve a stable width for the useful span. A moving mouse should
        # not change the slider's travel as the sign or digit count changes.
        def extent(v):
            number = field.textFromValue(round(v) if self._integer else v)
            return metrics.horizontalAdvance(field.prefix()+number+field.suffix())
        span = max(extent(self._low), extent(self._high))
        width = max(84, text + pad, min(110, span + pad))
        available = self.width()
        stacked = available < width + XL + 2*XS + 44
        if stacked != self._stacked:
            self._stacked = stacked
            self._row.removeWidget(field)
            if stacked:
                self._row.addWidget(field, 1, 0, 1, 3)
                self.setTabOrder(self.slider, self.reset)
                self.setTabOrder(self.reset, field)
            else:
                self._row.addWidget(field, 0, 1)
                self.setTabOrder(self.slider, field)
                self.setTabOrder(field, self.reset)
            self.updateGeometry()
        width = max(1, available) if stacked else width
        if field.maximumWidth() != width:
            field.setFixedWidth(width)
        # Preserve every decimal and the unit on very narrow inspectors.
        stretch = max(70, min(100, (width-pad)*100 // max(1, text)))
        if stretch != self._stretch:
            self._stretch = stretch
            font = field.font()
            font.setStretch(stretch)
            field.lineEdit().setFont(font)

    def minimumSizeHint(self):
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.field:
            if kind in (QEvent.Show, QEvent.EnabledChange, QEvent.ReadOnlyChange,
                        QEvent.FontChange, QEvent.LocaleChange, QEvent.StyleChange):
                self.sync()
            elif kind == QEvent.Paint and self._observed != self._state():
                # Externally blocked loads produce no valueChanged or textChanged.
                self.sync()
        if kind == QEvent.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        if obj is self.slider:
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._begin()
            elif kind == QEvent.MouseButtonRelease and not obj.isSliderDown():
                self._finish()
            elif kind in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() in _SLIDER_KEYS:
                if not event.isAutoRepeat() and not obj.isSliderDown():
                    if kind == QEvent.KeyPress:
                        self._begin()
                    else:
                        self._finish()
            elif kind in (QEvent.Hide, QEvent.EnabledChange, QEvent.FocusOut) and self._origin is not None:
                self._finish()
        if kind == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape and self._origin is not None:
            event.accept()
            return True
        if kind == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape and self._origin is not None:
                self._cancel()
                return True
            if event.modifiers() == Qt.ShiftModifier:
                up = (Qt.Key_Up, Qt.Key_Right) if obj is self.slider else (Qt.Key_Up,)
                down = (Qt.Key_Down, Qt.Key_Left) if obj is self.slider else (Qt.Key_Down,)
                if key in up + down:
                    precision = 1 if self._integer else 10. ** -self.field.decimals()
                    delta = max(precision, self._step / 10.)
                    if self._integer:
                        delta = round(delta)
                    self._preview(self.field.value() + (delta if key in up else -delta))
                    return True
        return super().eventFilter(obj, event)
