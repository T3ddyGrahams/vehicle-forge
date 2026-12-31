"""Shared inspection entry points for editable parts and native donor evidence."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from design import S
from material_controls import label, menu
from motion_panel import edit
from project_sections import Page


def _action(body, title, action, tip):
    control = QPushButton(title)
    control.setToolTip(tip)
    control.clicked.connect(lambda: action())
    body.addWidget(control)
    return control


def compare_action(ui, body, layer, title):
    from donor_controls import select
    from donor_overlays import EXPLANATIONS
    return _action(body, title, lambda:select(ui, layer=layer),
                   "Inspect the current donor without applying any changes. " + EXPLANATIONS[layer])


def wheel_summary(cfg, parts):
    """Report source dimensions without guessing an unknown authoring scale."""
    measurements=cfg.get("wheel_measurements")
    if not isinstance(measurements,dict):return []
    rows=[]
    for axle,pair in (("Front",("lf","rf")),("Rear",("lr","rr"))):
        values={}
        for side,corner in zip(("left","right"),pair):
            item=measurements.get(corner)
            if isinstance(item,dict):
                r,w=item.get("radius"),item.get("width")
                if all(type(x) in (float,int) and x>0 for x in (r,w)):
                    values[side]=f"{2*r:.3g} × {w:.3g}"
        if len(values)==2 and values["left"]==values["right"]:
            rows.append((axle,values["left"]))
        else:
            rows.extend((axle+" "+side,value) for side,value in values.items())
    return [("Source size","Diameter × width"),*rows] if rows else []


class GlassInspector:
    """Lend the existing colour control to this page. There is only one undo path."""

    def __init__(self, ui, body):
        self.ui = ui
        self.editor = ui.material_editor
        self.surface = menu("Find a window material", searchable=True)
        self.surface.activated.connect(self.select)
        self.tint = self.editor.controls["baseColorFactor"]
        self.home = self.tint.parentWidget().layout()
        self.position = self.home.indexOf(self.tint)
        self.mount = QWidget()
        self.slot = QVBoxLayout(self.mount)
        self.slot.setContentsMargins(0, 0, 0, 0)
        self.slot.setSpacing(S)
        body.addWidget(label("Tint and transparency", "eyebrow"))
        body.addWidget(self.surface)
        body.addWidget(self.mount)
        self.description = label()
        body.addWidget(self.description)
        self.details = _action(body, "Open material settings…", self.materials,
                               "Inspect this glass material’s textures and shader in Materials.")
        body.addWidget(label("Window movement", "eyebrow"))
        self.info = label()
        body.addWidget(self.info)
        self.edit = _action(body, "Assign window geometry…", self.assign,
                            "Choose a source window, centre or collision guide. Recompile for the game.")
        link=compare_action(ui, body, "glass", "Check windows in 3D…")
        link.setToolTip("See how each pane moves. Breaking glass needs a separate pane and a compatible donor.")
        body.addStretch()

    def release(self):
        if self.slot.indexOf(self.tint) >= 0:
            self.home.insertWidget(self.position, self.tint)
            self.tint.setEnabled(True)
            self.tint.show()

    def assign(self):
        edit(self.ui, role="windscreen")
        self.refresh()

    def materials(self):
        self.ui.navigate(Page.MATERIALS)

    def select(self, index):
        i = self.surface.itemData(index)
        if i is not None and 0 <= i < len(self.ui.view.rows):
            self.ui.show_material(i)

    def refresh(self):
        if self.ui.active_section != Page.GLASS:
            return
        ui = self.ui
        with QSignalBlocker(self.surface):
            self.surface.clear()
            for index, row in enumerate(ui.view.rows):
                if row["role"] == "glass":
                    self.surface.addItem(ui.material.itemIcon(index), ui.material.itemText(index), index)
            self.surface.setCurrentIndex(max(0, self.surface.findData(self.editor.index)))
        present = self.surface.count() > 0
        self.details.setVisible(present)
        self.mount.setVisible(present)
        self.surface.setVisible(present)
        if present:
            if self.surface.currentData() != self.editor.index:
                self.select(self.surface.currentIndex())
            if self.slot.indexOf(self.tint) < 0:
                self.slot.addWidget(self.tint)
                self.tint.show()
            self.tint.setEnabled(not self.editor.comparing and not ui.p["config"].get("retain_donor_windows"))
        message = "Select Edited to change the tint." if self.editor.comparing else "Affects all windows with this material."
        self.description.setText(message if present else "Assign a glass material first.")
        cfg = ui.p["config"]
        retained = cfg.get("retain_donor_windows")
        self.edit.setEnabled(not retained)
        self.info.setText("This project keeps the donor windows." if retained else "")
        self.info.setVisible(bool(retained))
        if retained and present:self.description.setText("Choose imported windows in Donor Vehicle to edit the tint.")


class DamageInspector:
    def __init__(self, ui, body):
        self.ui = ui
        body.addWidget(label("Collision geometry", "eyebrow"))
        self.info = label()
        body.addWidget(self.info)
        self.edit = _action(body, "Edit hull and collision guides…", self.assign,
                            "Choose the chassis guide or part bounds. Recompile to use these collision settings.")
        compare_action(ui, body, "collision", "Inspect collision hulls in 3D…")
        body.addWidget(label("Deformation and attachments", "eyebrow"))
        compare_action(ui, body, "damage", "Check deformation in 3D…").setToolTip(
            "See which surfaces can bend. Check detachment and repair in game.")
        compare_action(ui, body, "outside", "Find unsupported geometry…")
        _action(body, "Review moving parts", lambda:ui.navigate(Page.ANIMATIONS),
                "Check hinges and attachments in Doors & Panels.")
        _action(body, "Review breakable windows", lambda:ui.navigate(Page.GLASS),
                "Review individual window bindings in Glass.")
        body.addStretch()

    def assign(self):
        edit(self.ui, role="chassis")
        self.refresh()

    def refresh(self):
        cfg = self.ui.p["config"]
        settings = cfg.get("articulation", {})
        retained = cfg.get("retain_donor_windows")
        self.edit.setEnabled(not retained)
        if retained:
            message = "Legacy donor profile. Review retained parts in Donor."
        elif settings.get("collision") == "original":
            message = "Original donor bounds"
        else:
            count = len(settings.get("colliders", {}))
            message = f"Custom guides    {count}" if count else "Fitted to the body"
        self.info.setText(message)
