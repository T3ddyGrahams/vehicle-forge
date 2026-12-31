"""Non-destructive material inspector. Project edits and viewport share the compiler's overlay."""
from collections import Counter
from copy import deepcopy
from functools import partial
from pathlib import Path
import hashlib
import json

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFormLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from automotive import ROLES, plan
from design import S, XS, disclosure
from editor_widgets import SectionTabs
from material_controls import (Choice, Colour, Numeric, SurfaceWidth, Vector, compact,
                               describe_choice, label, line, menu, revert)
from material_edits import PAINT_FINISHES, PRESETS, apply, preview_only
from gta5_paint import paint_variations
from livery_controls import LiveryControls
from material_textures import TexturePanel, references
from native_materials import srgb


KEYS = ("material_edits", "material_overrides", "material_copies", "paint_channels", "body_paint", "livery")
UV = ("uvScale", "uvOffset")
NAMES = {"metallic_paint": "Metallic paint", "paint": "Vehicle paint", "carbon": "Carbon fibre",
         "metal": "Metal and rims", "light": "Lights", "rubber": "Rubber and tires",
         "glass": "Glass", "matte": "Matte", "gloss": "Gloss"}
TEMPLATES = {"glass": "fa9cc069", "light": "5a693bbe"}
TIPS = {
    "roughnessFactor": "More roughness makes highlights softer. Switch to gloss for the opposite scale.",
    "specularFactor": "Adjust how bright reflected highlights appear.",
    "metallicFactor": "Low values suit plastic and fabric. High values suit bare metal.",
    "reflectionFactor": "Adjust the strength of reflections on the paint.",
    "clearcoatFactor": "Add a clear outer layer to the finish.",
    "clearcoatRoughnessFactor": "Soften highlights on the clear outer layer.",
    "fresnelFactor": "Adjust reflections at shallow viewing angles.",
    "normalScale": "Adjust the depth of small surface details.",
    "occlusionStrength": "Adjust shading in creases and corners.",
    "paint": "Changes every surface using this paint channel.",
    "baseColorFactor": "Adjust this material's color and transparency.",
}


def title(role):
    return NAMES.get(role, role.replace("_", " ").capitalize())


def describe_materials(combo, rows, materials):
    """Replace generated shader/sampler pairs in the display only. Keep authored names."""
    captions = []
    for row, material in zip(rows, materials):
        extra = material.get("extras")
        shader = extra.get("sourceShader") if isinstance(extra, dict) else None
        name = row["name"].strip()
        generated = (isinstance(shader, str) and shader and "sourceShaderIndex" in extra
                     and (name == shader or name.startswith(shader + " ")))
        captions.append(title(row["role"]) if generated or not name else name)
    totals, seen = Counter(captions), Counter()
    with QSignalBlocker(combo):
        for i, caption in enumerate(captions):
            seen[caption] += 1
            display = caption if totals[caption] == 1 else f"{caption} {seen[caption]}"
            describe_choice(combo, i, display, f"{i}   {rows[i]['name']}")


def state(cfg):
    # URI values are immutable strings. No image bytes are cloned between undo entries.
    return {key: deepcopy(cfg[key]) for key in KEYS if key in cfg}


def texture_changes(previous, current):
    if previous.get("livery") != current.get("livery"):
        return True
    a = previous.get("material_edits", {})
    b = current.get("material_edits", {})
    keys = (*UV, "textures")
    for i in a.keys() | b.keys():
        if any(a.get(i, {}).get(k) != b.get(i, {}).get(k) for k in keys):
            return True
    return False


def patch(cfg, i):
    return cfg.setdefault("material_edits", {}).setdefault(str(i), {})


def trim(cfg):
    for edit in cfg.get("material_edits", {}).values():
        if not edit.get("textures"):
            edit.pop("textures", None)
    if "material_edits" in cfg:
        cfg["material_edits"] = {k: v for k, v in cfg["material_edits"].items() if v}
    for key in ("material_edits", "paint_channels", "material_copies", "body_paint"):
        if not cfg.get(key):
            cfg.pop(key, None)


def paint_channel(material):
    extra = material.get("extras")
    paint = extra.get("resolvedPaint") if isinstance(extra, dict) else None
    return str(paint["channel"]) if isinstance(paint, dict) and "channel" in paint else None


def properties(material, row, edit):
    from preview_renderer import appearance, glass_preview
    metallic, roughness, clearcoat = appearance(row, edit)
    ext = material.get("extensions", {})
    coat = ext.get("KHR_materials_clearcoat", {})
    spec = ext.get("KHR_materials_specular", {})
    normal = material.get("normalTexture", {})
    props = dict(baseColorFactor=material.get("_liveryPaint", row["linear"]), metallicFactor=metallic, roughnessFactor=roughness,
                 specularFactor=row["specular"], specularColorFactor=spec.get("specularColorFactor", [1]*3),
                 clearcoatFactor=clearcoat, clearcoatRoughnessFactor=coat.get("clearcoatRoughnessFactor", .16),
                 normalScale=material.get("_gtaSurface", {}).get("bumpiness", normal.get("scale", 1)),
                 occlusionStrength=material.get("occlusionTexture", {}).get("strength", 1),
                 emissiveFactor=material.get("emissiveFactor", [0]*3),
                 emissiveStrength=ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1),
                 alphaMode=material.get("alphaMode", "OPAQUE"), alphaCutoff=material.get("alphaCutoff", .5),
                 doubleSided=material.get("doubleSided", False))
    if finish := row.get("paintFinish"):
        props.update(paintFinish=finish["mode"], reflectionFactor=finish["reflectionFactor"],
                     fresnelFactor=finish["fresnelFactor"],
                     clearcoatRoughnessFactor=finish["clearcoatRoughnessFactor"] if finish["mapped"]
                     else props["clearcoatRoughnessFactor"])
    if props["alphaMode"] == "OPAQUE" and glass_preview(row,material,edit):
        props["alphaMode"] = "BLEND"
    pbr = material.get("pbrMetallicRoughness", {})
    ref = next((ref for group in (pbr, material, *ext.values()) if isinstance(group, dict)
                for key, ref in group.items() if key.endswith("Texture") and isinstance(ref, dict)),
               material.get("_gtaSurface", {}).get("map", {}))
    transform = ref.get("extensions", {}).get("KHR_texture_transform", {})
    props.update(uvScale=transform.get("scale", [1, 1]), uvOffset=transform.get("offset", [0, 0]))
    return props


