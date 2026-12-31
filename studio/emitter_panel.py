"""Direct editing of compiler-owned lamp anchors in the source viewport."""
from collections import Counter
from copy import deepcopy

from PySide6.QtCore import Qt

import numpy as np
from PySide6.QtWidgets import QWidget, QLabel, QCheckBox
from lighting_controls import button, caption, column, combo, form, lamp_label, number, row, section
from vehicle_scene import affine
from vehicle_lighting import bindings
from lamp_pose import beam_rotation
from emitter_layout import OPTIONAL, layout, effective


def light_name(kind, side=""):
    """Human names in the three inspectors. Keep switching codes as item data."""
    label = {"combined": "Brake light and indicator", "review": "Check assignment",
             "ignore": "Excluded", "indicator": "Indicator", "mixed": "Multiple functions"}.get(kind)
    if not label:
        label = lamp_label(kind)
    if side in ("left", "right", "center"):
        prefix = "Centre" if side == "center" else side.capitalize()
        if label not in ("Interior", "Licence plate"):
            return prefix + " " + label.lower()
    return label


def choices(labels):
    """Distinguish repeated lights without exposing mesh IDs as their names."""
    count = Counter(labels.values())
    index = Counter()
    for key, label in labels.items():
        index[label] += 1
        yield key, label if count[label] == 1 else f"{label} {index[label]}"


def attachment_name(name):
    from lamp_simulation import indicator_pose
    indicator = indicator_pose(name)
    if indicator:
        side, yaw = indicator
        return light_name("front" if not yaw else "rear" if yaw == 180 else "side", side)
    if name in OPTIONAL:
        return light_name(*OPTIONAL[name])
    stem, _, suffix = name.rpartition("_")
    kind = {"headlight":"low", "headlight_hi":"high", "brakelight":"brake",
            "taillight":"tail", "reversinglight":"reverse"}.get(stem)
    side = {"l":"left", "r":"right"}.get(suffix)
    return light_name(kind, side) if kind else "Additional light"


def anchors(host, *, evidence=None, automatic=None):
    """Match the compiler's lamp pass, including exclusions and cover priority."""
    from automotive import plan
    import reference_data
    from complex_drawable import scene_instances
    from lamp_preview import detect, donor_key, switched
    cfg = host.p["config"]
    doc = host.doc
    rows = plan(doc, cfg.get("material_overrides"))
    data, mid, automatic = detect(host, rows, automatic)
    lamps, regions = data["lamps"], data["regions"]
    placement = bones = switches = None
    donor = donor_key(host.p)
    if donor and reference_data.settings().is_file():
        try:
            path, ref = reference_data.reference(donor+".zft")
            placement = np.asarray(scene_instances(doc, cfg, ref, placement_only=True))
            bones = ref["drawable"]["skeleton"]
        except (ValueError, KeyError, OSError):
            if evidence is None or host.lod.currentIndex():
                raise
            # The source preview can still estimate positions without donor data.
            placement = None
    mapping = bindings(lamps, rows, bones, regions, offline=bones is None)
    if bones is not None:
        switches = switched(host, rows, mapping, data, automatic, path, ref)
    for pair, _, ids, item in data["edits"].values():
        if item["role"] == "ignore":
            for vertex in ids:
                mapping.get(pair, {}).pop(vertex, None)
    if evidence is not None:
        evidence.update(data, led=data["leds"], switches=switches)
    records = layout(doc, cfg, lamps, regions, mapping, bones, placement, data["bounds"],
                     emitters=data["all_emitters"], switches=switches)
    return records, mid, placement


class EmitterPanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.view = host.view
        self.placement = None
        self.saved = None
        self.project = None
        self.key = None
        self.undo, self.redo = [], []
        self.records = {}
        self.panel = None
        self.sliding = False
        box = column(self)
        self.combo = combo("Light position","Select a light or click its marker on the model.")
        box.addWidget(self.combo)
        self.combo.currentIndexChanged.connect(self.render)
        self.origin_note = caption(box)
        self.active = QCheckBox("Use edits")
        self.active.setToolTip("Use the saved position and aim. Turn off to keep the edits without applying them.")
        self.active.toggled.connect(self.toggle)
        self.mirror = QCheckBox("Mirror edits")
        self.mirror.setToolTip("Copy new edits to the matching light on the other side.")
        row(box,self.active,self.mirror)
        self.fields, self.controls = [], []
        grid = form(box)
        self.aim_header,aim = section(box,"Aim",True)
        self.aim_header.hide()
        angles = form(aim)
        for i,axis in enumerate(("X","Y","Z","Yaw","Pitch")):
            limit = (1e8,1e8,1e8,360,90)[i]
            tip = ("Exported position in oriented source units. The fitted displacement must stay within 0.5 m."
                   if i<3 else "Exported headlamp rotation. Check the projected beam in game.")
            control = number(grid if i<3 else angles,axis,(-limit,limit),.01 if i<3 else 1,"" if i<3 else "°",0.,
                             tip,decimals=6 if i<3 else 2,on_reset=lambda index=i:self.reset_field(index))
            control.field.setAccessibleName("Native lamp "+axis)
            control.begin.connect(self.begin)
            control.finish.connect(self.finish)
            control.cancelled.connect(self.cancel)
            control.field.valueChanged.connect(lambda value,index=i:self.set_field(index,value))
            self.controls.append(control)
            self.fields.append(control.field)
        self.note = caption(box)
        self.reset = button("Restore","Reset selected position and aim to automatic.",
                            self.reset_selected,"reset")
        self.help, help_box = section(box,"Moving a light",accessory=self.reset)
        self.source_note = caption(help_box)
        help_text = QLabel("Drag an axis or plane to move a light. Green turns, blue tilts.\n"
                           "Ctrl to snap, Shift for fine adjustments, F to frame.\n"
                           "Save and recompile to apply changes. XYZ uses model units. "
                           "Cone width and range are guides. Extra positions depend on the donor. "
                           "Check independent switching in game.")
        help_text.setWordWrap(True)
        help_box.addWidget(help_text)

    def start(self):
        h,v = self.host,self.view
        if not h.p or getattr(v,"lighting",None) is None:
            return
        if h.lod.currentIndex():
            h.lod.setCurrentIndex(0)
            return
        self.cancel()
        v.drag = None
        identity = (id(h.p),str(h.p["config"].get("orientation")),id(h.p["config"].get("lighting")))
        if identity != self.key:
            self.key = identity
            self.project = h.p
            if self.panel is None:
                self.undo.clear()
                self.redo.clear()
            self.mirror.setChecked(False)
        if self.saved is None:
            self.saved = {n:getattr(v,n,None) for n in (
                "pick","read_value","write_value","record","nudge","history","selected",
                "basis","mode","allow_yaw","allow_pitch","axis")}
            v.pick,v.read_value,v.write_value = self.pick,self.read,self.write
            v.record,v.nudge,v.history = self.record,self.nudge,self.history
            v.mode = "move"
            v.axes,v.planes = [],[]
            v.emitter_edit = True
        cfg = h.p["config"]
        low,high = v.source_bounds
        scale = 3.1/max(max(high-low),1e-8)
        v.basis = np.asarray(affine({"rotation":cfg["orientation"]}))[:3,:3]*scale
        self.origin = (low+high)*.5*scale
        key = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.records = {}
        self.problem = "No unique lamp joint. Check the surface assignments."
        try:
            from lamp_preview import source_key
            auto = self.panel.automatic if self.panel and self.panel.token==source_key(h) else None
            self.records,self.mid,self.placement = anchors(h,automatic=auto)
            for k, label in choices({k:attachment_name(v[0]) for k,v in self.records.items()}):
                name, _, link, source = self.records[k]
                self.combo.addItem(label, k)
                detail = "\n".join(filter(None, (name, source, "Linked default" if link else "")))
                self.combo.setItemData(self.combo.count()-1, detail, Qt.ToolTipRole)
        except (ValueError,KeyError,IndexError,OSError,ZeroDivisionError) as exc:
            self.problem = str(exc)
        self.combo.setCurrentIndex(max(0,self.combo.findData(key)))
        self.combo.blockSignals(False)
        self.render()

    def stop(self):
        if self.saved is None:
            return
        v = self.view
        self.cancel()
        v.drag = None
        v.emitter_edit = v.emitter_locked = False
        for n,value in self.saved.items():
            setattr(v,n,value)
        self.saved = None
        v.lines,v.axes,v.planes,v.targets = [],[],[],{}
        v.update()

    def pick(self,key):
        self.combo.setCurrentIndex(self.combo.findData(key))

    def values(self,key):
        cfg = self.project["config"]
        pos,aim = effective(self.records,cfg,key)
        angles = aim if aim is not None else [0.,0.]
        return np.array([*pos,*angles],float)

    def read(self):
        return self.values(self.view.selected)

    def peer(self):
        name = self.records[self.view.selected][0]
        stem,_,side = name.rpartition("_")
        if not stem or not side.startswith(("l","r")):
            return None
        other = stem+"_"+("r" if side.startswith("l") else "l")+side[1:]
        return next((k for k,r in self.records.items() if r[0]==other),None)

    def render(self,*_):
        if self.saved is None:
            return
        v = self.view
        v.selected = key = self.combo.currentData()
        v.targets = {k:self.values(k)[:3]@v.basis-self.origin for k in self.records}
        v.lines = []
        locked = bool(key and self.project["config"].get("inactive_lamp_edits",{}).get(key))
        v.emitter_locked = locked
        v.axes,v.planes = [],[]
        self.active.blockSignals(True)
        self.active.setEnabled(bool(key))
        self.active.setChecked(bool(key and not locked))
        self.active.blockSignals(False)
        directional = bool(key and self.records[key][0].startswith("headlight_"))
        v.allow_yaw = v.allow_pitch = directional and not locked
        if not v.allow_yaw:
            v.mode = "move"
        self.reset.setEnabled(bool(key))
        self.mirror.setEnabled(bool(key and self.peer()))
        values = self.read() if key else np.zeros(5)
        defaults = self.defaults(key) if key else np.zeros(5)
        cfg = self.project["config"]
        modified = any(key in cfg.get(k,{}) for k in ("light_positions","headlamp_aim"))
        origin = ("Inactive" if locked else "Manual" if modified else "Automatic")
        self.origin_note.setVisible(bool(key) and not getattr(self.panel, "_compact", False))
        if key:
            name, _, link, source = self.records[key]
            if not locked and not modified:
                origin = ("Donor position" if source in ("Fitted donor","Optional donor joint") else
                          "Imported position" if source == "Imported joint" else
                          "Linked position" if link else "Automatic")
            detail = self.combo.currentData(Qt.ToolTipRole)
            self.origin_note.setText(origin)
            self.origin_note.setToolTip(detail)
            self.combo.setToolTip(detail)
            self.source_note.setText(name)
            self.source_note.setToolTip(detail)
        else:
            self.source_note.clear()
            self.combo.setToolTip(self.problem)
        for i,control in enumerate(self.controls):
            if i<3:
                scale = 1. if self.placement is None else np.linalg.norm(self.placement[:3,i])
                if scale>0:
                    control.field.setSingleStep(.01/scale)
                    radius = .5/scale
                    control.set_slider_range(defaults[i]-radius,defaults[i]+radius)
            control.setEnabled(bool(key and not locked and (i<3 or v.allow_yaw)))
            control.set_value(values[i])
            control.set_reset(defaults[i])
        self.note.setText(self.problem)
        if key:
            if self.records[key][3]=="Optional donor joint":
                text = "Position only. Check this light in game."
            elif self.placement is None:
                text = "Offline estimate"
            else:
                text = "Move up to 0.5 m from the original position."
            self.note.setText(text)
            help_text = ("Check the attachment when compiling." if self.placement is None else
                         "Matched to the vehicle. Maximum offset is 0.5 m.")
            if not directional:
                help_text += " Only headlights can be aimed."
            self.note.setToolTip(detail + "\n" + help_text)
            if directional:
                rotation,_ = beam_rotation(*self.read()[3:])
                circle = np.linspace(0,2*np.pi,33)
                rays = np.column_stack((.21*np.cos(circle),np.ones(len(circle)),.21*np.sin(circle))) @ rotation
                axes = rays[:,[0,2,1]]*[1,1,-1]
                if self.placement is not None:
                    axes = axes @ np.linalg.inv(self.placement[:3,:3]).T
                pos = v.targets[key]
                ring = pos + (axes@v.basis)/np.linalg.norm(axes[0]@v.basis)
                tint = (.99,.84,.38)
                v.lines.extend((tint,a,b) for a,b in zip(ring,ring[1:]))
                v.lines.extend((tint,pos,b) for b in ring[:-1:4])
        if getattr(v,"simulator",None) and v.simulator.enabled:
            if hasattr(self,"before"):
                v.simulator.relight()
            else:
                v.simulator.refresh()
        v.update()

    def snapshot(self):
        state = {name:deepcopy(self.project["config"].get(name,{}))
                for name in ("light_positions","headlamp_aim")}

        inactive = self.project["config"].get("inactive_lamp_edits")
        if inactive:
            state["inactive_lamp_edits"] = deepcopy(inactive)
        return state

    def toggle(self,enabled):
        self.before = self.snapshot()
        state = deepcopy(self.before)
        switches = state.setdefault("inactive_lamp_edits",{})
        if enabled:
            switches.pop(self.view.selected,None)
        else:
            switches[self.view.selected] = True
        self.apply(state)
        self.record(None)

    def apply(self,state):
        cfg = self.project["config"]
        cfg.pop("inactive_lamp_edits",None)
        for name,value in state.items():
            if value:
                cfg[name] = deepcopy(value)
            else:
                cfg.pop(name,None)
        self.render()

    def history(self,forward=False):
        if self.panel is not None:
            self.panel.history(forward)
            return
        src,dst = (self.redo,self.undo) if forward else (self.undo,self.redo)
        if src:
            key,state = src.pop()
            dst.append((key,self.snapshot()))
            if key in self.records:
                self.pick(key)
            self.apply(state)

    def write(self,vec,remember=False):
        if self.view.emitter_locked:
            return
        if not hasattr(self,"before"):
            self.before = self.snapshot()
            self.initial = self.read()
        state = deepcopy(self.before)
        key = self.view.selected
        peer = self.peer() if self.mirror.isChecked() else None
        values = vec.copy()
        if abs(values[3])>360:
            values[3] = (values[3]+180)%360-180
        values[4] = np.clip(values[4],-90,90)
        for k in (key,peer):
            if k is None or state.get("inactive_lamp_edits",{}).get(k):
                continue
            if k!=key:
                values[0] = 2*self.mid-values[0]
                values[3] *= -1
            if not np.array_equal(vec[:3],self.initial[:3]):
                if self.placement is not None:
                    delta = self.placement[:3,:3]@(values[:3]-self.records[k][1])
                    if np.linalg.norm(delta)>.5:
                        self.note.setText("Keep both lights within 0.5 m of their original positions.")
                        return
                state["light_positions"][k] = values[:3].tolist()
            if self.view.allow_yaw and not np.array_equal(vec[3:],self.initial[3:]):
                state["headlamp_aim"][k] = values[3:].tolist()
        self.apply(state)

    def record(self,old):
        if hasattr(self,"before"):
            if self.before!=self.snapshot():
                change = (self.view.selected,self.before)
                if self.panel is not None:
                    self.panel.remember("anchor",change)
                else:
                    self.undo.append(change)
                    self.redo.clear()
            del self.before
            sim = getattr(self.view,"simulator",None)
            if sim and sim.enabled:
                sim.refresh()

    def cancel(self):
        if hasattr(self,"before"):
            self.apply(self.before)
            del self.before

    def defaults(self,key):
        cfg = self.project["config"]
        base = {name:{k:v for k,v in cfg.get(name,{}).items() if k!=key}
                for name in ("light_positions","headlamp_aim","inactive_lamp_edits")}
        point, aim = effective(self.records,base,key)
        return np.array([*point,*(aim if aim is not None else (0.,0.))])

    def reset_field(self,i):
        if self.saved is None or self.view.selected not in self.records or self.view.emitter_locked:
            return
        self.before = self.snapshot()
        state = deepcopy(self.before)
        name = "light_positions" if i<3 else "headlamp_aim"
        for key in (self.view.selected,self.peer() if self.mirror.isChecked() else None):
            if key not in state[name] or state.get("inactive_lamp_edits",{}).get(key):
                continue
            target = self.defaults(key)
            state[name][key][i if i<3 else i-3] = float(target[i])
            if np.allclose(state[name][key],target[:3] if i<3 else target[3:],rtol=0,atol=1.e-9):
                state[name].pop(key)
        self.apply(state)
        self.record(None)

    def begin(self):
        self.sliding = True

    def finish(self):
        if self.sliding:
            self.sliding = False
            self.record(None)

    def set_field(self,i,value):
        if self.saved is None or self.view.selected not in self.records:
            return
        vec = self.read()
        vec[i] = value
        self.write(vec)
        if self.sliding:
            if abs(self.read()[i]-value)>1.e-6:
                self.controls[i].set_value(self.read()[i])
            return
        self.record(None)
        message = self.note.text()
        self.render()
        self.note.setText(message)

    def nudge(self,i,sign):
        if i>=3 and not self.view.allow_yaw:
            return
        step = self.view.degrees if i>=3 else self.view.snap
        if i<3 and self.placement is not None:
            step /= np.linalg.norm(self.placement[:3,i])
        self.set_field(i,self.read()[i]+sign*step)

    def reset_selected(self):
        self.before = self.snapshot()
        state = deepcopy(self.before)
        for values in state.values():
            values.pop(self.view.selected,None)
            if self.mirror.isChecked():
                values.pop(self.peer(),None)
        self.apply(state)
        self.record(None)
