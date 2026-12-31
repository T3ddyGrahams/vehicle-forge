"""Selection-aware links to the existing editors. No edits or camera moves on pick."""
import re

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QMenu, QToolButton

from project_sections import BY_PAGE, Page
from design import icon


def targets(ui):
    """Match live instances and assignments, never infer motion from shared paint."""
    from articulation import PANELS, PANES, role_name
    from component_hints import exported
    from vehicle_lighting import EXCLUDE, HINTS, label_text
    from source_lamps import gta5_lamp_role, gta5_lighting, source_channel
    selection = ui.view.selection
    direct = {key for kind, key in selection if kind == "material"}
    meshes = {key for kind, key in selection if kind == "mesh"}
    anchors = {key for kind, key in selection if kind == "anchor"}
    primitives = {key for kind, key in selection if kind == "primitive"}
    slots = set(direct)
    pages = set()
    if anchors & set(ui.wheels):
        pages.add(Page.WHEELS)
    if anchors - set(ui.wheels):
        pages.add(Page.INTERIOR)
    nodes = ui.doc["nodes"]
    for i, part in enumerate(ui.view.parts):
        if not ui.view.part_selected(i):
            continue
        if part[1] is not None:
            slots.add(part[1])
        if i < len(ui.view.parts.wheels) and ui.view.parts.wheels[i]:
            pages.add(Page.WHEELS)

    # A part can be excluded from a fitted tier and still selected in the tree.
    for i in meshes:
        slots.update(p["material"] for p in ui.doc["meshes"][i]["primitives"] if "material" in p)
    slots = sorted(i for i in slots if 0 <= i < len(ui.view.rows))
    lights = set()
    for i in slots:
        row = ui.view.rows[i]
        role = row["role"]
        if role == "light" or any(row.get("emission", ())):
            pages.add(Page.LIGHTING)
            lights.add(i)
        if role == "rubber":
            pages.add(Page.WHEELS)
        if role == "interior":
            pages.add(Page.INTERIOR)
        if role == "glass":
            pages.add(Page.GLASS)

    cfg = ui.p["config"]
    motion = cfg.get("articulation", {})
    explicit = {name: key for key, name in motion.get("parts", {}).items() if name}
    colliders = set(motion.get("colliders", {}).values())
    for key, links in cfg.get("panels", {}).items():
        explicit.update((link.get("node"), key) for link in links if link.get("node"))
    by_node = {n for n, _ in primitives}
    lamp_keys = set()
    for i, node in enumerate(nodes):
        mesh = node.get("mesh")
        if mesh is None:
            continue
        is_mesh = mesh in meshes
        name = node.get("name", "")
        obj = ui.doc["meshes"][mesh]
        role = explicit.get(name)
        if is_mesh or i in by_node:
            if name in colliders:
                pages.add(Page.DAMAGE)
            elif not role and motion.get("mode") != "manual":
                for label in (name, obj.get("name", "")):
                    role = role_name(label) or exported(label)
                    if role:
                        break
        for j, prim in enumerate(obj["primitives"]):
            slot = prim.get("material")
            if slot is None or not (is_mesh or slot in direct or (i, j) in primitives):
                continue
            text = label_text(name + " " + obj.get("name",""))
            channel = source_channel(prim, gta5_lighting(ui.doc, prim))
            if (slot in lights or gta5_lamp_role(channel, True) or
                    not EXCLUDE.search(text) and any(re.search(pattern, text) for _, pattern in HINTS)):
                lamp_keys.add(f"{i}:{j}")
                pages.add(Page.LIGHTING)
            if (is_mesh or i in by_node) and not role and motion.get("mode") != "manual":
                # Some DCC exporters append the material and a numeric index.
                # Strip an exact suffix only for suggesting the inspection page.
                material = ui.doc["materials"][slot].get("name")
                if material:
                    label = re.sub(r"_\d+$", "", obj.get("name", "")).removesuffix("_" + material)
                    role = role_name(label) or exported(label)
        if is_mesh or i in by_node:
            if role in PANELS:
                pages.add(Page.ANIMATIONS)
            if role in PANES:
                pages.add(Page.GLASS)
    return sorted(pages), slots, lamp_keys