def compiled_report(path, cfg, rows):
    """Report only the selected build's readback, never infer an actual shader from its role."""
    path = Path(path)
    build = path.parent.parent
    receipt = json.loads((build/"build-inputs.json").read_text("utf-8"))
    def checked(p):
        if p.stat().st_size > 128*1024*1024:
            raise ValueError("This report exceeds the inspector size limit.")
        data = p.read_bytes()
        if receipt["outputs"][p.relative_to(build).as_posix()] != hashlib.sha256(data).hexdigest():
            raise ValueError("The report or configuration changed after compilation.")
        return json.loads(data)
    if state(checked(build/"config.json")) != state(cfg):
        raise ValueError("This build uses different material settings.")
    report = checked(path)
    decisions = [d["classification"] for d in report["decisions"]]
    if [(d["name"], d["role"]) for d in decisions[:len(rows)]] != [(r["name"], r["role"]) for r in rows]:
        raise ValueError("This report uses a different material list.")
    result = {}
    for tier, detail in report["tiers"].items():
        for level, sections in detail["levels"].items():
            for section in sections:
                if section.get("retainedDonor") or section.get("sourceMaterial") is None:
                    continue
                i = section["sourceMaterial"]
                record = detail["materials"][section["decision"]]
                lines = [f"{tier} LOD {level} · {record['shader']}"]
                # The verified sidecar is the only evidence for native ownership.
                # Never infer donor use from a name, missing file or shader role.
                roles = report.get("samplerRoles", {})
                for field, origin in (("generatedTextures", "Generated"),
                                      ("inheritedTextures", "Donor"),
                                      ("neutralAuxiliary", "Neutral fallback")):
                    for slot, binding in record.get(field, {}).items():
                        lines.append(f"{origin} · {roles.get(slot, slot)} · {binding}")
                result.setdefault(i, set()).add("\n".join(lines))
    return {i: "\n".join(sorted(values)) for i, values in result.items()}


