"""One source-livery choice shared by the Paint and Liveries views in Materials."""
from PIL import Image
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QFormLayout, QPushButton

from activity import CancelledError
from design import COLORS
from material_controls import label, menu
from material_textures import ERRORS, image_request, inspect_texture, qimage
from source_livery import selected, variants


def _old_overlay(doc, project):
    """Offer a non-destructive refresh only for evidence of a lost second paint sampler."""
    if not project.get("gta5"):
        return False
    from gta5_convert import sampler_key
    for m in doc.get("materials", ()):
        meta = m.get("extras")
        if not isinstance(meta, dict) or not str(meta.get("sourceShader", "")).startswith("vehicle_paint"):
            continue
        samplers = meta.get("samplers")
        if isinstance(samplers, dict) and any(value and key.startswith("hash_") and sampler_key(key) == "diffusesampler2"
                                              for key, value in samplers.items()):
            return True
    return False


class LiveryControls:
    def __init__(self, editor, body):
        self.editor = editor
        self.forms = [editor.host.paint_form, QFormLayout()]
        body.addLayout(self.forms[1])
        self.graphic = QPushButton()
        self.graphic.setAccessibleName("Selected source graphic")
        self.graphic.setToolTip("View the full-size design and its color channels.")
        self.graphic.setIconSize(QSize(180, 180))
        self.graphic.clicked.connect(self.inspect)
        self.summary = label()
        self.detail_hint = label(style="warning")
        self.help = label()
        for widget in (self.graphic, self.summary, self.detail_hint, self.help):
            body.addWidget(widget)
        self.menus = []
        for form in self.forms:
            combo = menu("Imported livery for the whole vehicle")
            combo.setIconSize(QSize(44, 24))
            form.addRow("Livery", combo)
            form.setRowVisible(combo, False)
            combo.activated.connect(self.choose)
            self.menus.append(combo)
        editor.host.livery_choice = self.menus[0]
        self.hint = label(style="warning")
        self.forms[0].addRow(self.hint)
        self.hint.hide()
        self.timer = QTimer(self.menus[0])
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.complete)
        self.future = None
        self.options = []

    def open(self, doc, project, data):
        self.timer.stop()
        if self.future:
            self.future.cancel()
            self.future = None
        self.options = variants(doc)
        self.graphic.setIcon(QIcon())
        self.graphic.hide()
        self.description = {}
        self.summary.setText("No separate liveries found.")
        self.summary.setToolTip("")
        self.help.setText("Check Textures for graphics built into the paint.")
        for form, combo in zip(self.forms, self.menus):
            combo.clear()
            form.setRowVisible(combo, bool(self.options))
        meta = doc.get("extras")
        warnings = meta.get("liveryWarnings") if isinstance(meta, dict) else None
        hint = ""
        if isinstance(warnings, list) and warnings:
            hint = str(warnings[0])[:200]
            if len(warnings) > 1:
                hint += f" (+{len(warnings)-1} more)"
        elif not self.options and _old_overlay(doc, project):
            hint = ("The second paint map has no usable livery. "
                    "Choose File > Refresh GTA V textures with the original archive to create a copy.")
        details = "\n".join(map(str, warnings)) if isinstance(warnings, list) and warnings else hint
        self.hint.setToolTip(details)
        self.detail_hint.setToolTip(details)
        self.hint.setText(hint)
        self.detail_hint.setText(hint)
        self.detail_hint.setVisible(bool(hint))
        self.forms[0].setRowVisible(self.hint, bool(hint))
        self.pending = {}
        self.input = None
        if not self.options:
            return
        for combo in self.menus:
            combo.addItem("Automatic", None)
            combo.addItem("No livery", 0)
            combo.setItemData(0, "Follow the selected paint variant.", Qt.ToolTipRole)
            combo.setItemData(1, "Hide the livery and keep separate decals.", Qt.ToolTipRole)
            for number, item in enumerate(self.options, 1):
                name = item["name"]
                caption = name if name.startswith((f"#{number} ", f"{number}. ")) else f"{number}. {name}"
                combo.addItem(caption, number)
                combo.setItemData(number + 1, f"{name}\nUV set {item['texCoord']}", Qt.ToolTipRole)
            # Long kit labels can share the same prefix; only the popup expands.
            metrics = combo.fontMetrics()
            width = max(metrics.horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            combo.view().setMinimumWidth(min(460, width + combo.iconSize().width() + 32))
        cfg = project["config"]
        self.sync(cfg)
        # One job at a time on the existing texture worker. A project change
        # drops queued work and prevents stale icons from crossing projects.
        current = self.displayed = selected(doc, cfg)
        for number in dict.fromkeys([current, *range(1, len(self.options) + 1)]):
            if number:
                self.pending.setdefault(self.options[number - 1]["index"], []).append(number + 1)
        self.input = self.editor.source, doc, data
        self._next()

    def _next(self):
        if not self.pending:
            self.input = self.future = None
            self.timer.stop()
            return
        index = next(iter(self.pending))
        self.indices = self.pending.pop(index)
        self.future = image_request(*self.input, index)
        self.timer.start()

    def complete(self):
        if not self.future or not self.future.done():
            return
        try:
            image, description = self.future.result()
            for index in self.indices:
                self.description[index] = description
            # A neutral backing keeps dark and light marks legible over transparent
            # areas of the tiny thumbnail. The actual texture retains its alpha.
            sample = Image.new("RGBA", image.size, COLORS["dim"])
            sample.alpha_composite(image)
            pix = QPixmap.fromImage(qimage(sample))
            # Reuse the bounded (180 px) texture preview for the inspector and both menus.
            icon = QIcon(pix)
            for combo in self.menus:
                for index in self.indices:
                    combo.setItemIcon(index, icon)
                combo.setItemIcon(0, combo.itemIcon(self.auto + 1))
        except ERRORS:
            for combo in self.menus:
                for index in self.indices:
                    self.description[index] = "Source thumbnail unavailable."
                    combo.setItemData(index, "Source thumbnail unavailable", Qt.ToolTipRole)
        self.preview()
        self._next()

    def preview(self):
        combo = self.menus[1]
        number = self.auto if combo.currentIndex() == 0 else combo.currentData()
        self.graphic.hide()
        if self.editor.comparing:
            self.help.setText("Select Edited to change the livery.")
        elif combo.currentIndex() == 0:
            self.help.setText("Follows the selected paint variant.")
        else:
            self.help.setText("Compile to update the design in game." if number else "Separate decals stay visible.")
        if not number:
            self.summary.setText("No livery selected.")
            self.summary.setToolTip("")
            return
        entry = self.options[number - 1]
        icon = combo.itemIcon(number + 1)
        if not icon.isNull():
            self.graphic.setIcon(icon)
            self.graphic.show()
        source = f"{entry['name']}\nUV set {entry['texCoord']}"
        self.summary.setToolTip(source)
        note = self.description.get(number + 1)
        if not note:
            note = "Loading…" if self.future else "Source thumbnail unavailable."
        self.summary.setText(f"{entry['name']}\n{note}" if combo.currentIndex() == 0 else note)

    def inspect(self):
        combo = self.menus[1]
        number = self.auto if combo.currentIndex() == 0 else combo.currentData()
        if not number or not self.editor.ready():
            return
        entry = self.options[number - 1]
        try:
            inspect_texture(self.editor, self.graphic, entry["index"],
                            f"{entry['name']}\nUV set {entry['texCoord']}\nAlpha shows design coverage.")
        except CancelledError:
            pass
        except ERRORS as exc:
            self.summary.setText(str(exc))

    def sync(self, cfg):
        if not self.options:
            return
        e = self.editor
        cfg = {} if e.comparing else cfg
        self.auto = selected(e.original, {"paint_channels": cfg.get("paint_channels", {})})
        active = cfg.get("livery")
        for combo in self.menus:
            combo.setEnabled(not e.comparing)
            combo.setItemText(0, f"Auto ({self.auto} of {len(self.options)})" if self.auto else "Auto (base paint)")
            combo.setItemIcon(0, combo.itemIcon(self.auto + 1))
            combo.setCurrentIndex(0 if active is None else active + 1)
            combo.setToolTip("Select Edited to change the livery." if e.comparing else
                             "Applies to the whole vehicle. Auto follows the paint variant. "
                             "Selecting No livery keeps separate decals.")

        self.preview()

    def choose(self, index):
        e = self.editor
        if not e.ready() or e.comparing or not 0 <= index < self.menus[0].count():
            return
        from material_editor import state
        e.finish()
        values = state(e.cfg)
        if index:
            values["livery"] = self.menus[0].itemData(index)
        else:
            values.pop("livery", None)
        e.commit(values)
        self.sync(e.cfg)
