"""Source lighting workspace. Overrides are deliberately separate from native materials."""
from copy import deepcopy
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QPushButton, QCheckBox, QMessageBox, QDialogButtonBox)
from emitter_panel import choices, light_name
from lighting_controls import form, number
from vehicle_lighting import diagnostics, ROLES, joint_name
from lamp_preview import combined_turn, editable_lamps, rear_tone
from transform_view import TransformView
from viewport import scene, affine, preview_config


def guide_color(lamp, state):
    """Show a shared stop/turn emitter once in either function's guide."""
    kind = lamp["role"]
    if kind in ("ignore", "review"):
        return None
    turn = combined_turn(lamp)
    indicator = kind == "indicator" or bool(turn)
    if state not in ("all", kind) and not (indicator and
            state in ("indicator", "hazards", lamp["side"] + " indicator")):
        return None
    if kind == "brake" or rear_tone(lamp) == "red":
        return (1., .03, .01)
    return {"tail": (.6, .05, .01), "indicator": (1., .55, .04)}.get(kind, (.85, .94, 1.))


def edit(ui):
    cfg = ui.p["config"]
    ui.lighting.refresh()
    saved = cfg.get("light_preview", {})
    dialog = QDialog(ui)
    dialog.setWindowTitle("Light guides")
    area = dialog.screen().availableGeometry()
    dialog.resize(min(1040, int(area.width() * .94)), min(660, int(area.height() * .90)))
    layout = QVBoxLayout(dialog)
    hint = QLabel("Drag an axis to move the light. Turn the green ring to aim.")
    hint.setToolTip("Positions use the original model units. Beam width, colour and range are guides only.")
    layout.addWidget(hint)
    view = TransformView()
    view.selection_style = ui.view.selection_style
    view.part_keys = []
    view.allow_yaw = True
    dialog.finished.connect(dialog.deleteLater)
    frame = []
    view.set_source(ui.p["source"],ui.doc,ui.data,ui.say)
    dialog.finished.connect(view.cleanup)
    view.parts, dims = scene(ui.doc, ui.data, preview_config(cfg, 0), 0, frame=frame, keys=view.part_keys)
    view.rows = ui.view.rows
    view.basis = np.asarray(affine({"rotation":cfg["orientation"]}))[:3,:3]*3.1/max(dims)
    origin = (frame[0]+frame[1])*.5*3.1/max(dims)
    layout.addWidget(view, 1)
    select, role, mode, source = (QComboBox() for _ in range(4))
    for kind in ROLES:
        role.addItem(light_name(kind), kind)
    for name, kind in (("All lights", "all"), ("Lights off", "off")):
        mode.addItem(name, kind)
    for kind in ROLES[2:]:
        mode.addItem(light_name(kind), kind)
    for kind in ("left indicator", "right indicator", "hazards"):
        mode.addItem(kind.capitalize(), kind)
    role.setToolTip("Change the function in the preview only.")
    night = QCheckBox("Night")
    names = {}
    surfaces = {}
    for i, node in enumerate(ui.doc["nodes"]):
        if "mesh" not in node:
            continue
        mesh = ui.doc["meshes"][node["mesh"]]
        for j, prim in enumerate(mesh["primitives"]):
            mat = ui.doc["materials"][prim["material"]] if "material" in prim else {}
            key = f"{i}:{j}"
            parts = [obj.get("name") for obj in (mat, mesh, node) if obj.get("name")]
            names[key] = parts[0] if parts else "Surface"
            surfaces[key] = "\n".join([*dict.fromkeys(parts), key])
    for key, name in choices(names):
        source.addItem(name, key)
        source.setItemData(source.count() - 1, surfaces[key], Qt.ToolTipRole)
    for widget in (select, source):
        widget.setMinimumContentsLength(12)
        widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        widget.currentIndexChanged.connect(
            lambda _index, box=widget: box.setToolTip(box.currentData(Qt.ToolTipRole) or ""))
    source.setToolTip(source.currentData(Qt.ToolTipRole) or "")
    native = QCheckBox("Export matched positions")
    native.setToolTip("Apply manual positions to lights with a unique matching attachment.")
    native.setChecked(bool(cfg.get("light_positions")))
    aim = QCheckBox("Export selected headlight aim")
    aim.setToolTip("Apply both angles to this headlight when available.")
    flags = QHBoxLayout()
    flags.addWidget(native)
    flags.addWidget(aim)
    layout.addLayout(flags)
    rows = []
    for components in (("X","Y","Z"),("Yaw","Pitch")):
        strip = QHBoxLayout()
        layout.addLayout(strip)
        for axis in components:
            angular = axis in ("Yaw","Pitch")
            limit = (90 if axis=="Pitch" else 360) if angular else 1.e8
            holder = QVBoxLayout()
            strip.addLayout(holder)
            tip = ("Angles in degrees. Select Export selected headlight aim to save them in the game."
                   if angular else "Position in model units. Select Export matched positions to save it in the game.")
            control = number(form(holder),axis,(-limit,limit),1 if angular else float(max(dims))*.001,
                             "°" if angular else "",0.,tip,decimals=2 if angular else 7)
            rows.append(control)
    fields = [r.field for r in rows[:3]]
    angles = [r.field for r in rows[3:]]
    active_change = None
    undo, redo = [], []
    included = set(saved.get("include", []))
    def automatic():
        lamps = editable_lamps(ui, included)
        for lamp in lamps.values():
            lamp.setdefault("confidence","assigned")
            lamp["front"] = lamp["yaw"] == 0 and lamp["role"] not in ("tail","brake","reverse")
            lamp["binding"] = joint_name(lamp)
            lamp["native_aim"] = False
            lamp["yaw"] = lamp.get("aim",0. if lamp["front"] else 180.)
            lamp.setdefault("pitch",0.)
        return lamps

    note = QLabel()
    note.setWordWrap(True)
    layout.addWidget(note)
    lamps = automatic()
    defaults = deepcopy(lamps)
    for k, override in saved.get("changes", {}).items():
        if k in lamps and override["role"] in ROLES:
            vec = np.array([*override["position"],override["yaw"]],float)
            if vec.shape == (4,) and np.all(np.isfinite(vec)):
                pitch = float(override.get("pitch",lamps[k]["pitch"]))
                if np.isfinite(pitch):
                    lamps[k]["pitch"] = pitch
                lamps[k].update(position=vec[:3].tolist(), yaw=float(vec[3]), role=override["role"])

    # An existing native setting takes priority over a stale preview.
    for k, point in cfg.get("light_positions",{}).items():
        if k in lamps:
            lamps[k]["position"] = list(point)

    for k, angles_saved in cfg.get("headlamp_aim",{}).items():
        if k in lamps and (lamps[k]["binding"] or "").startswith("headlight_"):
            lamps[k].update(native_aim=True,yaw=angles_saved[0],pitch=angles_saved[1])

    def render():
        aim.setEnabled(False)
        view.lines = []
        view.targets = {}
        view.night = night.isChecked()
        view.selected = select.currentData()
        for control in rows:
            control.setEnabled(view.selected in lamps)
        note.setText("Choose a surface to add a light.")
        note.setToolTip("")
        for key, lamp in lamps.items():
            pos = np.asarray(lamp["position"]) @ view.basis - origin
            kind = lamp["role"]
            if key == view.selected:
                role.setCurrentIndex(role.findData(kind))
                binding = lamp["binding"]
                aim.setEnabled((binding or "").startswith("headlight_"))
                aim.blockSignals(True)
                aim.setChecked(lamp["native_aim"])
                aim.blockSignals(False)
                function = ("Combined brake and red rear indicator. " if combined_turn(lamp) else
                            "Rear indicator ("+rear_tone(lamp)+"). " if rear_tone(lamp) else "")
                note.setText(function + ("Export needs one matching attachment." if binding else
                                         "Preview only. No matching attachment."))
                note.setToolTip((binding + "\n" if binding else "") +
                                "Only checked options affect the game. Function changes stay in this preview.")
                base = defaults.get(key,lamp)
                initial = [*base["position"],base["yaw"],base["pitch"]]
                values = [*lamp["position"],lamp["yaw"],lamp["pitch"]]
                for i,control in enumerate(rows):
                    control.set_value(values[i])
                    control.set_reset(initial[i])
                    if i<3:
                        radius = max(1.e-6,float(max(dims))*.1)
                        control.set_slider_range(initial[i]-radius,initial[i]+radius)
                view.targets[key] = pos
            rgb = guide_color(lamp, mode.currentData())
            if rgb is None:
                continue
            view.targets[key] = pos
            yaw,pitch = np.radians([lamp["yaw"],lamp["pitch"]])
            side = np.array([np.cos(yaw),0,np.sin(yaw)])
            axis = np.array([np.sin(yaw)*np.cos(pitch),np.sin(pitch),-np.cos(yaw)*np.cos(pitch)])
            up = np.cross(side,axis)
            length = {"high":1.2,"low":.7}.get(kind,.25)
            circle = np.linspace(0,2*np.pi,17)[:,None]
            rays = (axis+.21*(side*np.cos(circle)+up*np.sin(circle))) @ view.basis
            ring = pos + length*rays/np.linalg.norm(axis @ view.basis)
            view.lines.extend((rgb,a,b) for a,b in zip(ring,ring[1:]))
            view.lines.extend((rgb,pos,end) for end in ring[:-1:4])
        view.update()

    def refresh(key=None):
        select.blockSignals(True)
        select.clear()
        labels = {k: light_name("combined" if combined_turn(lamp) else lamp["role"], lamp["side"])
                  for k, lamp in lamps.items()}
        for k, name in choices(labels):
            lamp = lamps[k]
            select.addItem(name, k)
            select.setItemData(select.count() - 1, f"{lamp['label']}\n{k}\nConfidence   {lamp['confidence']}",
                               Qt.ToolTipRole)
        select.setCurrentIndex(max(0,select.findData(key)))
        select.blockSignals(False)
        select.setToolTip(select.currentData(Qt.ToolTipRole) or "")
        role.setEnabled(bool(lamps))
        render()

    def snapshot():
        return deepcopy(lamps), included.copy()

    def begin():
        nonlocal active_change
        active_change = snapshot()

    def cancel():
        nonlocal active_change, lamps, included
        if active_change is not None:
            lamps,included = active_change
            active_change = None
            render()

    def finish():
        nonlocal active_change
        if active_change is not None:
            before, active_change = active_change, None
            change(before)

    for control in rows:
        control.begin.connect(begin)
        control.cancelled.connect(cancel)
        control.finish.connect(finish)

    def change(old):
        if active_change is None and old != (lamps,included):
            undo.append(old)
            redo.clear()
        render()

    def history(forward=False):
        nonlocal lamps, included
        stack = redo if forward else undo
        if stack:
            (undo if forward else redo).append(snapshot())
            lamps, included = stack.pop()
            refresh(view.selected)

    def read():
        lamp = lamps[view.selected]
        return np.array([*lamp["position"],lamp["yaw"]])

    def write(vec, _):
        lamps[view.selected].update(position=vec[:3].tolist(),yaw=float(vec[3]) if abs(vec[3])<=360 else float(vec[3]) % 360)
        render()

    def record(vec):
        old = snapshot()
        old[0][view.selected].update(position=vec[:3].tolist(),yaw=float(vec[3]))
        change(old)

    def nudge(i, sign):
        old = read()
        new = old.copy()
        new[i] += sign*(view.degrees if i==3 else view.snap)
        write(new,False)
        record(old)

    for i,field in enumerate(fields):
        def set_coordinate(value, axis=i):
            if view.selected in lamps:
                old = active_change or snapshot()
                lamps[view.selected]["position"][axis] = value
                change(old)
        field.valueChanged.connect(set_coordinate)

    for field,name in zip(angles,("yaw","pitch")):
        def set_angle(value, axis=name):
            if view.selected in lamps:
                old = active_change or snapshot()
                lamps[view.selected][axis] = value
                change(old)
        field.valueChanged.connect(set_angle)

    def set_native_aim(enabled):
        if view.selected in lamps:
            old = snapshot()
            lamps[view.selected]["native_aim"] = enabled
            change(old)
    aim.toggled.connect(set_native_aim)

    def assign():
        old = snapshot()
        lamps[view.selected]["role"] = role.currentData()
        change(old)
        refresh(view.selected)

    def scan(reset=False, add=False):
        old = snapshot()
        if reset:
            included.clear()
            lamps.clear()
        if add and source.currentData():
            included.add(source.currentData())
        found = automatic()
        defaults.update(deepcopy(found))
        for k, lamp in found.items():
            lamps.setdefault(k,lamp)
        change(old)
        match = next((k for k in found if k.startswith(str(source.currentData())+":")),None)
        if add and not match:
            QMessageBox.warning(dialog,"Lighting","No visible triangles in the active scene for this selection.")
        refresh(match if add else view.selected)

    def mirror():
        if not lamps:
            return
        lamp = lamps[view.selected]
        peers = [other for other in lamps.values() if other["side"] != lamp["side"]
                 and other["front"] == lamp["front"] and "center" not in (other["side"],lamp["side"]) and other["role"] == lamp["role"]]
        if len(peers)!=1 or lamp["role"] in ("review","ignore"):
            QMessageBox.information(dialog,"Mirror","Assign the same role to one left and one right group first.")
            return
        old = snapshot()
        x,y,z = lamp["position"]
        mid = (origin @ np.linalg.inv(view.basis))[0]
        peers[0].update(position=[2*mid-x,y,z],yaw=(-lamp["yaw"]) % 360,pitch=lamp["pitch"],
                        native_aim=lamp["native_aim"] and (peers[0]["binding"] or "").startswith("headlight_"))
        change(old)

    view.read_value,view.write_value,view.record = read,write,record
    view.nudge,view.history,view.pick = nudge,history,lambda k:select.setCurrentIndex(select.findData(k))
    def select_surface(index):
        pair = tuple(map(int, source.itemData(index).split(":")))
        view.focus = ("primitive", pair)
        view.update()

    source.activated.connect(select_surface)
    select.currentIndexChanged.connect(render)
    role.activated.connect(assign)
    mode.currentIndexChanged.connect(render)
    night.toggled.connect(render)
    for items in ((select,role,mode,night),(source,("Add surface",lambda:scan(add=True))),
                  (("Detect lights",scan),("Reset to automatic",lambda:scan(reset=True)),
                   ("Mirror",mirror),("Undo",history),("Redo",lambda:history(True)),
                   ("Check preview",lambda:QMessageBox.information(dialog,"Lighting","\n".join(diagnostics(lamps)))))):
        row = QHBoxLayout()
        layout.addLayout(row)
        for item in items:
            if isinstance(item,tuple):
                button = QPushButton(item[0])
                button.clicked.connect(item[1])
                row.addWidget(button)
            else:
                if item is not night:
                    label = QLabel({select:"Light", role:"Function", mode:"Preview", source:"Surface"}[item])
                    label.setBuddy(item)
                    row.addWidget(label)
                row.addWidget(item, 1 if item is select or item is source else 0)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    refresh()
    if dialog.exec():
        base = automatic()
        changes = {k:{field:l[field] for field in ("role","position","yaw","pitch")}
                   for k,l in lamps.items() if l!=base.get(k)}
        manual = {k:v["position"] for k,v in changes.items()
                  if k in base and v["position"]!=base[k]["position"]}
        if not native.isChecked():
            manual.clear()
        manual.update({k:v for k,v in cfg.get("light_positions",{}).items() if k not in base})
        if manual:
            cfg["light_positions"] = manual
        else:
            cfg.pop("light_positions",None)
        directions = {k:[l["yaw"],l["pitch"]] for k,l in lamps.items() if l["native_aim"]}
        directions.update({k:v for k,v in cfg.get("headlamp_aim",{}).items() if k not in base})
        if directions:
            cfg["headlamp_aim"] = directions
        else:
            cfg.pop("headlamp_aim",None)
        if changes or included:
            cfg["light_preview"] = dict(include=sorted(included), changes=changes)
        else:
            cfg.pop("light_preview",None)
        if getattr(ui.view,"simulator",None):
            ui.view.simulator.refresh(True)