def open_target(ui, page, index=None, lamps=()):
    if not ui.p:
        return
    if ui.viewport_only:
        ui.full_view()
    if index is not None:
        ui.show_material(index)
    highlighted = ui.tree.selectedItems()
    selected = ui.view.selection
    ui.navigate(page)
    if page != Page.LIGHTING:
        return
    panel = ui.lighting
    panel.mode.setCurrentIndex(0)
    panel.functions.setCurrentIndex(0)
    panel.search.clear()
    matches = [item for key, item in panel.tree_items.items() if key in lamps]
    with QSignalBlocker(panel.tree):
        panel.tree.clearSelection()
        for item in matches:
            item.setSelected(True)
    if matches:
        panel.tree.scrollToItem(matches[0])
    panel.selection()
    # Routing selects the matching lamp islands and reveals their owners.
    # A context operation keeps the original meshes too, including non-lamps.
    with QSignalBlocker(ui.tree):
        ui.tree.clearSelection()
        for item in highlighted:
            item.setSelected(True)
    ui.view.selection = selected
    ui.view.update()


def populate(ui, menu):
    menu.clear()
    if not ui.p or not ui.view.selection:
        menu.addAction("Select a part in the viewport or hierarchy").setEnabled(False)
        return
    pages, slots, lamps = targets(ui)
    for page in pages:
        section = BY_PAGE[page]
        index = (next((i for i in slots if ui.view.rows[i]["role"] == "glass"), None)
                 if page == Page.GLASS else None)
        title = {Page.GLASS: "Glass", Page.WHEELS: "Wheels"}.get(page, section.label)
        action = menu.addAction(icon(section.glyph), title.replace("&","&&"))
        action.triggered.connect(lambda _checked=False, p=page, n=index: open_target(ui, p, n, lamps))
    if slots:
        parent = menu.addMenu(icon(BY_PAGE[Page.MATERIALS].glyph), "Materials") if len(slots) > 1 else menu
        for i in slots:
            title = ui.material.itemText(i).replace("&", "&&")
            text = title if len(slots) > 1 else "Materials · " + title
            action = parent.addAction(ui.material.itemIcon(i), parent.fontMetrics().elidedText(text, Qt.ElideMiddle, 380))
            action.setToolTip(title)
            action.triggered.connect(lambda _checked=False, n=i: open_target(ui, Page.MATERIALS, n))
    if ui.view.parts:
        menu.addSeparator()
        if any(ui.view.part_selected(i) and part[0] not in ui.view.hidden for i, part in enumerate(ui.view.parts)):
            menu.addAction("Isolate in preview", lambda: ui.isolate())
        menu.addAction("Show all geometry", lambda: ui.show_all())


def attach(ui, title_row):
    control = QToolButton()
    control.setObjectName("editSelection")
    control.setText("Edit")
    control.setAccessibleName("Edit selection")
    control.setToolTip("Open matching editors for selected parts. You can also right-click the hierarchy.")
    control.setPopupMode(QToolButton.InstantPopup)
    menu = QMenu(control)
    menu.aboutToShow.connect(lambda: populate(ui, menu))
    control.setMenu(menu)
    title_row.addWidget(control)
    ui.edit_selection = control

    def context(point):
        item = ui.tree.itemAt(point)
        if item and not item.isSelected():
            key = item.data(0, Qt.UserRole)
            if key and key[0] in ("mesh", "material", "anchor"):
                with QSignalBlocker(ui.tree):
                    ui.tree.clearSelection()
                    item.setSelected(True)
                ui.select_geometry()
        menu.popup(ui.tree.viewport().mapToGlobal(point))

    ui.tree.setContextMenuPolicy(Qt.CustomContextMenu)
    ui.tree.customContextMenuRequested.connect(context)
