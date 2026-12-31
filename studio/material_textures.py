"""Inspect imported samplers and replace individual bindings without writing source images."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QGridLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from activity import CancelledError, read_task
from design import COLORS, S, XS
from editor_widgets import SectionTabs
from material_slots import SLOTS, catalog, references
from glb_geometry import entry, read_limited
from material_sources import image_bytes, MAX_TEXTURE_BYTES
from material_controls import compact, describe_choice, label, line, menu, revert


ERRORS = (OSError, ValueError, IndexError, KeyError, TypeError, Image.DecompressionBombError)
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="material-thumbnail")


def imported_texture(path):
    # Read a local image only on explicit user action. The existing texture
    # resolver enforces the same encoding and dimension caps as the compiler.
    path = Path(path)
    blob = read_limited(path, MAX_TEXTURE_BYTES, "Selected texture")
    doc = {"bufferViews": [{"buffer": 0, "byteLength": len(blob)}]}
    payload, ext = image_bytes(path, doc, blob, {"bufferView": 0})
    if ext not in ("png", "jpg"):
        raise ValueError("Choose a PNG or JPEG texture.")
    with Image.open(BytesIO(payload)) as pixels:
        pixels.verify()
    subtype = "png" if ext == "png" else "jpeg"
    return f"data:image/{subtype};base64," + b64encode(payload).decode("ascii")


def image_name(doc, index):
    try:
        tex = entry(doc["textures"], index)
        im = entry(doc["images"], tex["source"])
        from source_livery import PrintImage
        if isinstance(im, PrintImage):
            return "Generated print"
        path = im.get("uri", "")
        if path.startswith("data:"):
            path = ""
        name = tex.get("name") or im.get("name") or path
        return Path(str(name)).name or f"Embedded texture {index}"
    except ERRORS:
        return "Missing image"


def load_image(source, doc, blob, index, thumb=False):
    texture = entry(doc["textures"], index)
    image = entry(doc["images"], texture["source"])
    from source_livery import PrintImage, render
    if isinstance(image, PrintImage):
        # Only the compiler's own print recipe can take this path.
        pixels = render(source, doc, blob, image, 180 if thumb else 2048)
        size = "Generated preview" if thumb else f"Generated RGB preview\n{pixels.width} × {pixels.height}"
        return pixels.convert("RGBA"), size
    payload, ext = image_bytes(source, doc, blob, image)
    if ext == "ktx2":
        raise ValueError("KTX2 inspection is unavailable. Use PNG or JPEG for a replacement.")
    with Image.open(BytesIO(payload)) as pixels:
        description = f"{pixels.width} × {pixels.height}    {pixels.format} {pixels.mode}"
        if thumb:
            pixels.thumbnail((180, 180), Image.Resampling.LANCZOS)
        return pixels.convert("RGBA"), description


def image_request(source, doc, blob, index):
    # Both the texture panel and livery chooser share one bounded thumbnail worker.
    return _POOL.submit(load_image, source, dict(doc), blob, index, True)


def qimage(pixels, channel="RGBA"):
    if channel == "RGB":
        data = pixels.convert("RGB").tobytes()
        return QImage(data, pixels.width, pixels.height, pixels.width * 3, QImage.Format_RGB888).copy()
    if channel != "RGBA":
        data = pixels.getchannel(channel).tobytes()
        return QImage(data, pixels.width, pixels.height, pixels.width, QImage.Format_Grayscale8).copy()
    data = pixels.tobytes()
    return QImage(data, pixels.width, pixels.height, pixels.width * 4, QImage.Format_RGBA8888).copy()


class ImageSurface(QLabel):
    """The backing shows transparency without modifying a source or preview pixel."""
    def __init__(self):
        super().__init__()
        tile = QPixmap(16, 16)
        tile.fill(QColor(COLORS["raised"]))
        with QPainter(tile) as painter:
            for n in (0, 8):
                painter.fillRect(n, n, 8, 8, QColor(COLORS["border"]))
        self.checker = QBrush(tile)
        self.setAccessibleName("Texture pixels")

    def paintEvent(self, event):
        if self.pixmap() and not self.pixmap().isNull():
            with QPainter(self) as painter:
                painter.fillRect(event.rect(), self.checker)
        super().paintEvent(event)


class TextureArea(QScrollArea):
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Only the scroll area's viewport knows its final size after the
        # metadata text wraps and the scroll bars have appeared or gone.
        self.resized.emit()


class Inspector(QDialog):
    def __init__(self, owner, pixels, title, description, channel="RGBA"):
        super().__init__(owner)
        self.setWindowTitle(title)
        self.resize(820, 650)
        self.pixels = pixels
        box = QVBoxLayout(self)
        box.addWidget(label(description))
        bar = line(box)
        self.channel = menu("Inspect channel")
        self.channel.addItems(["RGBA", "RGB", "R", "G", "B", "A"])
        self.channel.setCurrentText(channel)
        for i, tip in enumerate(("Original color and coverage", "Color without alpha",
                                 "Red", "Green", "Blue", "Alpha coverage")):
            self.channel.setItemData(i, tip, Qt.ToolTipRole)
        self.tabs = SectionTabs(self.channel, per_row=6)
        self.fit = QCheckBox("Fit to window")
        self.fit.setChecked(True)
        self.fit.setToolTip("Turn off to inspect pixels at 1:1 scale.")
        bar.addWidget(self.tabs, 1)
        bar.addWidget(self.fit)
        self.surface = ImageSurface()
        self.area = TextureArea()
        self.area.setAlignment(Qt.AlignCenter)
        self.area.setWidget(self.surface)
        box.addWidget(self.area, 1)
        self.channel.currentTextChanged.connect(self.redraw)
        self.fit.toggled.connect(self.resize_image)
        self.redraw()
        self.area.resized.connect(self.resize_image)

    def redraw(self):
        self.pixmap = QPixmap.fromImage(qimage(self.pixels, self.channel.currentText()))
        self.resize_image()

    def resize_image(self):
        pm = self.pixmap
        if self.fit.isChecked():
            size = self.area.viewport().size()
            if size.isEmpty():
                return
            pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.surface.setPixmap(pm)
        self.surface.resize(pm.size())


def inspect_texture(editor, owner, index, info, channel="RGBA"):
    """Share the exact same guarded image reader for materials and printed layers."""
    doc = dict(editor.host.doc)
    pixels, description = read_task(editor.host, "Opening image…",
        lambda: load_image(editor.source, doc, editor.host.data, index))
    dialog = Inspector(owner, pixels, image_name(doc, index), description + "\n" + info, channel)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


class TexturePreview(QPushButton):
    dropped = Signal(str)

    def __init__(self):
        super().__init__("Drop a PNG or JPEG")
        self.setAcceptDrops(True)
        self.setAccessibleName("Texture preview. Drop a PNG or JPEG, or click to inspect.")
        self.setToolTip("Drop a PNG or JPEG. Click the thumbnail to inspect channels.")
        self.setIconSize(QSize(88, 82))
        self.setStyleSheet("QPushButton { min-height: 88px; max-height: 88px; padding: 2px; }")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    @staticmethod
    def local_file(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            if Path(path).suffix.lower() in (".png", ".jpg", ".jpeg"):
                return path

    def dragEnterEvent(self, event):
        if self.local_file(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        path = self.local_file(event)
        if path:
            event.setDropAction(Qt.CopyAction)
            event.accept()
            self.dropped.emit(path)


class SlotButton(QPushButton):
    """A keyboard-focusable thumbnail. The secondary line names the actual source."""
    def __init__(self, slot):
        super().__init__()
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setStyleSheet("QPushButton { min-height: 46px; max-height: 46px; padding: 0px; }")
        layout = QGridLayout(self)
        layout.setContentsMargins(XS, XS, XS, XS)
        layout.setHorizontalSpacing(S)
        layout.setVerticalSpacing(0)
        self.picture = ImageSurface()
        self.picture.setText("+")
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setFixedSize(38, 38)
        self.caption = QLabel(slot.title)
        self.status = QLabel()
        self.status.setObjectName("muted")
        for label in (self.picture, self.caption, self.status):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.picture, 0, 0, 2, 1)
        layout.addWidget(self.caption, 0, 1)
        layout.addWidget(self.status, 1, 1)
        layout.setColumnStretch(1, 1)
        self.slot = slot
        self.describe(slot.origin)
        if slot.image is not None:
            self.picture.setText("…")
        elif slot.origin not in ("Unassigned", "Removed"):
            self.picture.setText("!")

    def describe(self, text):
        self.status.setText(text)
        alert = text in ("Missing", "Ambiguous", "Unavailable", "Fallback")
        style = "color:" + COLORS["issue"] if alert else ""
        if self.status.styleSheet() != style:
            self.status.setStyleSheet(style)
        self.setAccessibleName(f"{self.slot.title}, {text}")
        self.setToolTip(self.accessibleName() + "\n" + self.slot.details)

    def update_image(self, pixels, description):
        self.describe(self.slot.origin)
        if pixels is None:
            self.picture.setText("!")
            self.describe("Missing" if description.startswith("Missing") else "Unavailable")
        else:
            pm = QPixmap.fromImage(qimage(pixels, self.slot.channel))
            self.picture.setPixmap(pm.scaled(self.picture.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.setToolTip(self.toolTip() + "\n" + description)


class TexturePanel(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.timer = QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.complete)
        self.future = None
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(S)
        # Keep one selector for keyboard navigation, shortcuts and existing API.
        self.slot = menu("Texture channel")
        self.slot.setParent(self)
        self.slot.hide()
        self.grid = QGridLayout()
        self.grid.setSpacing(XS)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        box.addLayout(self.grid)
        self.cards = {}
        row = line(box)
        self.preview = TexturePreview()
        self.preview.setFixedSize(98, 94)
        row.addWidget(self.preview, 0, Qt.AlignTop)
        details = QVBoxLayout()
        details.setSpacing(XS)
        row.addLayout(details, 1)
        self.heading = label("", "eyebrow")
        self.caption = label()
        self.info = label()
        details.addWidget(self.heading)
        details.addWidget(self.caption)
        details.addWidget(self.info)
        details.addStretch()
        self.note = label(style="warning")
        box.addWidget(self.note)
        self.owner_link = QPushButton()
        self.owner_link.clicked.connect(self.open_owner)
        box.addWidget(self.owner_link)
        self.assign = menu("Reassign an existing texture", searchable=True)
        box.addWidget(self.assign)
        row = line(box)
        self.replace = compact(QPushButton("Replace…"), "Replace the selected texture with a local PNG or JPEG")
        self.remove = compact(QPushButton("Remove"), "Remove this map from the material. The source remains available.")
        self.restore = revert("imported texture")
        row.addWidget(self.replace, 1)
        row.addWidget(self.remove, 1)
        row.addWidget(self.restore)
        self.slot.activated.connect(self.select)
        self.assign.activated.connect(self.reassign)
        self.restore.clicked.connect(lambda: self.write(restore=True))
        self.remove.clicked.connect(lambda: self.write())
        self.replace.clicked.connect(self.choose)
        self.preview.dropped.connect(self.load_file)
        self.preview.clicked.connect(self.inspect)
        self.clear()

    def clear(self):
        self.stop()
        self.owner = self.index = None
        self.images = {}
        self.snapshot = {}
        self._listed = (None, None)
        self._cards(())
        self.preview.setIcon(QIcon())
        self.caption.clear()
        self.assign.clear()

    def stop(self):
        self.timer.stop()
        if self.future:
            self.future.cancel()
        self.future = None
        self.pending = []

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.select()

    def setup(self):
        if self.isVisible():
            self.select()

    def open_owner(self):
        self.activate(self.cards[self.slot.currentData()].slot.owner)

    def activate(self, key):
        self.slot.setCurrentIndex(self.slot.findData(key))
        self.select()

    def _cards(self, slots):
        if list(slots) == [card.slot for card in self.cards.values()]:
            return
        for card in self.cards.values():
            self.grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards = {}
        with QSignalBlocker(self.slot):
            self.slot.clear()
            for i, slot in enumerate(slots):
                self.slot.addItem(slot.title, slot.key)
                card = self.cards[slot.key] = SlotButton(slot)
                card.clicked.connect(lambda _, key=slot.key: self.activate(key))
                self.grid.addWidget(card, i // 2, i % 2, 1, 2 if i == len(slots) - 1 and not i % 2 else 1)

    def select(self, *_):
        e = self.editor
        if not e.ready():
            return
        slots = catalog(e.material(), {} if e.comparing else e.edit(), e.row()["role"])
        previous = self.slot.currentData()
        owner = id(e.original), e.index
        doc = e.host.doc
        # A manual replacement can reuse a numeric index. Keep only the same
        # immutable image object on the same material, never stale decoded bytes.
        snapshot = {}
        for slot in slots:
            if slot.image is not None:
                try:
                    tex = entry(doc["textures"], slot.image)
                    snapshot[slot.image] = entry(doc["images"], tex["source"])
                except ERRORS:
                    pass
        # A click on a second pack channel can arrive before its first
        # channel finishes. Keep that decode only for an identical input.
        requested = next((s.image for s in slots if s.key == previous), None)
        running = (self.future is not None and owner == self.owner and self.loading == requested
                   and self.loading in snapshot
                   and self.snapshot.get(self.loading) is snapshot[self.loading])
        if not running:
            self.stop()
        if self.owner != owner:
            self.images.clear()
            self.owner = owner
            previous = next((s.key for s in slots if s.image is not None and s.editable), None)
            if previous is None and "_liveryPaint" in e.material():
                previous = "print"
        self.images = {i: value for i, value in self.images.items() if value[0] is not None and i in snapshot
                       and self.snapshot.get(i) is snapshot[i]}
        self.snapshot = snapshot
        self._cards(slots)
        self.slot.setCurrentIndex(max(0, self.slot.findData(previous)))
        key = self.slot.currentData()
        active = self.cards[key].slot
        self.index = active.image
        for card in self.cards.values():
            card.setChecked(card.slot.key == key)
            if card.slot.image in self.images:
                card.update_image(*self.images[card.slot.image])
            elif card.slot.image is not None:
                card.picture.setText("…")
        self.owner_link.setVisible(active.owner is not None)
        if active.owner:
            self.owner_link.setText("Edit shared map")
            self.owner_link.setToolTip("The two channels share a single source image. Replacing it changes both.")
        for action in (self.replace, self.remove, self.restore, self.assign):
            action.setVisible(active.editable)
        self.remove.setEnabled(active.editable and self.index is not None)
        self.restore.setEnabled(active.editable and key in e.edit().get("textures", {}))
        self.preview.setAcceptDrops(active.editable)
        if self.index is None:
            hint = "Choose or drop a PNG or JPEG." if active.editable else "No image to inspect."
        else:
            hint = "Click to inspect channels." + (
                " Drop a PNG or JPEG to replace this map." if active.editable else " Read-only image.")
        self.preview.setToolTip(hint)
        self.preview.setAccessibleName(active.title + ". " + hint)
        self.replace.setText("Replace…" if self.index is not None else "Choose file…")
        self.replace.setToolTip("Choose a local PNG or JPEG for this map.")
        uv = active.uv.partition(" · ")[0]
        self.info.setText("\n".join(filter(None, (uv, active.usage))))
        self.info.setVisible(bool(self.info.text()))
        note = {"Missing": "Restore the source or choose a replacement." if active.editable
                else "Restore the original file and reimport.",
                "Ambiguous": "Check the original files before choosing a texture.",
                "Fallback": "Restore the source to use the original texture."}.get(active.origin, "")
        if any(s.owner == key for s in slots):
            note = "Replacing this map changes all packed channels." + ("\n" + note if note else "")
        for field in (self.heading, self.caption, self.info, self.note):
            field.setToolTip(active.details)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.heading.setText(active.title)
        self.preview.setIcon(QIcon())
        self.preview.setEnabled(self.index is not None or active.editable)
        self._assignments(doc)
        if self.index is None:
            self.preview.setText("Drop image" if active.editable else "No image")
            status = {"Missing": "Source image missing", "Ambiguous": "Multiple matches",
                      "Fallback": "Using a substitute", "Removed": "Map removed"}
            self.caption.setText(status.get(active.origin, "No map assigned" if active.editable
                                            else "Source image unavailable"))
        else:
            self.preview.setText("Loading…")
            users = sum(self.index in references(material).values() for material in doc["materials"])
            self._caption = "" if active.origin == "Generated" else image_name(doc, self.index)
            if users > 1:
                self._caption = "\n".join(filter(None, (self._caption, f"Used by {users} materials")))
            self.caption.setText(self._caption)
            if self.index in self.images:
                self._preview(active)
        # Always queue the active map first. Shared channels reuse one RGBA decode.
        order = dict.fromkeys([self.index, *(s.image for s in slots)])
        self.pending = [i for i in order if i is not None and i not in self.images
                        and not (running and i == self.loading)]
        if not running:
            self._next()

    def _assignments(self, doc):
        with QSignalBlocker(self.assign):
            if self._listed[0] is doc.get("textures") and self._listed[1] is doc.get("images") and self.assign.count():
                self.assign.setCurrentIndex(max(0, self.assign.findData(self.index)))
                return
            self._listed = doc.get("textures"), doc.get("images")
            self.assign.clear()
            self.assign.addItem("Assign existing texture…", None)
            describe_choice(self.assign, 0, self.assign.itemText(0), "Select a texture from this vehicle.")
            from source_livery import PrintImage
            names = set()
            for i, tex in enumerate(doc.get("textures", ())):
                source = tex.get("source")
                if (type(source) is int and 0 <= source < len(doc.get("images", ()))
                        and isinstance(doc["images"][source], PrintImage)):
                    continue
                name = image_name(doc, i)
                display = f"{name} ({i})" if name in names else name
                names.add(name)
                self.assign.addItem(display, i)
                describe_choice(self.assign, self.assign.count()-1, display, f"{i}   {name}")
            self.assign.setCurrentIndex(max(0, self.assign.findData(self.index)))

    def _next(self):
        if self.pending:
            e = self.editor
            self.loading = self.pending.pop(0)
            self.future = image_request(e.source, e.host.doc, e.host.data, self.loading)
            self.timer.start()
        else:
            self.timer.stop()
            self.future = None

    def _preview(self, slot):
        pixels, description = self.images[slot.image]
        self.preview.setText("")
        if pixels is not None:
            self.preview.setIcon(QIcon(QPixmap.fromImage(qimage(pixels, slot.channel))))
        else:
            self.preview.setText("Unavailable")
        self.caption.setText("\n".join(filter(None, (self._caption, description))))

    def complete(self):
        if not self.future or not self.future.done():
            return
        try:
            self.images[self.loading] = self.future.result()
        except FileNotFoundError:
            self.images[self.loading] = (None, "Missing source file. Restore it or choose a replacement.")
        except ERRORS as exc:
            self.images[self.loading] = (None, str(exc))
        for card in self.cards.values():
            if card.slot.image == self.loading:
                card.update_image(*self.images[self.loading])
                if card.isChecked():
                    self._preview(card.slot)
        self._next()

    def write(self, *, value=None, restore=False):
        card = self.cards.get(self.slot.currentData())
        if card is not None and card.slot.editable:
            self.editor.texture(card.slot.key, value, restore=restore)

    def reassign(self, i):
        index = self.assign.itemData(i)
        if index is None or index == self.index:
            self.select()
            return
        e = self.editor
        # A generated binding has no source texture index on a fresh open.
        if index >= len(e.original.get("textures", ())):
            ref = e.host.doc["textures"][index]["source"]
            index = e.host.doc["images"][ref].get("uri")
            if not index or not index.startswith("data:"):
                self.caption.setText("Choose a source image or replace the texture.")
                return
        self.write(value=index)

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose texture", "", "Texture images (*.png *.jpg *.jpeg)")
        if path:
            self.load_file(path)

    def load_file(self, path):
        editor = self.editor
        owner, material, key = editor.original, editor.index, self.slot.currentData()
        try:
            image = read_task(editor.host, "Reading texture…", lambda: imported_texture(path))
            if (owner is not editor.original or editor.index != material or key != self.slot.currentData()
                    or editor.comparing or editor.scope.currentIndex() != 0):
                self.caption.setText("Selection changed. Choose the texture for the current material.")
                return
            self.write(value=image)
        except CancelledError:
            pass
        except ERRORS as exc:
            self.caption.setText(str(exc))

    def inspect(self):
        slot = self.cards[self.slot.currentData()].slot
        if self.index is None:
            if slot.editable:
                self.choose()
            return
        try:
            inspect_texture(self.editor, self, self.index, slot.title + "\n" + slot.details, slot.channel)
        except CancelledError:
            pass
        except ERRORS as exc:
            self.caption.setText(str(exc))
