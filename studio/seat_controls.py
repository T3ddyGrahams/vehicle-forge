"""Compact seat, mannequin and clearance controls for the existing anchor editor."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QDoubleSpinBox,QHBoxLayout,QLabel,
                               QPushButton,QSlider,QVBoxLayout,QWidget)
from design import disclosure
from editor_widgets import InfoRows, SectionTabs
from property_controls import NumericField
from seat_layout import SIDES


def _check(parent,title,checked,tip,slot):
    box=QCheckBox(title)
    box.setToolTip(tip)
    box.setChecked(checked)
    parent.addWidget(box)
    box.toggled.connect(slot)
    return box


def _numeric(layout,title,unit,low,high,value,step,slot,tip,slider=None):
    spin=QDoubleSpinBox()
    spin.setRange(low,high)
    spin.setDecimals(1 if step<1 else 0)
    spin.setKeyboardTracking(False)
    spin.setSuffix(unit)
    spin.setSingleStep(step)
    spin.setValue(value)
    row=QHBoxLayout()
    layout.addLayout(row)
    caption=QLabel(title)
    caption.setMinimumWidth(max(60,caption.fontMetrics().horizontalAdvance("Heading")))
    caption.setToolTip(tip)
    row.addWidget(caption)
    field=NumericField(spin,caption,tip=tip,slider_range=slider)
    field.caption=caption
    row.addWidget(field,1)
    spin.valueChanged.connect(slot)
    return field


def _tabs(layout,title,options,slot):
    select=QComboBox()
    select.setAccessibleName(title)
    for name,value in options:select.addItem(name,value)
    layout.addWidget(SectionTabs(select))
    select.currentIndexChanged.connect(slot)
    return select


def column(parent):
    widget=QWidget()
    layout=QVBoxLayout(widget)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(6)
    parent.addWidget(widget)
    return layout


def build(panel,ui,layout,action,label):
    from motion_panel import edit
    from part_inspectors import compare_action
    from material_controls import menu
    row=QHBoxLayout()
    layout.addLayout(row)
    panel.seat=menu("Seat")
    for title,key in zip(("Driver","Passenger","Rear left","Rear right"),SIDES):
        panel.seat.addItem(title,key)
    panel.seat.currentIndexChanged.connect(panel.select)
    row.addWidget(panel.seat,1)
    panel.visible=_check(row,"Visible",True,"Show the selected occupant.",panel.visibility)
    panel.camera=_tabs(layout,"Cabin camera",(
        ("Cutaway","cut"),("Cabin","cabin"),("Eyes","eye"),("Exterior","outside")),panel.refresh)
    panel.depth=_numeric(layout,"Section"," cm",-15,60,19.5,.5,panel.slice,
                         "Slide the cutaway plane through the car. The original model stays intact.")
    panel.summary=InfoRows()
    layout.addWidget(panel.summary)
    panel.alert=label("")
    panel.alert.setObjectName("warning")
    panel.alert.hide()
    layout.addWidget(panel.alert)
    panel.tab=_tabs(layout,"Seat tools",(
        ("Position","seat"),("Mannequin","body"),("Clearance","check")),panel.page)
    panel.position=column(layout)
    panel.body=column(layout)
    panel.check=column(layout)
    for box in (panel.body,panel.check):box.parentWidget().hide()
    controls=panel.position
    panel.shift=column(controls)
    panel.axes=[]
    for i,title in enumerate(("Side","Height","Forward","Heading")):
        field=_numeric(panel.shift,title,"°" if i==3 else " mm",-360 if i==3 else -2000,
            360 if i==3 else 2000,0,.5 if i==3 else 1,
            lambda value,j=i:panel.adjust(j,value),
            ("Turn the seat in this preview. In-game heading follows the animation."
             if i==3 else "Distance from the starting position. Positive values move "+("right.","up.","forward.")[i]),
            (-45,45) if i==3 else (-180,180))
        field.begin.connect(panel.begin)
        field.finish.connect(panel.finish)
        panel.axes.append(field)
    panel.rear_actions=QWidget()
    row=QHBoxLayout(panel.rear_actions)
    row.setContentsMargins(0,0,0,0)
    panel.use_rear=action(row,"Use position",panel.commit_rear)
    panel.use_rear.setToolTip("Check this position against the donor and save it to the project.")
    panel.undo_rear=action(row,"Reset",panel.reset_rear)
    panel.rear=action(row,"Mount…",panel.set_rear)
    panel.rear.setToolTip("Edit the rear seat position in the donor's coordinates.")
    controls.addWidget(panel.rear_actions)
    ui.apply_seats=QCheckBox("Use fitted seats in game")
    ui.apply_seats.setToolTip("Use edited seat positions and fit the remaining seats automatically.")
    ui.apply_seats.clicked.connect(panel.refit)
    controls.addWidget(ui.apply_seats)
    panel.handles=_check(controls,"Move in 3D",False,
        "Drag a coloured axis or turn the green circle. Hold Shift for finer steps.",panel.refresh)
    row=QHBoxLayout()
    controls.addLayout(row)
    action(row,"Fit seats",lambda:ui.configure_vehicle("seats")).setToolTip(
        "Fill missing seat positions without replacing your edits.")
    compare_action(ui,row,"seats","Compare in 3D…")
    box=disclosure(controls,"Seat fitting options")
    action(box,"Fit left seat",lambda:ui.configure_vehicle("left"))
    action(box,"Fit right seat",lambda:ui.configure_vehicle("right"))
    action(box,"Restore detected seats",lambda:ui.configure_vehicle("detected"))
    action(box,"Rear seats and pedals…",lambda:edit(ui,role="rear_left"))
    action(box,"Reset seat and steering targets",ui.reset_seats)
    ui.occupant=menu("Seating layout")
    ui.occupant.addItem("Donor layout",None)
    ui.occupant.addItem("Supercar layout (experimental)","super_low")
    ui.occupant.addItem("Schafter3 layout (experimental)","schafter3")
    box.addWidget(ui.occupant)
    box.addWidget(label("Pose reference","eyebrow"))
    ui.pose_state=menu("Pose reference")
    for title,key in (("Driving","moving"),("Stopped","stationary"),("Most recent","latest"),
                      ("Steering clip","offline_fixed_grip"),("Adjustable mannequin","estimated")):
        ui.pose_state.addItem(title,key)
    box.addWidget(ui.pose_state)
    ui.steering_phase_label=label("Steering clip")
    ui.steering_phase=QSlider(Qt.Horizontal)
    ui.steering_phase.setAccessibleName("Steering animation frame")
    ui.steering_phase.setRange(0,0)
    for widget in (ui.steering_phase_label,ui.steering_phase):
        box.addWidget(widget)
        widget.hide()
    import anchor_editor
    ui.steering_phase.valueChanged.connect(panel.refresh)
    ui.pose_state.currentIndexChanged.connect(lambda _:anchor_editor.read_native_pose(ui,quiet=True) if ui.p else None)
    action(box,"Read recorded pose",lambda:anchor_editor.read_native_pose(ui))
    ui.seat_status=label("")
    ui.seat_status.setTextFormat(Qt.PlainText)
    disclosure(box,"Pose details").addWidget(ui.seat_status)
    box=panel.body
    panel.style=_tabs(box,"Mannequin style",(("Solid","solid"),("Transparent","glass"),("Skeleton","bones")),panel.refresh)
    panel.adjustable=QPushButton("Use adjustable mannequin")
    panel.adjustable.clicked.connect(lambda:ui.pose_state.setCurrentIndex(ui.pose_state.findData("estimated")))
    box.addWidget(panel.adjustable)
    dims=panel.dimensions=column(box)
    dims.addWidget(label("Preview only","eyebrow"))
    panel.values={}
    for key,title,unit,lo,hi,value,step,factor,hint in (
            ("height","Height"," cm",135,210,175,1,.01,"Adjust this person's height."),
            ("width","Build","%",75,135,100,1,.01,"Change shoulder and hip width."),
            ("recline","Recline","°",0,42,14,.5,1.,"Tilt the torso back from vertical."),
            ("grip","Grip","°",-35,55,17,1,1.,"Move both hands along the steering wheel.")):
        panel.values[key]=_numeric(dims,title,unit,lo,hi,value,step,
            lambda val,k=key,f=factor:panel.change(k,val*f),hint)
    panel.pedal=menu("Right foot")
    for caption,value in (("Foot on accelerator","accelerator"),("Foot on brake","brake"),("Foot resting","rest")):
        panel.pedal.addItem(caption,value)
    panel.pedal.currentIndexChanged.connect(lambda _:panel.change("pedal",panel.pedal.currentData()))
    dims.addWidget(panel.pedal)
    action(dims,"Reset proportions",panel.restore)
    box=panel.check
    panel.checked=InfoRows()
    panel.checked.setAccessibleName("Grip and pedal fit")
    box.addWidget(panel.checked)
    panel.fitted=_check(box,"Use fitted positions",False,
        "Compare the seat positions in the compiler plan. Switch off to edit the source.",panel.refit)
    panel.wheel=_check(box,"Steering and pedals",True,
        "The rim follows the source where available. Foot contacts below the pedal joints are estimates.",panel.refresh)
    panel.result=InfoRows()
    panel.measure=action(box,"Check clearances",panel.clearance)
    panel.measure.setToolTip("Estimate gaps between the mannequin and your model at the head, shoulders, knees and legs. "
        "Opening measures the sill to the top of the door frame. Entry checks headroom at the seat height, before ducking.")
    box.addWidget(panel.result)
    ui.show_occupants=_check(layout,"Show occupants",True,"Show all occupants marked as visible.",
                           lambda _:anchor_editor.toggle_occupants(ui))
