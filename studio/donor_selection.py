"""Explicit donor and moving panel selection for model imports and open projects."""
from copy import deepcopy
from functools import partial

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressDialog, QVBoxLayout,
                               QScrollArea, QWidget)
from design import S, M, disclosure, icon
import project
from complex_drawable import parts, scene_nodes
from donor_profiles import require
from panels import JOINTS, alignment


ROLES = {"door_left": "Left front door", "door_right": "Right front door",
         "hood": "Hood", "trunk": "Trunk"}


def donor_box():
    box = QComboBox()
    for key in ("phoenix", "deviant", "schafter3", "italirsx"):
        title={"italirsx":"Itali RSX","schafter3":"Schafter3"}.get(key,key.title())
        box.addItem(title + (" (experimental)" if key!="phoenix" else ""), key)
        box.setItemData(box.count()-1,"Game version 1.0.2.1",Qt.ToolTipRole)
    return box


def choices(doc, config):
    """Keep selectors in source coordinates even when guides were filtered out."""
    result = []
    for i, _, wheel in scene_nodes(doc, config)[0]:
        if wheel:
            continue
        node = doc["nodes"][i]
        mesh = doc["meshes"][node["mesh"]]
        indices = mesh.get("_source_primitives", range(len(mesh["primitives"])))
        if not indices:
            continue
        name = node["name"]
        result.append((name, [{"node": name}]))
        if len(indices) > 1:
            for j in indices:
                result.append((f"{name} (surface {j})", [{"node": name, "primitive": j}]))
    return sorted(result, key=lambda item: item[0].casefold())


def check_hinges(doc, data, cfg, donor):
    """Catch a wrong side, missed pivot or bad axle fit before accepting the selection."""
    from reference_data import reference
    _, ref = reference(donor + "_hi.zft")
    pivots = {b["name"]: b["pivot"] for b in ref["drawable"]["skeleton"]}
    owners = {}
    bounds = []
    for points, *_ in parts(doc, data, cfg, ref, 0, panel_sections=owners):
        vertices = np.asarray(points)
        bounds.append((vertices.min(0), vertices.max(0)))
    for role in cfg["panels"]:
        if not owners.get(role):
            raise ValueError("Missing geometry for " + role)
        alignment(role, pivots[JOINTS[role]], [bounds[i] for i in owners[role]])


def candidate(original, donor, panels, doc, data):
    """Validate on a copy. Never clear a conflicting override to force a fit."""
    require(donor)
    p = deepcopy(original)
    p.pop("donorPending",None)
    # This is the explicit legacy panel editor. Never retain a different
    # owner's recommendation or activate its accessory selectors.
    if "donorSelection" in p:
        from donor_matching import configure
        from donor_profiles import requested_wheels
        p=configure(p,donor,dict(mode="manual", wheelMode=requested_wheels(p["config"])))
    cfg, fit = p["config"], p["fit"]
    if donor != p["template"] or "donor" in cfg:
        cfg["donor"] = donor
    p["template"] = donor
    if donor in ("schafter3","italirsx"):
        fit["private_handling_info"]=True
        cfg.setdefault("apply_seat_anchors",False)
        cfg.setdefault("cabin", {"mode": "auto"})
    if donor == "deviant":
        missing = [title for role, title in ROLES.items() if not panels.get(role)]
        if missing:
            raise ValueError("Assign " + ", ".join(missing) +
                             ". A fused body needs separate surfaces or Phoenix.")
        cfg["panels"] = deepcopy(panels)
        cfg["retain_donor_windows"] = True
        fit["private_handling_info"] = True
    if donor == "deviant" or donor != original["template"]:
        project.validate(p, source_only=True)
        project.native_build_inputs(donor, retained=cfg.get("retain_donor_windows", False))
        if cfg.get("panels"):
            check_hinges(doc, data, cfg, donor)
    return p


