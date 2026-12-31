"""Editor-only A/B playback of exposed local vehicle sound effects."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QSpinBox, QVBoxLayout, QFileDialog, QSizePolicy, QWidget)

from audio_scope import AudioScope
from design import COLORS, M, S, XS, icon
from editor_widgets import Caption, InfoRows
from property_controls import NumericField
from studio_settings import audio_preferences, AudioPreferences
from engine_sound import references as samples


def _note(message=""):
    w = QLabel(message)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName("muted")
    w.setWordWrap(True)
    w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return w


def _join(body):
    line = QHBoxLayout()
    line.setSpacing(XS)
    body.addLayout(line)
    return line


def _button(parent, text, callback, symbol=None, primary=False):
    action = QPushButton(text)
    action.setAutoDefault(False)
    if symbol:
        action.setIcon(icon(symbol, COLORS["dark" if primary else "ink"], size=16))
    if primary:
        action.setObjectName("primary")
    action.clicked.connect(lambda:callback())
    parent.addWidget(action)
    return action


def _list(name):
    w = QComboBox()
    w.setAccessibleName(name)
    w.setMinimumContentsLength(7)
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return w


def _individual(paths):
    rows, errors = [], []
    for path in paths[:samples.MAX_FILES]:
        try:
            rows.extend(samples.inspect(path))
        except (ValueError,OSError) as exc:
            errors.append(f"{Path(path).name}\n{exc}")
        if len(rows)>=samples.MAX_FILES:
            break
    return tuple(rows[:samples.MAX_FILES]),tuple(errors)


class VoicePreview(QFrame):
    def __init__(self, owner):
        super().__init__()
        prefs = getattr(owner,"prefs",None)
        self.settings = audio_preferences(prefs) if prefs is not None else AudioPreferences(35,"",False,1.)
        self.directory = prefs.value("engineSampleRoot","",type=str) if prefs is not None else ""
        self.decoder = (tuple(prefs.value(k,"",type=str) for k in ("engineDecoderPath","engineDecoderDigest"))
                        if prefs is not None else None)
        self.worker = self.voice = self.pinned = self.job = self.pool = None
        self.local = {}
        self.read = QTimer(self)
        self.read.setInterval(45)
        self.read.timeout.connect(self._receive)
        self.ticker = QTimer(self)
        self.ticker.setInterval(65)
        self.ticker.timeout.connect(self._tick)
        self.setObjectName("voicePreview")
        body = QVBoxLayout(self)
        body.setContentsMargins(M,S,M,S)
        body.setSpacing(S)
        self.compact = False
        self.subject = Caption("Local preview", "head")
        body.addWidget(self.subject)
        self.spec = InfoRows()
        body.addWidget(self.spec)
        self.expanded = False
        self.facts = ()
        self.scope = AudioScope(self,source="Local sample")
        body.addWidget(self.scope)
        row = _join(body)
        self.time = QLabel()
        self.bar = QProgressBar()
        self.bar.setFixedHeight(5)
        self.bar.setRange(0,1000)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("Playback progress")
        row.addWidget(self.bar,1)
        row.addWidget(self.time)
        row = _join(body)
        self.clip = _list("Local sound effect")
        row.addWidget(self.clip,1)
        self.browse = _button(row,"Open…",self.choose,"folder")
        self.browse.setToolTip("Associate your local samples with this profile for this comparison only.")
        self.layer = _list("Optional second layer")
        self.layer.setToolTip("Mix both clips from the start at equal gain. Game timing can differ.")
        body.addWidget(self.layer)
        self.transport = QWidget()
        controls = QVBoxLayout(self.transport)
        controls.setContentsMargins(0,0,0,0)
        controls.setSpacing(XS)
        body.addWidget(self.transport)
        row = _join(controls)
        self.play = _button(row,"Play",self.start,"play",True)
        self.pause = _button(row,"Pause",self.toggle_pause,"pause")
        self.halt = _button(row,"Stop",self.stop,"stop")
        self.loop = QCheckBox("Loop")
        self.loop.toggled.connect(self._settings)
        row.addWidget(self.loop)
        row = _join(controls)
        row.addWidget(QLabel("Volume"))
        self.volume = QSpinBox()
        self.volume.setRange(0,100)
        self.volume.setSuffix(" %")
        self.volume.setValue(self.settings.volume)
        row.addWidget(NumericField(self.volume,"Preview volume",reset=self.settings.volume),1)
        self.volume.valueChanged.connect(self._settings)
        row = _join(controls)
        self.pin = _button(row,"Pin A",self.remember,"compare")
        self.a = _button(row,"Play A",lambda:self.start(True))
        self.b = _button(row,"Play B",self.start)
        self.bookmark = InfoRows()
        body.addWidget(self.bookmark)
        self.notice = _note()
        body.addWidget(self.notice)
        body.addStretch()
        self.clip.currentIndexChanged.connect(self._choices)
        self.layer.currentIndexChanged.connect(self._changed)
        self.select(None)

    def set_compact(self, compact):
        if self.compact==compact:
            return False
        self.compact=compact
        self.layout().setSpacing(3 if compact else S)
        self.layout().setContentsMargins(*((S,XS,S,XS) if compact else (M,S,M,S)))
        self._display()
        self.scope.setMaximumHeight(100 if compact else 16777215)
        return True

    def _display(self):
        clip = self.clip.currentData()
        playing = bool(clip or self.pinned)
        self.subject.setVisible(not playing or not self.compact)
        self.spec.setVisible(bool(self.facts) and (self.expanded or not playing))
        for widget in (self.scope, self.bar, self.time, self.transport):
            widget.setVisible(playing)
        self.clip.setVisible(bool(clip))
        self.browse.setText("Open…" if clip else "Open local sample…")
        self.browse.setVisible(bool(self.voice))
        self.a.setVisible(bool(self.pinned))
        self.b.setVisible(bool(self.pinned))
        self.play.setVisible(not self.pinned)
        self.pin.setVisible(bool(clip or self.pinned))

    def select(self, row, facts=(), *, expanded=False):
        self.expanded = expanded
        name = row.profile.name if row else None
        self.facts = facts
        self.spec.set_rows(facts)
        self._display()
        self.subject.setText(name or "Local preview")
        self.subject.setToolTip("\n".join([name or "Local preview"]+[f"{k}  {v}" for k,v in facts]))
        if name == self.voice and name is not None:
            return
        self.voice = name
        self.browse.setEnabled(bool(name))
        self._discard()
        self._populate((), ())
        if name in self.local:
            self._populate(*self.local[name])
        elif name and self.directory:
            self._queue(samples.library, self.directory, name)

    def _discard(self):
        self.read.stop()
        if self.job is not None:
            self.job.cancel()
            self.job = None

    def _queue(self, action, *args):
        self._discard()
        self.stop()
        if self.pool is None:
            self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="Effect metadata")
        self.job = self.pool.submit(action,*args)
        self.notice.setText("Loading samples…")
        self.read.start()

    def _receive(self):
        if self.job is None or not self.job.done():
            return
        job, self.job = self.job, None
        self.read.stop()
        try:
            rows, errors = job.result()
        except (OSError,ValueError,RuntimeError) as exc:
            rows, errors = (), (str(exc),)
        if rows:
            if len(self.local)>=16:
                self.local.pop(next(iter(self.local)))
            self.local[self.voice] = rows,errors
        self._populate(rows, errors)

    def choose(self):
        self.stop()
        files,_ = QFileDialog.getOpenFileNames(self,"Choose local vehicle effects", "",
                          "Vehicle effects (*.wav *.xma *.opus *.ogg *.awc)")
        if files:
            self._queue(_individual,files)

    def _populate(self, rows, errors):
        with QSignalBlocker(self.clip):
            self.clip.clear()
            for i, clip in enumerate(rows):
                label = clip.title
                if clip.encoding.startswith("AWC"):
                    label = f"{clip.file.stem}  Track {i + 1}"
                elif sum(c.title == label for c in rows) > 1:
                    label = clip.file.name
                self.clip.addItem(label,clip)
                self.clip.setItemData(i, clip.title+"\n"+clip.encoding, Qt.ToolTipRole)
            if not rows:
                self.clip.addItem("No local clip")
            self.clip.setEnabled(bool(rows))
        self._choices()
        self.notice.setToolTip("\n".join(errors[:12]))
        if errors and not rows:
            self.notice.setText(errors[0])

    def _choices(self,*_):
        with QSignalBlocker(self.layer):
            self.layer.clear()
            self.layer.addItem("Single sample")
            for i in range(self.clip.count()):
                item = self.clip.itemData(i)
                if item and i!=self.clip.currentIndex():
                    self.layer.addItem("Mix with "+self.clip.itemText(i),item)
        self.layer.setVisible(self.layer.count()>1)
        self._changed()

    def _changed(self,*_):
        self.stop()
        self.scope.clear()
        self.scope.source.setText("Local sample")
        clip = self.clip.currentData()
        hint = clip.title+"\n"+clip.encoding if clip else ""
        if clip and clip.encoding == "AWC Opus":
            hint += "\nAssumes 312 samples of encoder delay. Use Ogg Opus or PCM WAV for precise starts."
        self.clip.setToolTip(hint)
        self.layer.setToolTip(self.layer.currentText()+"\nBoth samples start together at equal gain.")
        self.pin.setEnabled(bool(clip or self.pinned))
        self.play.setEnabled(bool(clip))
        self._bookmark()
        self._display()
        if clip and any(c.compressed for c in self.current()[1]) and not (self.decoder and all(self.decoder)):
            self.notice.setText("Choose FFmpeg in Audio settings to preview this sample.")
        elif clip:
            self.notice.setText("Local preview. The in-game mix may differ.")
        elif self.voice:
            self.notice.setText("This profile has no recording. You can still use it in game.")
        else:
            self.notice.setText("Select a sound to compare.")

    def current(self):
        clips = tuple(item for item in (self.clip.currentData(),self.layer.currentData()) if item)
        return (self.voice,clips) if self.voice and clips else None

    def _bookmark(self):
        self.a.setEnabled(bool(self.pinned))
        self.b.setEnabled(bool(self.pinned and self.current()))
        self.bookmark.setVisible(bool(self.pinned))
        if self.pinned:
            label, clips = self.pinned
            self.pin.setText("Clear A")
            self.pin.setToolTip("Clear the pinned sample and return to one player.")
            self.a.setToolTip("Play reference A\n" + "\n".join(c.title for c in clips))
            self.bookmark.set_rows([("A", label), ("B", self.voice if self.current() else "Choose a sample")])
        else:
            self.pin.setText("Pin A")
            self.pin.setToolTip("Keep this sample as A, then choose another profile or sample for B.")
            self.a.setToolTip("Pin a first sample to enable A/B playback")
        self.b.setToolTip("Play the current selection as B")

    def remember(self):
        if not self.stop():
            return
        self.pinned = None if self.pinned else self.current()
        self._changed()

    def _settings(self,*_):
        if self.worker:
            self.worker.gain=self.volume.value()/100.
            self.worker.loop=self.loop.isChecked()

    def _progress(self, position, frames):
        self.bar.setValue(round(1000*position/max(frames,1)))
        self.time.setText(f"{position/samples.RATE:.1f} / {frames/samples.RATE:.1f} s" if frames else "0.0 s")

    def start(self, reference=False):
        pair = self.pinned if reference else self.current()
        if not pair:
            return
        if not self.stop():
            self.notice.setText("Finishing the previous preview. Try again in a moment.")
            return
        name,clips = pair
        self.worker = samples.Playback(clips,gain=self.volume.value()/100.,loop=self.loop.isChecked(),
                                       device=self.settings.device,decoder=self.decoder)
        kind = "Layer mix" if len(clips)>1 else "AWC sample" if clips[0].encoding.startswith("AWC") else "Local clip"
        if self.pinned:
            kind = ("A   " if reference else "B   ") + name
        self.scope.attach(self.worker.levels,source=kind)
        self.notice.setText("Local preview. The in-game mix may differ.")
        self.notice.setToolTip(name+"\n"+"\n".join(c.title for c in clips))
        self.pause.setEnabled(True)
        self.halt.setEnabled(True)
        self.worker.start()
        self.ticker.start()

    def toggle_pause(self):
        if self.worker:
            self.worker.paused = not self.worker.paused
            self.pause.setText("Resume" if self.worker.paused else "Pause")
            self.pause.setIcon(icon("play" if self.worker.paused else "pause",size=16))

    def _tick(self):
        if not self.worker:
            self.ticker.stop()
            return
        self._progress(self.worker.position,self.worker.frames)
        if not self.worker.thread.is_alive():
            last = self.worker
            self.stop()
            if last.error:
                self.notice.setText(last.error)
            elif last.levels.status == "ended":
                self._progress(last.frames,last.frames)

    def stop(self):
        self.ticker.stop()
        if self.worker:
            self.worker.close()
            self.scope.stop()
            if self.worker.thread.is_alive():
                self.ticker.start()
                return False
            self.worker=None
        self.pause.setText("Pause")
        self.pause.setIcon(icon("pause",size=16))
        self.pause.setEnabled(False)
        self.halt.setEnabled(False)
        self._progress(0,0)
        return True

    def shutdown(self):
        self._discard()
        self.stop()
        if self.pool is not None:
            self.pool.shutdown(wait=False,cancel_futures=True)
            self.pool=None

    def hideEvent(self,event):
        self.stop()
        super().hideEvent(event)