class MaterialEditor:
    def __init__(self, host, body):
        self.host = host
        self.original = self.drag = None
        self.index = -1
        self.comparing = False
        self.controls = {}
        self.sections = {}
        self.pending = None
        self.category = menu("Material tools")
        self.category.setMinimumContentsLength(12)
        self.category.setToolTip("Change paint, reflections, shader roles, textures or imported graphics.")
        tabs = line(body)
        chooser = line(body)
        chooser.addWidget(host.material, 1)
        self.isolate = QPushButton("Isolate")
        self.isolate.setToolTip("Show whole meshes that use this material.")
        self.isolate.clicked.connect(self.isolate_material)
        chooser.addWidget(self.isolate)
        self.show_all = QPushButton("Show all")
        self.show_all.setToolTip("Show all meshes in the viewport.")
        self.show_all.clicked.connect(lambda: host.show_all())
        chooser.addWidget(self.show_all)
        self.compatibility = label()
        body.addWidget(self.compatibility)
        self.warning = label("", "warning")
        self.warning.hide()
        body.addWidget(self.warning)
        self.panel = QWidget()
        self.gesture_timer = QTimer(self.panel)
        self.gesture_timer.setSingleShot(True)
        self.gesture_timer.setInterval(16)
        self.gesture_timer.timeout.connect(self.flush_change)
        body.addWidget(self.panel)
        root = QVBoxLayout(self.panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(S)
        self.panel.setEnabled(False)
        self.scope = menu("Material editing scope")
        self.scope.addItem("Edit shared material")
        self.scope.addItem("Independent copy…")
        self.scope.setItemData(0, "Edit the same material for all its assigned surfaces.", Qt.ToolTipRole)
        self.scope.setItemData(1, "Choose specific surfaces to receive an independent copy.", Qt.ToolTipRole)
        self.scope_tabs = SectionTabs(self.scope, per_row=2)
        root.addWidget(self.scope_tabs)
        self.scope_tabs.hide()
        self.assignments_box = QWidget()
        assignments = QVBoxLayout(self.assignments_box)
        assignments.setContentsMargins(0, 0, 0, 0)
        assignments.setSpacing(XS)
        root.addWidget(self.assignments_box)
        self.assignments_box.hide()
        self.scope.currentIndexChanged.connect(self.choose_scope)

        def section(name, title):
            self.category.addItem(title, name)
            widget = self.sections[name] = QWidget()
            root.addWidget(widget)
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(S)
            return layout

        paint = section("paint", "Paint & colors")
        surface = section("surface", "Surface properties")
        surface.setSpacing(XS)
        shader_box = section("shader", "Materials & shaders")
        textures = section("textures", "Textures")
        graphics = section("livery", "Liveries & decals")
        self.tabs = SectionTabs(self.category, {0:"Paint", 1:"Surface", 2:"Shaders",
                                               3:"Textures", 4:"Liveries & decals"}, per_row=3)
        tabs.addWidget(self.tabs)
        for i in range(self.category.count()):
            self.category.setItemData(i, self.category.itemText(i), Qt.ToolTipRole)

        self.paint_form = host.paint_form = QFormLayout()
        self.paint_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        paint.addLayout(self.paint_form)
        self.variation = host.paint_choice = menu("Source paint variation for this vehicle")
        self.variation.activated.connect(self.apply_variation)
        self.paint_form.addRow("Paint", self.variation)
        self.paint_form.setRowVisible(self.variation, False)
        self.liveries = LiveryControls(self, graphics)
        self.space = menu("Color input scale. Opacity always runs from 0 to 1.")
        self.space.addItems(["sRGB (0–255)", "Linear RGB (0–1)"])
        paint.addWidget(self.space)
        self.add(paint, "paint", Colour("Paint channel"))
        self.add(paint, "baseColorFactor", Colour("Base color and opacity", True))
        self.binding = menu("Game paint control")
        self.binding.addItem("Keep Studio color", None)
        self.binding.addItem("Use in-game primary paint", "primary")
        self.binding.activated.connect(self.bind_paint)
        paint.addWidget(self.binding)
        self.add(paint, "emissiveFactor", Colour("Emission"))
        self.add(paint, "emissiveStrength", Numeric("Intensity", 0, 1024, logarithmic=True))
        self.finish_link = QPushButton("Finish and reflections…")
        self.finish_link.setToolTip("Open the surface properties for this material.")
        self.finish_link.clicked.connect(lambda:self.set_category("surface"))
        paint.addWidget(self.finish_link)

        self.find_paint = QPushButton("Select body paint")
        self.find_paint.setToolTip("Find a paint surface automatically. This does not edit the project.")
        self.find_paint.clicked.connect(self.select_paint)
        surface.addWidget(self.find_paint)
        self.add(surface, "paintFinish", Choice("Paint finish", {**PAINT_FINISHES, "auto": "Automatic"}))
        self.finish_info = label()
        surface.addWidget(self.finish_info)
        self.add(surface, "reflectionFactor", Numeric("Reflection"))
        self.add(surface, "roughnessFactor", SurfaceWidth())
        self.add(surface, "metallicFactor", Numeric("Metallic"))
        self.add(surface, "specularFactor", Numeric("Specular intensity"))
        self.add(surface, "clearcoatFactor", Numeric("Clearcoat"))
        self.add(surface, "clearcoatRoughnessFactor", Numeric("Coat roughness"))
        self.add(surface, "fresnelFactor", Numeric("Fresnel"))
        details = disclosure(surface, "More surface properties")
        self.add(details, "normalScale", Numeric("Normal scale", 0, 16, logarithmic=True))
        self.add(details, "specularColorFactor", Colour("Highlight color (preview)"))
        self.add(details, "occlusionStrength", Numeric("Occlusion (preview)"))
        self.space.currentIndexChanged.connect(self.colour_space)

        shader = line(shader_box)
        self.shader_title = QLabel("Shader")
        self.shader_title.setFixedWidth(90)
        shader.addWidget(self.shader_title)
        host.override = menu("Choose how this surface reacts to light. Search by name or shader hash.", True)
        self.shader_title.setBuddy(host.override)
        self.shader_title.setToolTip(host.override.toolTip())
        host.override.addItem("Automatic", None)
        describe_choice(host.override, 0, "Automatic", "Use the detected material.")
        for role in sorted(ROLES, key=title):
            host.override.addItem(title(role), role)
            describe_choice(host.override, host.override.count() - 1, title(role), TEMPLATES.get(role, "412da645"))
        host.override.activated.connect(lambda _: self.apply_role())
        shader.addWidget(host.override, 1)
        self.role_reset = revert("automatic role")
        self.role_reset.clicked.connect(self.reset_role)
        shader.addWidget(self.role_reset)
        self.add(shader_box, "alphaMode", Choice("Transparency", {"OPAQUE": "Opaque", "BLEND": "Blend",
                                                                  "MASK": "Mask (preview)"}))
        self.add(shader_box, "alphaCutoff", Numeric("Mask cutoff (preview)"))
        self.add(shader_box, "doubleSided", Choice("Sides (preview)", {False: "Front only", True: "Both sides"}))

        self.textures = TexturePanel(self)
        textures.addWidget(self.textures)
        uv = disclosure(textures, "UV transform")
        self.add(uv, "uvScale", Vector("Tiling", .001, 1024))
        self.add(uv, "uvOffset", Vector("Offset", -1024, 1024))
        self.uv_note = label("Changes affect all maps. Values come from the first map.")
        self.uv_note.setToolTip("UVs position a texture on the model. The game may share one UV set across detail levels.")
        uv.addWidget(self.uv_note)
        self.map_log = QPushButton("Review missing texture warnings")
        self.map_log.setToolTip("Open the original import warnings in the output panel.")
        self.map_log.clicked.connect(host.texture_log)
        textures.addWidget(self.map_log)

        assignments.addWidget(label("Select surfaces. Repeated meshes stay linked."))
        self.surfaces = QListWidget()
        self.surfaces.setAccessibleName("Assigned mesh surfaces")
        self.surfaces.setToolTip("Hold Ctrl to select more than one surface.")
        self.surfaces.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.surfaces.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.surfaces.setTextElideMode(Qt.ElideMiddle)
        self.surfaces.setMaximumHeight(150)
        assignments.addWidget(self.surfaces)
        self.copy = QPushButton("Create copy for selection")
        self.copy.setObjectName("primary")
        self.copy.clicked.connect(self.duplicate)
        self.surfaces.itemSelectionChanged.connect(self.selection_changed)
        assignments.addWidget(self.copy)
        self.conversion = QWidget()
        conversion = QVBoxLayout(self.conversion)
        conversion.setContentsMargins(0, 0, 0, 0)
        conversion.setSpacing(XS)
        root.addWidget(self.conversion)
        diagnostics = disclosure(conversion, "Conversion details")
        self.identity = label()
        diagnostics.addWidget(self.identity)
        self.diagnostic = label()
        diagnostics.addWidget(self.diagnostic)
        self.resolved = label()
        diagnostics.addWidget(self.resolved)
        inspect = QPushButton("Inspect build…")
        inspect.setToolTip("Verify a local conversion report and inspect the compiled shader and texture slots by LOD.")
        inspect.clicked.connect(self.inspect_build)
        diagnostics.addWidget(inspect)
        buttons = line(root)
        for text, action in (("Undo", lambda: host.view.history(False)),
                             ("Redo", lambda: host.view.history(True)), ("Restore", self.restore)):
            button = compact(QPushButton(text), text + (" this material's values and maps" if text == "Restore" else " edit"))
            button.clicked.connect(action)
            buttons.addWidget(button, 1)
            if text == "Restore":
                self.restore_button = button
        self.colour_space(0)
        self.category.currentIndexChanged.connect(self.show_category)
        self.show_category()

    def set_category(self, name):
        self.category.setCurrentIndex(self.category.findData(name))

    def show_category(self):
        printing = self.category.currentData() == "livery"
        if printing:
            self.scope.setCurrentIndex(0)
        for control in (self.host.material, self.isolate, self.show_all):
            control.setVisible(not printing)
        self.compatibility.setVisible(not printing and bool(self.compatibility.text()))
        self.restore_button.setVisible(not printing)
        self.scope_tabs.setVisible(not printing and self.ready() and self.surfaces.count() > 0
                                   and self.index < len(self.original["materials"]))
        self.show_controls()
        scroll = self.host.page_widgets.get("Materials")
        if scroll:
            scroll.verticalScrollBar().setValue(0)

    def show_controls(self):
        current = self.category.currentData() if self.scope.currentIndex() == 0 else None
        for name, widget in self.sections.items():
            widget.setVisible(name == current)
        self.conversion.setVisible(current in ("shader", "textures"))

    def paint_indices(self):
        return [i for i, row in enumerate(self.host.view.rows)
                if row.get("paintFinish") or row["role"] in ("paint", "metallic_paint", "clearcoat")]

    def default_material(self):
        """Start on a primary paint slot when present, preserving all authored settings."""
        indices = self.paint_indices()
        if not indices:
            return 0
        materials = self.host.doc["materials"]
        return max(indices, key=lambda i: (paint_channel(materials[i]) == "0",
                                           bool(self.host.view.rows[i].get("paintFinish"))))

    def select_paint(self):
        if self.paint_indices():
            self.host.select_material(self.default_material())

    def isolate_material(self):
        if self.ready():
            try:
                self.host.select_material(self.index)
                self.host.isolate()
            except ValueError as exc:
                self.warn(str(exc))

    def choose_scope(self, index):
        choosing = index == 1
        self.assignments_box.setVisible(choosing)
        self.restore_button.setEnabled(not choosing)
        # Until the copy exists, no editor can accidentally change the shared material.
        for widget in self.sections.values():
            widget.setEnabled(not choosing)
        self.show_controls()
        if choosing:
            self.surfaces.setFocus()

    def selection_changed(self):
        n = len(self.surfaces.selectedItems())
        self.copy.setEnabled(n > 0 and self.ready() and self.index < len(self.original["materials"]))
        self.copy.setText(f"Create copy for {n} surface{'s' if n != 1 else ''}" if n else "Select surfaces above")
        self.copy.setToolTip("Only the chosen surfaces will use the new material. Shared paint channels still apply.")

    def add(self, box, key, control):
        self.controls[key] = control
        box.addWidget(control)
        control.changed.connect(partial(self.change, key))
        if not isinstance(control, Numeric):
            control.reset.clicked.connect(lambda: self.change(key, None))
        control.begin.connect(partial(self.begin, key))
        control.cancelled.connect(self.cancel)
        control.finish.connect(self.finish)

    def colour_space(self, index):
        for control in self.controls.values():
            if isinstance(control, Colour):
                control.set_space(index == 0)

    def open(self, doc, project, source, data):
        result = dict(apply(doc, project["config"], preview=True))
        self.gesture_timer.stop()
        self.pending = None
        self.textures.clear()
        self.scope.setCurrentIndex(0)
        self.source = Path(source)
        self.original = doc
        self.index = -1
        self.set_category("paint")
        self.variations = paint_variations(doc)
        self.comparing = False
        self.populate_paint()
        self.liveries.open(doc, project, data)
        self.compiled = {}
        self.default_lamps = set()
        self.drag = None
        self.panel.setEnabled(False)
        self.panel.setVisible(bool(doc.get("materials")))
        self.warning.hide()
        return result

    @property
    def cfg(self):
        return self.host.p["config"]

    def ready(self):
        return self.original is not None and 0 <= self.index < len(self.host.view.rows)

    def row(self):
        return self.host.view.rows[self.index]

    def material(self):
        return self.host.doc["materials"][self.index]

    def edit(self):
        return self.cfg.get("material_edits", {}).get(str(self.index), {})

    def show(self, i):
        initial = self.index < 0
        if i != self.index:
            self.finish()
            self.scope.setCurrentIndex(0)
        self.index = i
        if not self.ready():
            self.panel.setEnabled(False)
            return
        self.panel.setEnabled(not self.comparing)
        if initial:
            describe_materials(self.host.material, self.host.view.rows, self.host.doc["materials"])
        self.host.material.setCurrentIndex(i)
        self.host.material.lineEdit().setCursorPosition(0)
        original = self.host.material.itemData(i, Qt.ToolTipRole) or self.host.material.itemText(i)
        self.host.material.setToolTip(original + "\nSearch by name or number.")
        self.warning.hide()
        self.assignments()
        self.refresh()
        self.textures.setup()

    def assignments(self):
        self.surfaces.clear()
        selected = self.host.view.selection
        nodes = self.host.doc.get("nodes", [])
        highlighted = {(nodes[n].get("mesh"), j) for kind, key in selected if kind == "primitive"
                       for n, j in [key] if 0 <= n < len(nodes)}
        names = Counter()
        for i, mesh in enumerate(self.host.doc.get("meshes", [])):
            for j, prim in enumerate(mesh["primitives"]):
                if prim.get("material") == self.index:
                    name = mesh.get("name") or f"Mesh {i+1}"
                    names[name] += 1
                    item = QListWidgetItem(name if names[name] == 1 else f"{name} ({names[name]})", self.surfaces)
                    item.setToolTip(f"{name}\nMesh {i}\nSurface {j}")
                    # Linked kits filter only the preview copy. Editor
                    # assignments always refer to the unfiltered source.
                    source = (mesh["_source_primitives"][j] if self.liveries.options
                              and "_source_primitives" in mesh else j)
                    item.setData(Qt.UserRole, [i, source])
                    item.setSelected(("mesh", i) in selected or (i, j) in highlighted)
        count = self.surfaces.count()
        can_copy = count > 0 and self.index < len(self.original["materials"])
        self.scope.setItemText(0, f"Edit all {count} surfaces" if count > 1 else "Edit surface")
        self.scope_tabs.setVisible(can_copy and self.category.currentData() != "livery")
        if not can_copy:
            self.scope.setCurrentIndex(0)
        self.selection_changed()

    def bind_paint(self, index):
        if self.comparing or not self.ready():
            return
        cfg = state(self.cfg)
        binding = cfg.setdefault("body_paint", {})
        key = str(self.index)
        if self.binding.itemData(index) == "primary":
            binding[key] = {"name": self.row()["name"], "channel": "primary"}
        else:
            binding.pop(key, None)
        trim(cfg)
        self.commit(cfg)

    def populate_paint(self):
        from gta5_paint import source_choice
        meta = self.original.get("extras")
        meta = meta if isinstance(meta, dict) else {}
        channels = {int(c) for colours in self.variations.values() for c in colours}
        self.baked = {}
        keys = {str(c) for c in channels}
        for material in self.original.get("materials", ()):
            channel = paint_channel(material)
            if channel in keys:
                base = material.get("pbrMetallicRoughness", {}).get("baseColorFactor")
                if base:
                    self.baked[channel] = base[:3]
        self.paint_preview = False
        if self.variations:
            _, evidence = source_choice(meta["colorVariations"], channels)
            self.paint_preview = evidence == "preview"
        combo = self.variation
        combo.clear()
        combo.addItem("Custom paint", None)
        combo.model().item(0).setEnabled(False)
        for number, colours in self.variations.items():
            stripe = QPixmap(64, 18)
            stripe.fill(Qt.transparent)
            painter = QPainter(stripe)
            labels = []
            ordered = sorted(colours.items(), key=lambda pair: int(pair[0]))
            # Reserve the left half for primary paint. Narrow stripes still
            # show secondary finishes in their real (sometimes sparse) channel order.
            lead = stripe.width() // 2 if ordered[0][0]=="0" else 0
            rest = stripe.width()-lead
            for n, (channel, rgb) in enumerate(ordered):
                colour = QColor(*(srgb(x) for x in rgb))
                left = lead + n * rest // len(ordered) if n else 0
                right = lead + (n+1) * rest // len(ordered)
                painter.fillRect(left, 0, right-left, stripe.height(), colour)
                labels.append(f"Channel {channel}   {colour.name().upper()}")
            painter.end()
            combo.setIconSize(stripe.size())
            primary = "   "+labels[0].split()[-1] if lead else ""
            combo.addItem(QIcon(stripe), f"Variant {number}"+primary, number)
            combo.setItemData(combo.count()-1, "\n".join(labels), Qt.ToolTipRole)
        self.paint_form.setRowVisible(combo, bool(self.variations))

    def sync_paint(self):
        if not self.variations:
            return
        edits = {} if self.comparing else self.cfg.get("paint_channels", {})
        current = {**self.baked, **edits}
        matches = [number for number, colours in self.variations.items() if colours == current]
        combo = self.variation
        combo.setEnabled(not self.comparing)
        active = combo.currentData()
        number = active if active in matches else next(iter(matches), None)
        combo.setCurrentIndex(combo.findData(number) if number else 0)
        base = "Individual material colors take priority over shared paint."
        if self.paint_preview and not edits:
            base = "No confirmed default. Pick a color or keep the preview.\n" + base
        combo.setToolTip(base)
        self.paint_form.labelForField(combo).setText("Paint preview" if self.paint_preview and not edits else "Paint")

    def apply_variation(self, index):
        number = self.variation.itemData(index)
        if number in self.variations and self.ready() and not self.comparing:
            values = state(self.cfg)
            values.setdefault("paint_channels", {}).update(deepcopy(self.variations[number]))
            self.variation.setCurrentIndex(index)
            self.commit(values)
        self.sync_paint()

    def inspect_build(self):
        path, _ = QFileDialog.getOpenFileName(self.panel, "Select a compiled conversion report", "",
                                              "Compiled report (conversion-report.json)")
        if not path:
            return
        try:
            # Preview-only edits can change the inferred Studio role. Match the native input.
            rows = plan(apply(self.original, self.cfg), self.cfg.get("material_overrides"))
            self.compiled = compiled_report(path, self.cfg, rows)
            self.resolved.setToolTip(path)
            self.readback()
        except (ValueError, KeyError, TypeError, IndexError, OSError, AttributeError) as exc:
            self.compiled = {}
            self.resolved.setText(f"Could not match this build. {exc}")

    def readback(self):
        mapping = None if self.comparing else self.compiled.get(self.index)
        self.resolved.setText("Resolved in selected build\n" + mapping if mapping else
                              "No compiled shader readback selected for this material.")

    def refresh(self):
        self.sync_paint()
        self.liveries.sync(self.cfg)
        row, m = self.row(), self.material()
        name, role = row["name"], row["role"]
        original_index = self.index
        offset = self.index - len(self.original["materials"])
        if offset >= 0:
            original_index = self.cfg["material_copies"][offset]["source"]
        source = self.original["materials"][original_index]
        extra = source.get("extras", {})
        shader = extra.get("sourceShader") if isinstance(extra, dict) else None
        count = self.surfaces.count()
        description = f"{count} assigned surface" if count == 1 else f"{count} surfaces"
        if count > 1:
            description = f"shared by {count} surfaces"
        origin = source.get("name") or "Unnamed"
        identity = [f"Material {self.index}    {name or 'Unnamed'}", description.capitalize()]
        if origin != name:
            identity.append(f"Original    {origin}")
        identity.extend((f"Source shader    {shader or 'glTF material'}", f"Requested shader    {row['shader']}"))
        active = None if self.comparing else self.cfg.get("material_overrides", {}).get(name)
        unique = bool(name) and sum(x["name"] == name for x in self.host.view.rows) == 1
        combo = self.host.override
        with QSignalBlocker(combo):
            combo.setEnabled(unique)
            automatic = "Automatic" if active else f"Auto ({title(role)})"
            if combo.itemText(0) != automatic:
                describe_choice(combo, 0, automatic, "Use the detected material.")
            lamp = combo.findData("light")
            tip = TEMPLATES["light"]
            if not any(row["emission"]) and "emissiveFactor" not in self.edit():
                tip += "\nStarts with white light at intensity 1."
            combo.setItemData(lamp, tip, Qt.ToolTipRole)
            combo.setCurrentIndex(max(0, combo.findData(active)))
            combo.setEditText(combo.itemText(combo.currentIndex()))
            combo.lineEdit().setCursorPosition(0)
        self.role_reset.setEnabled(bool(active))
        ignored = [] if self.comparing else preview_only(m, self.edit(), role)
        from body_colour import eligible
        linked = not self.comparing and str(self.index) in self.cfg.get("body_paint", {})
        self.binding.setCurrentIndex(int(linked))
        self.binding.setEnabled(not self.comparing and (linked or eligible(row, m)))
        self.binding.setVisible(linked or self.binding.isEnabled())
        self.binding.setToolTip(
            "The game uses the closest factory color or the donor's color. Secondary colors stay editable."
            if self.binding.isEnabled() else
            "Requires opaque paint without a decal, emission or a separate specular map.")
        summary = []
        if ignored:
            summary.append("Some edits only affect the preview. See Shaders.")
        if not unique:
            summary.append("Make a copy to change the shader.")
        if "_liveryPaint" in m:
            identity.append("Paint sits beneath the imported design.")
        if linked and isinstance(extra, dict) and extra.get("liveries"):
            summary.append("In-game paint hides this livery.")
        if linked:
            summary.append("The donor color may appear. Choose ‘Keep Studio color’ to keep your paint.")
        if self.comparing:
            summary.append("Viewing the original. Select Edited to make changes.")
        self.identity.setText("\n".join(identity))
        self.compatibility.setText("\n".join(summary))
        self.compatibility.setVisible(bool(summary) and self.category.currentData() != "livery")
        notes = ["Mapped values depend on the donor and LOD. Confirm their appearance in game.", *row["notes"]]
        if self.binding.isHidden() and role in ("paint", "metallic_paint", "clearcoat") and not self.comparing:
            notes.append("In-game paint requires an opaque color without a decal, emission or a separate highlight map.")
        if ignored:
            notes.append("Preview only\n" + ", ".join(ignored))
        if role in ("light", "glass"):
            notes.append("Opaque surface maps remain assigned. Native use depends on the selected template.")
        if self.edit().get("useRoleDefaults"):
            notes.append("The finish supplies metallic and roughness defaults where the native slot is free. Numeric edits take priority.")
        if role == "glass":
            notes.append("Glass coverage multiplies diffuse alpha on shared UVs. Transparency depends on the native shader.")
        if "_gtaSurface" in m and role not in ("light", "glass"):
            notes.append("GTA specular maps take priority over glTF metallic and roughness. "
                         "Edited values above 1 use the native opaque shader's specular mask.")
        if role == "light":
            notes.append("Selecting a lamp for a dark material starts it at white emission, intensity 1.")
        if row.get("sourcePaint"):
            notes.append("A local RGBA edit takes priority over paint channel changes. Restore RGBA to follow the channel.")
        self.diagnostic.setText("\n".join(dict.fromkeys(notes)))
        self.readback()
        channel = paint_channel(m)
        indices = self.paint_indices()
        self.find_paint.setVisible(bool(indices) and self.index not in indices)
        self.finish_link.setVisible(role not in ("light", "glass"))
        self.map_log.setVisible(not self.host.map_warning.isHidden())
        values = properties(m, row, {} if self.comparing else self.edit())
        refs = references(m)
        if channel is not None:
            colour = source.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1]*4)[:3]
            values["paint"] = colour if self.comparing else self.cfg.get("paint_channels", {}).get(channel, colour)
            name = {"0": "Primary paint", "1": "Secondary paint"}.get(channel, "Paint channel " + channel)
            self.controls["paint"].title.setText(name + " (shared)")
        base = self.controls["baseColorFactor"]
        base.title.setText("Glass tint and opacity" if role == "glass" else "Base color and opacity")
        base.opacity.set_reset(source.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1]*4)[3])
        finish = row.get("paintFinish", {})
        mapped = bool(finish.get("mapped"))
        hint = ""
        if mapped:
            if finish["mode"] == "pearlescent":
                hint = "Pearl uses layered gloss. Color shift is unavailable."
            elif finish["mode"] == "carbon":
                hint = "The carbon weave comes from your texture."
        elif finish and finish.get("mode") not in ("source", "auto"):
            hint = "Original reflections kept. Check Conversion details."
        self.finish_info.setText(hint)
        self.finish_info.setVisible(bool(hint))
        spec = self.controls["specularFactor"]
        spec.title.setText("Highlights" if mapped or "_gtaSurface" in m else "Highlights (preview)")
        for key, name in (("clearcoatFactor", "Clearcoat"), ("clearcoatRoughnessFactor", "Coat roughness")):
            self.controls[key].title.setText(name if mapped else name + " (preview)")
        with QSignalBlocker(spec.field):
            spec.field.setMaximum(64 if "_gtaSurface" in m else 1)
        spec.number.logarithmic = spec.field.maximum() > 1
        opaque = role not in ("light", "glass")
        coat = role in ("paint", "metallic_paint", "gloss", "clearcoat") or bool(row["coat"])
        visible = dict(paintFinish=bool(finish), reflectionFactor=mapped, fresnelFactor=mapped,
                       paint=channel is not None, metallicFactor=opaque, roughnessFactor=role != "light",
                       normalScale="normalTexture" in refs, occlusionStrength="occlusionTexture" in refs,
                       emissiveFactor=role == "light", emissiveStrength=role == "light",
                       clearcoatFactor=coat, clearcoatRoughnessFactor=coat,
                       specularFactor=opaque, specularColorFactor=opaque,
                       alphaCutoff=values["alphaMode"] == "MASK", uvScale=bool(refs), uvOffset=bool(refs))
        # Show conflicts before a user touches a slider, including scalar GTA response.
        potential = preview_only(m, {**self.edit(), "roughnessFactor": 1, "metallicFactor": 1}, role)
        self.controls["roughnessFactor"].describe(not mapped and "roughnessFactor" in potential)
        self.controls["metallicFactor"].title.setText(
            "Metallic (preview)" if not mapped and "metallicFactor" in potential else "Metallic")
        self.uv_note.setVisible(bool(refs))
        for key, control in self.controls.items():
            shown = visible.get(key, True)
            control.setVisible(shown)
            if shown:
                control.set_value(values[key])
                changed = channel in self.cfg.get("paint_channels", {}) if key == "paint" else key in self.edit()
                status = "Applied in game where supported."
                if key in potential or key in ignored or key in {"clearcoatFactor", "clearcoatRoughnessFactor",
                        "specularColorFactor", "alphaCutoff", "doubleSided", "occlusionStrength"}:
                    status = "Preview only"
                if key == "specularFactor" and "_gtaSurface" not in m:
                    status = "Preview only"
                if mapped and key in {"paintFinish", "reflectionFactor", "fresnelFactor", "specularFactor",
                                      "roughnessFactor", "metallicFactor", "clearcoatFactor", "clearcoatRoughnessFactor"}:
                    status = "Recompile to update the native finish in game."
                if key == "paintFinish":
                    status = ("Manual values take priority. Recompile to update the finish." if mapped
                              else "Select a finish to adjust reflections.")
                if key == "paint" and "baseColorFactor" in self.edit():
                    status = "Reset the base color to use this paint here."
                if key in TIPS:
                    status = TIPS[key] + "\n" + status
                control.update_status(changed and not self.comparing, status)

    def _icons(self, rows, index, materials):
        h = self.host
        items = getattr(h, "material_items", None)
        if not items:
            return
        with QSignalBlocker(h.tree), QSignalBlocker(h.material):
            parent = items[0].parent()
            parent.setText(0, f"Materials   {len(rows)}")
            while len(items) > len(rows):
                parent.removeChild(items.pop())
                h.material.removeItem(h.material.count()-1)
            while len(items) < len(rows):
                i = len(items)
                item = QTreeWidgetItem(parent, [rows[i]["name"]])
                item.setData(0, Qt.UserRole, ("material", i))
                items.append(item)
                h.material.addItem(str(i) + "   " + rows[i]["name"])
            relabel = len(rows) != len(h.view.rows)
            for i, current in enumerate(rows):
                old = h.view.rows[i] if i < len(h.view.rows) else None
                relabel |= bool(old and old["role"] != current["role"])
                colour = materials[i].get("_liveryPaint", current["linear"])
                if old and h.doc["materials"][i].get("_liveryPaint", old["linear"]) == colour:
                    continue
                pix = QPixmap(16, 16)
                pix.fill(QColor(*(srgb(x) for x in colour[:3])))
                swatch = QIcon(pix)
                items[i].setIcon(0, swatch)
                h.material.setItemIcon(i, swatch)
            if relabel:
                describe_materials(h.material, rows, materials)
            if len(rows) > len(h.view.rows) and h.view.selection == {("material", self.index)}:
                h.tree.clearSelection()
                h.tree.setCurrentItem(items[index])
                h.view.selection = frozenset({("material", index)})
            if len(rows) < len(h.view.rows):
                # If an undo removes the highlighted copy, keep its original selected.
                old = h.view.selection
                if any(k == "material" and i >= len(rows) for k, i in old):
                    h.view.selection = frozenset((k, index if k == "material" and i >= len(rows) else i)
                                                 for k, i in old)
                    items[index].setSelected(True)

    def set_source_preview(self, enabled):
        if not self.ready() or self.comparing == enabled:
            return
        self.finish()
        self.comparing = enabled
        self._display(state(self.cfg), self.index, True, True)

    def _display(self, values, index, textures, assignment):
        host = self.host
        try:
            if self.comparing:
                # A copy still selects its own surfaces, now showing the untouched original.
                doc = apply(self.original, {"material_copies": values.get("material_copies", [])}, preview=True)
                rows = plan(doc)
            else:
                doc = apply(self.original, values, preview=True)
                rows = plan(doc, values.get("material_overrides", {}))
                if values.get("body_paint"):
                    from body_colour import classify
                    classify({"materials":doc["materials"], "automotive":deepcopy(rows)},values)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            self.refresh()
            self.warn(str(exc))
            return False
        old = host.view.rows[self.index]
        old_alpha = self.material().get("alphaMode")
        if self.liveries.options and not textures:
            # Only the effective paint RGB enters a print composite. Alpha is
            # a uniform, as is the color of a separate unprinted material.
            textures = any(a.get("_liveryChoice") != b.get("_liveryChoice")
                           or a.get("_liveryPaint", ())[:3] != b.get("_liveryPaint", ())[:3]
                           for a, b in zip(host.doc["materials"], doc["materials"]))
        ink = "inkChannels" in old.get("paintFinish", {})
        rebind = (textures or assignment or old["role"] != rows[index]["role"]
                  or ink != ("inkChannels" in rows[index].get("paintFinish", {})))
        meta = self.original.get("extras")
        linked = self.liveries.options and isinstance(meta, dict) and meta.get("liveryLinks")
        # A source kit can own additional linked mesh sections. Only re-fit
        # when the actual selected design (including Auto) changes.
        refit = False
        if linked:
            from source_livery import selected
            choice = selected(self.original, {} if self.comparing else values)
            refit = choice != self.liveries.displayed
            self.liveries.displayed = choice
        if not refit and host.lod.currentIndex() >= 2:
            from panel_lod import solid_slots
            # Rebuild a reduced index list only when ownership or reduction
            # eligibility changes. Tint, roughness and other scalar edits
            # can still reuse the current GPU buffers.
            refit = assignment or (
                solid_slots(dict(automotive=host.view.rows, materials=host.doc["materials"])) !=
                solid_slots(dict(automotive=rows, materials=doc["materials"])))
        for key in KEYS:
            self.cfg.pop(key, None)
        self.cfg.update(values)
        self._icons(rows, index, doc["materials"])
        host.doc.clear()
        host.doc.update(doc)
        host.view.rows = rows
        if refit:
            host.preview(sync=False)
        else:
            host.view.material_changed(texture=textures, assignment=rebind)
        if assignment or index != self.index or (linked and refit):
            self.show(index)
        else:
            self.refresh()
            if rebind or old_alpha != self.material().get("alphaMode"):
                self.textures.setup()
        self.host.glass_panel.refresh()
        return True

    def warn(self, text):
        self.warning.setText(text)
        self.warning.show()

    def commit(self, values, index=None, remember=True):
        if not self.ready() or self.comparing:
            return False
        old = state(self.cfg)
        if index is None:
            index = self.index
        before = (self.index, old)
        if values == old and index == self.index:
            return True
        textures = texture_changes(old, values)
        assignment = values.get("material_copies") != old.get("material_copies")
        self.compiled = {}
        self.warning.hide()
        if not self._display(values, index, textures, assignment):
            return False
        if getattr(self.host, "ready_snapshot", None):
            self.host.requirements.setText("Project changed. Check setup again.")
            self.host.ready_snapshot = None
        if remember and self.drag is None:
            self.record(before)
        return True

    def begin(self, key=None):
        if self.ready() and not self.comparing:
            self.finish()
            self.drag = self.index, state(self.cfg)
            self.drag_field = self.controls.get(key)
            self.drag_start = self.drag_field.field.value() if isinstance(self.drag_field, Numeric) else None

    def cancel(self):
        if self.drag is not None:
            self.gesture_timer.stop()
            self.pending = None
            index, before = self.drag
            self.drag = None
            self.commit(before, index, False)
            self.refresh()

    def finish(self):
        if self.drag is not None:
            if self.drag_start is not None and self.drag_field.field.value() == self.drag_start:
                self.cancel()
                return
            self.flush_change()
            self.record(self.drag)
            self.drag = None

    def record(self, before):
        after = self.index, state(self.cfg)
        if after != before:
            self.host.edits.append(("material", before, after))
            self.host.redos.clear()

    def history(self, src, dest, redo):
        if self.comparing:
            self.warn("Select Edited in the viewport before undoing material changes.")
            return
        index, values = src[-1][2 if redo else 1]
        if self.commit(deepcopy(values), index, False):
            dest.append(src.pop())

    def change(self, key, value):
        if self.drag is not None:
            # One model/viewport update per frame. Never rebuild a mesh or upload
            # a texture merely to catch up with intermediate pointer events.
            self.pending = key, value
            if not self.gesture_timer.isActive():
                self.gesture_timer.start()
            return
        self._change(key, value)

    def flush_change(self):
        self.gesture_timer.stop()
        if self.pending is not None:
            pending, self.pending = self.pending, None
            self._change(*pending)

    def _change(self, key, value):
        cfg = state(self.cfg)
        if key in ("emissiveFactor", "emissiveStrength"):
            self.default_lamps.discard(self.row()["name"])
        if key == "paint":
            source = cfg.setdefault("paint_channels", {})
            key = paint_channel(self.material())
        else:
            source = patch(cfg, self.index)
        if value is None or (key == "paintFinish" and value == "auto"):
            source.pop(key, None)
        else:
            source[key] = value
        trim(cfg)
        self.commit(cfg)

    def texture(self, key, value=None, restore=False):
        cfg = state(self.cfg)
        slots = patch(cfg, self.index).setdefault("textures", {})
        if restore:
            slots.pop(key, None)
        else:
            slots[key] = value
        trim(cfg)
        self.commit(cfg)

    def reset_role(self):
        self.host.override.setCurrentIndex(0)
        self.apply_role()

    def apply_role(self):
        if not self.ready():
            return
        role = self.host.override.currentData()
        cfg = state(self.cfg)
        overrides = cfg.setdefault("material_overrides", {})
        name = self.row()["name"]
        if overrides.get(name) == role:
            return
        old = self.edit()
        if (name in self.default_lamps and overrides.get(name) == "light" and
                old.get("emissiveFactor") == [1, 1, 1] and old.get("emissiveStrength") == 1):
            # Never discard user-authored white emission with the same numeric values.
            edit = patch(cfg, self.index)
            del edit["emissiveFactor"], edit["emissiveStrength"]
            self.default_lamps.discard(name)
        if role in PRESETS:
            patch(cfg, self.index)["useRoleDefaults"] = True
        else:
            patch(cfg, self.index).pop("useRoleDefaults", None)
        if role:
            overrides[name] = role
            if role == "light" and not any(self.row()["emission"]):
                edit = patch(cfg, self.index)
                if not edit.keys() & {"emissiveFactor", "emissiveStrength"}:
                    self.default_lamps.add(name)
                edit.setdefault("emissiveFactor", [1, 1, 1])
                edit.setdefault("emissiveStrength", 1)
        else:
            overrides.pop(name, None)
        trim(cfg)
        self.commit(cfg)

    def restore(self):
        cfg = state(self.cfg)
        cfg.get("material_edits", {}).pop(str(self.index), None)
        cfg.get("body_paint", {}).pop(str(self.index), None)
        cfg.get("material_overrides", {}).pop(self.row()["name"], None)
        trim(cfg)
        self.commit(cfg)

    def duplicate(self):
        selected = sorted(item.data(Qt.UserRole) for item in self.surfaces.selectedItems())
        if not selected:
            self.warn("Select at least one surface in Assigned surfaces.")
            return
        if self.index >= len(self.original["materials"]):
            self.warn("Select surfaces of the original material to make a copy.")
            return
        cfg = state(self.cfg)
        name = self.row()["name"]
        used = {row["name"] for row in self.host.view.rows}
        n = 1
        while (copy_name := f"{name or 'Material'} copy {n}") in used:
            n += 1
        index = len(self.host.view.rows)
        cfg.setdefault("material_copies", []).append(dict(source=self.index, name=copy_name, primitives=selected))
        if self.edit():
            cfg.setdefault("material_edits", {})[str(index)] = deepcopy(self.edit())
        if name in cfg.get("material_overrides", {}):
            cfg["material_overrides"][copy_name] = cfg["material_overrides"][name]
        if str(self.index) in cfg.get("body_paint", {}):
            cfg["body_paint"][str(index)] = dict(cfg["body_paint"][str(self.index)], name=copy_name)
        self.commit(cfg, index)
