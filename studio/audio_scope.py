"""Shared Studio monitor for real preview PCM. Never opens an audio device."""
import math

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QActionGroup, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from design import COLORS, S, TYPE, XS, icon
from editor_widgets import Caption
from engine_sound.levels import PCMFeed


def decibels(level):
    if level <= 0:
        return "−∞"
    return f"{20*math.log10(level):.1f}".replace("-", "−")


def spectrum(samples, rate, count):
    """Hann-windowed mono peak amplitude by logarithmic frequency band."""
    high = min(20000, rate/2)
    if len(samples) < 64 or high <= 20:
        return None
    samples = samples[-4096:]
    window = np.hanning(len(samples))
    amp = abs(np.fft.rfft(window * (samples - samples.mean()))) * (2/window.sum())
    if not len(samples) % 2:
        amp[-1] *= .5
    frequency = np.fft.rfftfreq(len(samples), 1/rate)
    bands = np.geomspace(20, high, count+1)
    result = np.zeros(count)
    keep = (frequency >= 20) & (frequency <= high)
    slots = np.searchsorted(bands[1:], frequency[keep])
    np.maximum.at(result, slots, amp[keep])
    return result


def trace(samples, span, width):
    """Use every sample. Every visible column keeps both signed extrema."""
    count = min(span, len(samples))
    data = samples[-count:]
    columns = min(count, max(1, round(width * count / span)))
    edges = np.arange(columns) * count // columns
    return np.minimum.reduceat(data, edges), np.maximum.reduceat(data, edges)


