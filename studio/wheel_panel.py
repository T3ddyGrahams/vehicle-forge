"""Direct wheel-anchor editing in the same oriented frame as the viewport."""
import numpy as np
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QLabel, QPushButton, QWidget, QVBoxLayout, QHBoxLayout, QMessageBox

from design import S, disclosure
from property_controls import NumericField
from project_sections import Page

CORNERS=(("lf","Front left"),("rf","Front right"),("lr","Rear left"),("rr","Rear right"))


class WheelPanel:
    def __init__(self,ui,body):
        self.ui=ui
        self.sheet=QWidget()
        body.addWidget(self.sheet)
        container=disclosure(QVBoxLayout(self.sheet),"Wheel position",True)
        self.sheet.layout().setContentsMargins(0,0,0,0)
        self.sheet.layout().setSpacing(S)
        grid=QGridLayout()
        container.addLayout(grid)
        grid.setContentsMargins(0,0,0,0)
        grid.setSpacing(S)
        grid.setColumnStretch(1,1)
        self.buttons={}
        corners=QGridLayout()
        corners.setSpacing(S)
        grid.addLayout(corners,0,0,1,2)
        for i,(key,title) in enumerate(CORNERS):
            button=QPushButton(title)
            button.setCheckable(True)
            button.setObjectName("sectionTab")
            button.setToolTip("Show and adjust the "+title.lower()+" wheel anchor.")
            button.clicked.connect(lambda _,k=key:ui.view.pick(k))
            corners.addWidget(button,i//2,i%2)
            self.buttons[key]=button
        self.fields=[]
        self.caption=QLabel()
        self.caption.setObjectName("muted")
        self.caption.setToolTip("Changes from the opened position. Move the anchor to adjust fitting. The source mesh stays in place.")
        line=QHBoxLayout()
        line.addWidget(self.caption,1)
        self.side=QPushButton("View side")
        self.side.setObjectName("ghost")
        self.side.setToolTip("Show the selected side of the car, looking straight at the wheel.")
        self.side.clicked.connect(self.view_side)
        line.addWidget(self.side)
        grid.addLayout(line,1,0,1,2)
        for i,(name,axis) in enumerate((("Side","right"),("Height","up"),("Depth","towards the rear"))):
            label=QLabel(name)
            grid.addWidget(label,i+2,0)
            spin=QDoubleSpinBox()
            spin.setRange(-1.e9,1.e9)
            spin.setKeyboardTracking(False)
            field=NumericField(spin,label,reset=0,tip=f"Positive values move the wheel anchor {axis}.")
            grid.addWidget(field,i+2,1)
            self.fields.append(field)
            field.begin.connect(self.begin)
            field.finish.connect(self.finish)
            spin.valueChanged.connect(lambda value,index=i:self.edit(index,value))
        self.sheet.hide()
        self.clear_document()

    def view_side(self):
        if not self.active():return
        from viewport import matching_orbit
        u=self.ui
        index=3 if self.corner.startswith("l") else 5
        u.camera_picker.setCurrentIndex(index)
        u.camera(index)
        v=u.view
        v.yaw,v.pitch=matching_orbit(v.yaw,v.pitch,u.p["config"]["orientation"],fitted=False)
        v.update()

    def confirm_fit(self,wheels,turn,details):
        # Auto-detection itself is safe. Confirm only a change to an existing point or orientation.
        old=self.ui.p["config"].get("wheels",{})
        changed=[title for key,title in CORNERS if old.get(key,{}).get("node") and
                 (old[key]["node"]!=wheels[key]["node"] or
                  not np.allclose(old[key]["point"],wheels[key]["point"],rtol=0,atol=1.e-10))]
        if not turn and not changed:return True
        ask=QMessageBox(self.ui)
        ask.setWindowTitle("Fit wheels")
        ask.setTextFormat(Qt.PlainText)
        ask.setText("Turn the car 180° and replace the wheel positions?" if turn else
                    "Replace the current wheel positions?")
        if changed:ask.setInformativeText("All four wheels" if len(changed)==4 else "\n".join(changed))
        ask.setDetailedText(details)
        apply=ask.addButton("Apply",QMessageBox.AcceptRole)
        cancel=ask.addButton(QMessageBox.Cancel)
        ask.setDefaultButton(cancel)
        ask.exec()
        return ask.clickedButton()==apply

    def clear_document(self):
        self.initial={}
        self.corner="lf"
        self.gesture=None
        self.signature=None
        self.frame=None

    def remember(self,cfg):
        self.initial={(k,w["node"]):tuple(w["point"]) for k,w in cfg.get("wheels",{}).items()
                      if w.get("node") and len(w.get("point",()))==3}

    def active(self):
        u=self.ui
        return bool(u.p and u.active_section==Page.WHEELS and u.guides.isChecked() and u.lod.currentIndex()==0)

    def preferred(self):
        u=self.ui
        keys=[key for kind,key in u.view.selection if kind=="anchor" and key in self.buttons]
        return keys[0] if len(keys)==1 else self.corner

    def available(self):
        self.sheet.setVisible(self.active() and self.frame is not None)

    def select(self,name):
        if name in self.buttons:
            self.corner=name
        if self.active() and self.frame is not None and name in self.buttons and name in self.ui.view.targets:
            self.draw(*self.frame)

    def draw(self,mid,reference):
        u=self.ui
        v=u.view
        self.frame=mid,reference
        self.available()
        enabled=[]
        for k in self.buttons:
            if k not in v.targets:continue
            matrix=u.report["matrices"][u.p["config"]["wheels"][k]["node"]]
            if np.isfinite(matrix).all() and np.linalg.matrix_rank(matrix)==4:enabled.append(k)
        v.cabin_targets=tuple(enabled)
        if v.selected not in enabled and enabled:
            v.pick(self.corner if self.corner in enabled else enabled[0],highlight=False)
            return
        from fit_scene import guides
        cfg=u.p["config"]
        v.lines=guides(u.doc,u.data,cfg,u.report,frame=(mid,v.basis),occupants=False,corner=v.selected)
        for key,button in self.buttons.items():
            button.setEnabled(key in enabled)
            button.setChecked(key==v.selected and key in enabled)
        self.side.setEnabled(bool(enabled))
        for field in self.fields:field.setEnabled(bool(enabled))
        if not enabled:
            self.caption.setText("Fit wheels to place the anchors.")
            for field in self.fields:field.set_value(0)
            return
        key=self.corner=v.selected
        point=cfg["wheels"][key]
        mat=u.report["matrices"][point["node"]]
        base=self.initial.setdefault((key,point["node"]),tuple(point["point"]))
        self.base=(mat@np.r_[base,1])[:3]
        imperial=u.prefs.value("displayUnits","metric")=="imperial"
        self.units=v.seat_units*(.0254 if imperial else .001)
        self.caption.setText("Offset from original" if reference else "Estimated offset from original")
        signature=(key,point["node"],imperial)
        position=v.read_value()
        for i,field in enumerate(self.fields):
            if self.signature!=signature:
                with QSignalBlocker(field.field):
                    field.field.setDecimals(3 if imperial else 2)
                    field.field.setSuffix(" in" if imperial else " mm")
                    field.field.setSingleStep(.05 if imperial else 1.)
                span=100/25.4 if imperial else 100
                field.set_slider_range(-span,span)
            value=(position[i]-self.base[i])/self.units[i]
            if abs(value)>field.field.maximum():
                with QSignalBlocker(field.field):field.field.setRange(-2*abs(value),2*abs(value))
            field.set_value(value)
        self.signature=signature

    def begin(self):
        if self.active():
            self.gesture=self.ui.view.selected,self.ui.view.read_value().copy()

    def edit(self,axis,value):
        v=self.ui.view
        if not self.active() or v.selected not in v._active_targets():return
        pos=v.read_value().copy()
        pos[axis]=self.base[axis]+value*self.units[axis]
        v.write_value(pos,self.gesture is None)

    def finish(self):
        if self.gesture is None:return
        key,old=self.gesture
        self.gesture=None
        if key==self.ui.view.selected:
            self.ui.view.record(old)