class DonorDialog(QDialog):
    def __init__(self, owner, original, doc, data, *, initial=None, importing=False):
        super().__init__(owner)
        self.original, self.doc, self.data = original, doc, data
        self.setWindowTitle("Create vehicle" if importing else "Choose a donor")
        self.setWindowIcon(icon("donor"))
        area = self.screen().availableGeometry()
        self.resize(min(575, area.width()-48), min(418 if importing else 335, area.height()-70))
        panel = QVBoxLayout(self)
        panel.setContentsMargins(M, M, M, M)
        panel.setSpacing(S)
        heading=QLabel("Choose a donor", objectName="head")
        heading.setToolTip("Use Compare donors in the editor for all vehicles and fit measurements.")
        panel.addWidget(heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = self.form = QFormLayout(body)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setContentsMargins(0, S, S, S)
        scroll.setWidget(body)
        panel.addWidget(scroll, 1)
        self.fields = {}
        if importing:
            for key, label in (("name", "Display name"), ("manufacturer", "Manufacturer")):
                self.fields[key] = QLineEdit(original[key])
                form.addRow(label, self.fields[key])
            advanced=QVBoxLayout()
            form.addRow(advanced)
            extras=disclosure(advanced,"Model details")
            details=QFormLayout()
            extras.addLayout(details)
            self.fields["model"] = QLineEdit(original["model"])
            self.fields["model"].setToolTip("Unique model ID used by the game.")
            details.addRow("Model ID",self.fields["model"])
            details.addRow("Meshes",QLabel(str(len(doc["meshes"]))))
            details.addRow("Materials",QLabel(str(len(doc.get("materials",[])))))
        self.donor = donor_box()
        self.donor.setPlaceholderText("Select a donor")
        self.donor.setToolTip("Use Compare donors in the editor for the full list and measured fit.")
        self.donor.setCurrentIndex(self.donor.findData(initial or original["template"]))
        form.addRow("Donor", self.donor)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        form.addRow(self.hint)
        self.panel_boxes = {}
        options = choices(doc, original["config"])
        for role, label in ROLES.items():
            box = QComboBox()
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.addItem("Choose a surface…", None)
            for title, selection in options:
                box.addItem(title, selection)
            saved = original["config"].get("panels", {}).get(role)
            if saved:
                index = next((i for i in range(box.count()) if box.itemData(i) == saved), None)
                if index is None:
                    box.addItem("Saved selection", saved)
                    box.setItemData(box.count()-1,f"{len(saved)} assigned surfaces",Qt.ToolTipRole)
                    index = box.count() - 1
                box.setCurrentIndex(index)
            form.addRow(label, box)
            self.panel_boxes[role] = box
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.confirm = buttons.button(QDialogButtonBox.Ok)
        self.confirm.setText("Create vehicle" if importing else "Use profile")
        self.confirm.setObjectName("primary")
        panel.addWidget(buttons)
        self.donor.currentIndexChanged.connect(self.update_fields)
        self.update_fields()

    def update_fields(self):
        deviant = self.donor.currentData() == "deviant"
        self.confirm.setEnabled(self.donor.currentData() is not None)
        self.hint.setVisible(self.confirm.isEnabled())
        self.hint.setText(
            "Select four separate parts. This uses donor wheels, donor glass and default handling."
            if deviant else "Fixed body with donor wheels and separate handling."
            if self.donor.currentData() in ("schafter3","italirsx") else
            "Fixed body. Your part assignments and handling settings are kept.")
        self.hint.setToolTip("Studio prepares this donor when needed." if deviant else "")
        for box in self.panel_boxes.values():
            self.form.setRowVisible(box, deviant)

    def accept(self):
        if self.donor.currentData() is None:
            self.donor.setFocus()
            return
        p = deepcopy(self.original)
        for key, field in self.fields.items():
            if field.isModified():
                p[key] = field.text().strip()
                p.setdefault("identityOrigins", {})[key] = "User"
        try:
            panels = {key: box.currentData() for key, box in self.panel_boxes.items()}
            donor=self.donor.currentData()
            if donor!="phoenix" and self.isVisible():
                from resource_dialog import Work
                progress=QProgressDialog("Checking the fit…",None,0,0,self)
                progress.setWindowTitle("Preparing "+self.donor.currentText())
                progress.setWindowModality(Qt.WindowModality.WindowModal)
                progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint,False)
                progress.setCancelButton(None)
                progress.setMinimumDuration(0)
                # Keep Qt owners out of the task. Capturing the dialog here can
                # destroy it while Qt is processing deferred worker deletion.
                worker = Work(self, partial(candidate, p, donor, panels, self.doc, self.data))
                worker.finished.connect(progress.accept)
                worker.start()
                progress.exec()
                worker.wait()
                worker.deleteLater()
                progress.deleteLater()
                if worker.error:
                    raise ValueError(worker.error)
                self.selection = worker.result
            else:
                self.selection = candidate(p, donor, panels, self.doc, self.data)
        except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
            QMessageBox.warning(self, "Check the donor fit", str(exc))
            return
        super().accept()