class _Plot(QWidget):
    """Cache only the latest path. Painting, aggregation and FFT stay on Qt."""
    def __init__(self, parent):
        super().__init__(parent)
        self.frame = None
        self.window = 500
        self.gain = None
        self.frequency = False
        self.hold = False
        self._geometry = None
        self.setMinimumSize(180, 44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("Preview waveform")
        self.setToolTip("Rolling mono mix of samples sent to the output. "
                        "Display gain changes the graph only.")

    def sizeHint(self):
        return QSize(340, 82)

    def redraw(self):
        self._geometry = None
        self.update()

    def resizeEvent(self, event):
        self._geometry = None
        super().resizeEvent(event)

    @property
    def zoom(self):
        if self.gain is not None:
            return self.gain
        if self.frequency or self.frame is None or not self.frame.highest:
            return 1.
        # Only step down when a new session peak needs more headroom. Never
        # normalize each frame, which would mask changes in the engine level.
        return 2. ** max(0, min(5, math.floor(-math.log2(self.frame.highest))))

    def build(self, width, height):
        frame = self.frame
        span = max(1, round(frame.rate * self.window / 1000))
        data = frame.mono[-span:]
        path = QPainterPath()
        if self.frequency:
            magnitudes = spectrum(data, frame.rate, min(160, width//5))
            if magnitudes is None:
                return None
            db = 20 * np.log10(np.maximum(1e-4, self.zoom * magnitudes))
            tops = np.clip(-db/80., 0, 1) * height
            step = width / len(tops)
            for i, top in enumerate(tops):
                if top < height:
                    path.addRect(QRectF(i*step, top, step-1, height-top))
        else:
            lo, hi = trace(data, span, width)
            y = (height-1)/2.
            left = width * (1.-len(data)/span)
            step = (width-left)/len(lo)
            low = y * (1 - np.clip(lo.astype(float)*self.zoom, -1, 1)) + .5
            high = y * (1 - np.clip(hi.astype(float)*self.zoom, -1, 1)) + .5
            path.moveTo(left, low[0])
            for i, (a, b) in enumerate(zip(low, high)):
                x = left + (i+.5)*step
                path.lineTo(x, b)
                path.lineTo(x, a)
        return path

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor(COLORS["canvas"]))
            font = self.font()
            font.setPointSize(TYPE["note"])
            p.setFont(font)
            p.setPen(QColor(COLORS["dim"]))
            if self.frame is None:
                p.drawText(self.rect(), Qt.AlignCenter, "No audio samples yet")
                return

            label = p.fontMetrics().height() + XS
            width = self.width()-2*S
            height = self.height()-label-XS
            p.translate(S, XS)
            p.setPen(QColor(COLORS["line"]))
            for q in range(1, 4):
                p.drawLine(0, q*height//4, width, q*height//4)
                p.drawLine(q*width//4, 0, q*width//4, height)
            if self._geometry is None:
                self._geometry = self.build(width, height)
            if self.frequency:
                left = "20 Hz"
                right = f"{min(self.frame.rate/2000, 20):g} kHz"
                if self._geometry is not None:
                    p.fillPath(self._geometry, QColor(COLORS["accent"]))
                else:
                    p.setPen(QColor(COLORS["muted"]))
                    p.drawText(QRectF(0, 0, width, height), Qt.AlignCenter, "Not enough samples")
            else:
                left = "−1 s" if self.window == 1000 else f"−{self.window} ms"
                right = "Now"
                p.setPen(QColor(COLORS["border"]))
                p.drawLine(0, height//2, width, height//2)
                if self.hold and 0 < self.frame.highest*self.zoom <= 1:
                    p.setPen(QPen(QColor(COLORS["issue"]), 1, Qt.DashLine))
                    for sign in (-1, 1):
                        y = round((height-1)*(1+sign*self.frame.highest*self.zoom)/2)
                        p.drawLine(0, y, width, y)
                # A fixed-pixel trace retains narrow transients and avoids
                # expanding every steep segment into a polygon at high DPI.
                pen = QPen(QColor(COLORS["accent"]), 1)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawPath(self._geometry)

            box = QRectF(0, height, width, label)
            p.setPen(QColor(COLORS["muted"]))
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, left)
            mode = "Spectrum" if self.frequency else "Waveform" if width >= 260 else ""
            scale = "Auto " if self.gain is None and not self.frequency else ""
            center = f"{mode}  {scale}×{self.zoom:g}".strip()
            p.drawText(box, Qt.AlignCenter, center)
            p.drawText(box, Qt.AlignRight | Qt.AlignVCenter, right)


_STATES = {"ready":"Ready", "starting":"Starting", "playing":"Playing", "paused":"Paused",
           "stopped":"Stopped", "ended":"Ended", "error":"Error"}


class AudioScope(QWidget):
    """Connect to a fresh PCMFeed on play, clear when the source changes."""
    def __init__(self, parent=None, *, source="Studio preview"):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(222)
        self._feed = None
        self.frame = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(XS)
        top = QHBoxLayout()
        top.setSpacing(S)
        self.source = Caption(source, "muted")
        self.status = QLabel()
        self.rpm = QLabel()
        self.rpm.setToolTip("Engine speed for the last submitted audio block.")
        top.addWidget(self.source, 1)
        top.addWidget(self.status)
        top.addWidget(self.rpm)
        self.plot = _Plot(self)

        self.options = QToolButton()
        self.options.setIcon(icon("settings"))
        self.options.setFocusPolicy(Qt.StrongFocus)
        self.options.setPopupMode(QToolButton.InstantPopup)
        self.options.setStyleSheet("QToolButton {padding: 2px 14px 2px 4px}")
        self.options.setToolTip("Adjust the waveform, spectrum and peak display.")
        self.options.setAccessibleName("Waveform display settings")
        menu = QMenu(self.options)
        self.options.setMenu(menu)
        menu.setToolTipsVisible(True)
        self.times = self._choices(menu, "Time span", "window", (50, 100, 250, 500, 1000),
                                   lambda v: "1 s" if v == 1000 else f"{v} ms")
        self.gains = self._choices(menu, "Display gain", "gain", (None, .5, 1, 2, 4, 8, 16, 32),
                                   lambda v: "Auto fit waveform" if v is None else f"×{v:g}")
        menu.addSeparator()
        self.hold = menu.addAction("Peak hold")
        self.hold.setCheckable(True)
        self.hold.setToolTip("Read the highest channel peak since playback started.")
        self.hold.toggled.connect(self.settings_changed)
        self.spectrum = menu.addAction("Frequency spectrum")
        self.spectrum.setCheckable(True)
        self.spectrum.setToolTip("Show the last 4,096 samples or the shorter selected time span. "
                                 "The graph covers −80 to 0 dBFS at ×1.")
        self.spectrum.toggled.connect(self.settings_changed)
        top.addWidget(self.options)
        layout.addLayout(top)
        layout.addWidget(self.plot, 1)
        foot = QHBoxLayout()
        foot.setSpacing(S)
        self.meters = Caption()
        self.clip = QLabel()
        self.clip.setToolTip("Highest input since playback started. Full scale is 0 dBFS. "
                             "Clip means the output had to limit a sample.")
        foot.addWidget(self.meters, 1)
        foot.addWidget(self.clip)
        layout.addLayout(foot)
        self.clear()

    def _choices(self, menu, title, field, choices, label):
        submenu = menu.addMenu(title)
        group = QActionGroup(submenu)
        for value in choices:
            item = submenu.addAction(label(value))
            item.setCheckable(True)
            item.setData(value)
            item.setChecked(value == getattr(self.plot, field))
            group.addAction(item)
        group.triggered.connect(self.settings_changed)
        return group

    def settings_changed(self):
        plot = self.plot
        plot.window = self.times.checkedAction().data()
        plot.gain = self.gains.checkedAction().data()
        plot.hold = self.hold.isChecked()
        plot.frequency = self.spectrum.isChecked()
        plot.setAccessibleName("Frequency spectrum" if plot.frequency else "Preview waveform")
        self._meters()
        plot.redraw()

    def _meters(self):
        frame = self.frame
        if frame is None:
            self.rpm.hide()
            self.clip.clear()
            self.meters.setText("Peak —     RMS —  dBFS")
            return
        self.rpm.setVisible(frame.rpm is not None)
        if frame.rpm is not None:
            self.rpm.setText(f"{frame.rpm:,} RPM")
        peak = ("Hold "+decibels(frame.highest) if self.hold.isChecked()
                else "Peak "+decibels(frame.peak))
        current = "Peak "+decibels(frame.peak)
        if self.hold.isChecked() and self.width() >= 340:
            peak = current+"     "+peak
        self.meters.setText(f"{peak}     RMS {decibels(frame.rms)}  dBFS")
        self.meters.setToolTip(f"{current}\nRMS {decibels(frame.rms)}\nHold {decibels(frame.highest)} dBFS"
                               +"\nPeak and RMS over the last 100 ms of all channels. "
                               "Hold keeps the highest peak since playback started.")
        text, colour = (("Clip", "error") if frame.highest > 1. else
                        ("Full scale", "issue") if frame.highest == 1. else ("No clip", "muted"))
        if self.clip.text() != text:
            self.clip.setText(text)
            self.clip.setStyleSheet("color:"+COLORS[colour])
            self.layout().activate()

    def _state(self, state):
        active = state in ("starting", "playing", "paused") and self.isVisible()
        if active:
            interval = 160 if state == "paused" else 40
            if not self.timer.isActive() or self.timer.interval() != interval:
                self.timer.start(interval)
        else:
            self.timer.stop()
        if self.status.text() != _STATES[state]:
            self.status.setText(_STATES[state])
            self.status.setAccessibleName("Playback status  "+_STATES[state])
            colour = {"playing":"accent", "paused":"issue", "error":"error"}.get(state, "muted")
            self.status.setStyleSheet("font-weight:600;color:"+COLORS[colour])
            self.layout().activate()

    def clear(self):
        self._feed = self.frame = self.plot.frame = None
        self._state("ready")
        self._meters()
        self.plot.redraw()

    def attach(self, feed, source=None):
        self.clear()
        if source is not None:
            self.source.setText(source)
        if isinstance(feed, PCMFeed):
            self._feed = feed
            self.refresh()

    def refresh(self):
        if self._feed is None:
            return
        state = self._feed.status
        frame = self._feed.snapshot(self.frame.frames if self.frame else 0)
        if frame is not None:
            self.plot.frame = self.frame = frame
            self._meters()
            self.plot.redraw()
        self._state(state)

    def stop(self):
        """Freeze the last frame after the output worker has stopped."""
        if self._feed is not None:
            self.refresh()
            state = self._feed.status
            self._feed = None
            self._state(state if state in ("ended", "error") else "stopped")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.hold.isChecked():
            self._meters()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
