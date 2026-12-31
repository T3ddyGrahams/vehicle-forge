"""An interactive fit overlay for the existing seat and anchor editor."""
from dataclasses import replace
import numpy as np
from PySide6.QtCore import QSignalBlocker
from project_sections import Page
from seat_layout import SIDES,resolve,pose
from seat_pose import Body,rim_frame
from seat_camera import Camera


def _set(box,checked):
    with QSignalBlocker(box):box.setChecked(checked)


def _distance(gap):
    value=round(abs(gap)*1000)
    return f"{value} mm overlap" if gap<-.0005 else f"{value} mm"


def _targets(pose,wheel,units):
    if wheel is not None:
        x,y=rim_frame(wheel)
        t=np.linspace(0,2*np.pi,57)[:,None]
        rim=wheel.centre+(x*np.cos(t)+y*np.sin(t))*wheel.radius*units
        for a,b in zip(rim,rim[1:]):yield (.39,.94,.95),a,b
    for name,p in pose.contact.items():
        colour=(.99,.72,.28) if name in ("L","R") else (.27,.91,.72)
        for offset in np.eye(3)*units*.022:yield colour,p-offset,p+offset


class SeatPanel:
    def __init__(self,ui,layout,action,label):
        from seat_controls import build
        self.ui=ui
        self.frame=None
        self.start=None
        self.active_pose=None
        self.original={}
        self.trials={}
        self.models={}
        self.bodies={side:Body() for side in SIDES}
        self.show={"left"}
        self.selected=None
        self.hold=False
        build(self,ui,layout,action,label)

    @property
    def side(self):
        return self.seat.currentData()

    def active(self):
        u=self.ui
        return bool(u.p and u.active_section==Page.INTERIOR and u.lod.currentIndex()==0 and
                    u.guides.isChecked() and self.frame is not None)

    def leave(self):
        self.finish()
        self.ui.view.clear_cabin()
        self.models.clear()
        self.active_pose=None

    def clear_document(self):
        self.leave()
        self.frame=self.ref=self.placement=self.selected=None
        self.original.clear()
        self.trials.clear()
        for box in (self.summary,self.checked,self.result):box.set_rows([])
        self.alert.hide()

    def external(self):
        self.camera.setCurrentIndex(self.camera.findData("outside"))

    def page(self,*args):
        for i,col in enumerate((self.position,self.body,self.check)):
            col.parentWidget().setVisible(self.tab.currentIndex()==i)
        if self.tab.currentData()!="check" and self.fitted.isChecked():
            _set(self.fitted,False)
        self.refresh()

    def select(self,*args):
        if not self.active() or self.hold:return
        self.finish()
        self.show.add(self.side)
        _set(self.visible,True)
        view=self.ui.view
        if self.side in ("left","right"):
            self.hold=True
            try:view.pick(self.side,highlight=False)
            finally:self.hold=False
        else:view.selected=None
        self.refresh()

    def picked(self,key):
        if self.hold or not self.active():return
        if key in ("left","right") and self.side!=key:
            self.seat.setCurrentIndex(self.seat.findData(key))

    def slice(self,value):
        camera=getattr(self.ui.view,"cabin_camera",None)
        if camera and camera.mode=="cut":
            camera.section=value*.01
            self.ui.view.update()

    def visibility(self,enabled):
        (self.show.add if enabled else self.show.discard)(self.side)
        if enabled and not self.ui.show_occupants.isChecked():
            self.ui.show_occupants.setChecked(True)
        else:self.refresh()

    def change(self,key,value):
        self.bodies[self.side]=replace(self.bodies[self.side],**{key:value})
        self.refresh()

    def restore(self):
        self.bodies[self.side]=Body()
        self.refresh()

    def begin(self):
        if self.active() and self.side in self.ui.view.targets:
            if self.ui.view.selected!=self.side:self.ui.view.pick(self.side,highlight=False)
            self.start=(self.side,self.ui.view.read_value().copy())

    def finish(self):
        old,self.start=self.start,None
        if old is not None and self.ui.view.selected==old[0]:
            self.ui.view.record(old[1])

    def adjust(self,i,value):
        if not self.active() or self.hold:return
        view=self.ui.view
        key=self.side
        if key.startswith("rear") and i<3 and key in self.frame.locations:
            trial=self.trials.setdefault(key,np.zeros(3))
            trial[i]=value*.001*(-1 if i==2 else 1)
            if not np.any(trial):self.trials.pop(key)
            self.refresh()
            return
        if key not in self.original or key not in view.targets:return
        if view.selected!=key:view.pick(key,highlight=False)
        now=view.read_value().copy()
        if i==3:now[i]=value
        else:now[i]=self.original[key][i]+value*.001*view.seat_units[i]*(-1 if i==2 else 1)
        view.write_value(now,self.start is None)

    def _trial_layout(self):
        layout=self.frame
        if not self.trials or self.fitted.isChecked():return layout
        locations=dict(layout.locations)
        for key,delta in self.trials.items():
            if key in locations:
                locations[key]=locations[key]+delta*self.ui.view.seat_units
        return replace(layout,locations=locations)

    def set_rear(self):
        from motion_panel import edit
        edit(self.ui,role=self.frame.roles.get(self.side,self.side))

    def reset_rear(self):
        self.trials.pop(self.side,None)
        self.refresh()

    def commit_rear(self):
        from copy import deepcopy
        from activity import read_task, CancelledError
        from seat_layout import checked_rear
        if not self.active() or self.side not in self.trials:return
        u=self.ui
        layout=self._trial_layout()
        key=self.side
        if key not in layout.roles or key not in layout.locations:return
        u.sync()
        before=deepcopy((u.p["config"],u.p["fit"]))
        doc,data=u.doc,u.data
        ref,placement=self.ref,self.placement
        try:
            changed=read_task(u,"Checking the seat…",lambda:checked_rear(
                layout,key,before[0],doc,data,ref,placement))
        except CancelledError:return
        except (ValueError,TypeError,KeyError,IndexError,OSError,np.linalg.LinAlgError) as exc:
            self.alert.setText("Position unavailable. Check the seat and donor fit.")
            self.alert.setToolTip(str(exc))
            self.alert.show()
            u.say(str(exc),"warning")
            return
        after=(changed,deepcopy(before[1]))
        self.trials.pop(key,None)
        if after!=before:
            u.restore_setup(after)
            u.edits.append(("setup",before,after))
            u.redos.clear()
            u.say("Rear seat updated.")
        else:self.refresh()

    def refresh(self,*args):
        if self.hold or not self.ui.p or self.ui.active_section!=Page.INTERIOR:return
        import anchor_editor
        if self.ui.lod.currentIndex()!=0:
            self.ui.lod.setCurrentIndex(0)
            self.ui.preview()
        if not self.ui.guides.isChecked():self.ui.guides.setChecked(True)
        elif self.active():anchor_editor.update(self.ui)

    def refit(self,*args):
        if self.active():
            self.ui.sync()
            self.prepare(self.ui.report,self.ref,self.placement)
        self.refresh()

    def prepare(self,info,ref,placement):
        u=self.ui
        if self.frame and (self.selected is not u.doc or self.fit_key!=(u.p["template"],tuple(u.view.seat_units))):self.trials.clear()
        self.fit_key=(u.p["template"],tuple(u.view.seat_units))
        self.ref,self.placement=ref,placement
        self.frame=layout=resolve(u.doc,u.data,u.p["config"],info,u.view.seat_units,ref,placement)
        cfg=u.p["config"]
        self.models.clear()
        labels=layout.labels()
        changed=self.selected is not u.doc
        self.selected=u.doc
        if changed:
            self.bodies={side:Body() for side in SIDES}
            self.original.clear()
            self.show={layout.driver}
            _set(self.fitted,False)
        with QSignalBlocker(self.seat):
            for i,side in enumerate(SIDES):
                self.seat.setItemText(i,labels[side])
                self.seat.model().item(i).setEnabled(layout.position(side,cfg,False) is not None)
            if changed or not self.seat.model().item(self.seat.currentIndex()).isEnabled():
                choice=layout.driver if layout.position(layout.driver,cfg,False) is not None else next(
                    (k for k in SIDES if layout.position(k,cfg,False) is not None),layout.driver)
                self.seat.setCurrentIndex(self.seat.findData(choice))
                self.show.add(choice)
        self.summary.setToolTip("\n".join(layout.details))
        self.fitted.setEnabled(bool(layout.fitted))
        if not layout.fitted:_set(self.fitted,False)
        for side,seat in cfg.get("seat_preview",{}).items():
            self.original.setdefault(side,np.asarray(seat["position"],float).copy())

    def _values(self,cfg,active):
        key=self.side
        body=self.bodies[key]
        edit=self.ui.view
        _set(self.visible,key in self.show)
        adjustable=bool(active and active.origin=="Estimated")
        self.visible.setEnabled(active is not None)
        self.adjustable.setVisible(bool(active and not adjustable))
        self.dimensions.parentWidget().setVisible(adjustable)
        back=key.startswith("rear")
        self.shift.parentWidget().setVisible(key in edit.targets or (back and bool(active)))
        self.rear_actions.setVisible(back)
        if back:
            self.use_rear.setEnabled(key in self.trials and key in self.frame.roles and
                    cfg.get("cabin",{}).get("mode","auto")=="auto" and (
                    self.ui.apply_seats.isChecked() or not self.ui.apply_seats.isEnabled()))
            self.undo_rear.setEnabled(key in self.trials)
            delta=self.trials.get(key,np.zeros(3))
            for field,value in zip(self.axes,delta*(1000,1000,-1000)):
                field.set_value(value)
        for w in (self.axes[-1],self.axes[-1].caption):w.setVisible(not back)
        self.handles.setVisible(key in edit.targets)
        if key in edit.targets and self.start is None:
            current=cfg["seat_preview"][key]
            delta=(np.asarray(current["position"])-self.original[key])/edit.seat_units
            for field,value in zip(self.axes,(*((1000,1000,-1000)*delta),current.get("yaw",0.))):
                field.set_value(value)
        if not active:return
        for name,field in self.values.items():
            field.set_value(getattr(body,name)*(100 if name in ("height","width") else 1.))
        for w in (self.values["grip"],self.values["grip"].caption,self.pedal,self.wheel):w.setVisible(active.driver)
        with QSignalBlocker(self.pedal):self.pedal.setCurrentIndex(self.pedal.findData(body.pedal))

    def _labels(self,cfg,active,wheel):
        layout=self.frame
        note=""
        if not active:
            note="No seat found. Try Fit seats or enter a position."
        elif layout.native and layout.known and layout.native!=layout.driver:
            note="Driver sides differ. Compare donors."
        elif self.fitted.isChecked() and self.side not in layout.fitted:
            note="No fitted seat. Showing the source position."
        elif active.origin=="Estimated" and self.ui.pose_state.currentData()=="offline_fixed_grip":
            note="No steering clip for this seat. Using an estimate."
        self.alert.setToolTip("")
        self.alert.setText(note)
        self.alert.setVisible(bool(note))
        self.measure.setEnabled(bool(active))
        manual=cfg.get("seat_preview",{}).get(self.side,{}).get("confidence")=="Manual"
        title=layout.origins.get(self.side,"Detected")
        if self.side in cfg.get("seat_preview",{}):title="Edited" if manual else "Source"
        if self.side in self.trials:title="Preview only"
        if self.fitted.isChecked() and self.side in layout.fitted:title="Fitted"
        drive=(layout.driver.title()+"-hand drive") if layout.known else (
               "Donor on "+layout.native if layout.native else "Unconfirmed")
        self.summary.set_rows((("Pose",active.origin if active else "Unavailable"),("Seat",title if active else None),
                               ("Driving side",drive)))
        rows=[("Scale","Fitted" if self.placement is not None else "Estimated")]
        if active and active.driver:
            rows.append(("Wheel","Measured rim" if wheel and wheel.measured else "Estimated grip"))
            rows.append(("Hand gap",_distance(max(active.reach["L"],active.reach["R"]))))
            if "foot" in active.reach:rows.append(("Foot gap",_distance(active.reach["foot"])+" estimated"))
        self.checked.set_rows(rows)
        self.checked.setToolTip("Hand gap shows the larger distance to the two grip targets. Foot placement is approximate.")

    def clearance(self):
        from seat_clearance import inspect,door_group
        if not self.active() or not self.active_pose:return
        u=self.ui
        view=u.view
        side=self.side
        doors=door_group(u.doc,view.part_keys,side,u.p["config"])
        checks=inspect(view.parts,self.mid,view.basis,view.seat_units,self.active_pose,side,doors)
        rows=[(title,_distance(checks[title].gap) if title in checks else "No reading")
              for title in ("Headroom","Shoulders","Knees","Lower legs","Opening","Entry")]
        if "Head" in checks:rows.insert(1,("Head to side",_distance(checks["Head"].gap)))
        self.result.set_rows(rows)
        from design import COLORS
        for (caption,value),(key,_) in zip(self.result.lines,rows):
            is_overlap=key in checks and checks[key].gap<-.0005
            value.setStyleSheet("color:"+COLORS["issue"] if is_overlap else "")
        del view.cabin_lines[self.base_count:]
        self.result.setToolTip(self.measure.toolTip())
        for title,check in checks.items():
            colour=(1.,.35,.27) if check.gap<0 else (.4,.97,.87)
            if title=="Opening":colour=(.96,.78,.3)
            view.cabin_lines.append((colour,(check.origin-self.mid)@view.basis,(check.hit-self.mid)@view.basis))
        view.update()

    def draw(self,mid,capture,driver,passenger):
        from preview_mannequin import figure,skeleton
        u=self.ui
        view=u.view
        self.mid=mid
        units,basis=view.seat_units,view.basis
        cfg=u.p["config"]
        layout=self._trial_layout()
        selected=self.side
        display=self.camera.currentData()
        lines=[]
        render=[]
        active=None
        wheel=layout.steering(cfg,units)
        for key in SIDES:
            visible=key in self.show and u.show_occupants.isChecked()
            if key!=selected and not visible:continue
            body=self.bodies[key]
            p=pose(layout,key,cfg,units,body,fitted=self.fitted.isChecked(),
                   capture=capture,driver=driver,passenger=passenger)
            if key==selected:active=p
            if p is None:continue
            if p.driver and self.tab.currentData()=="check" and self.wheel.isChecked() and key==selected:
                lines.extend((c,(a-mid)@basis,(b-mid)@basis) for c,a,b in _targets(p,wheel,units))
            if not visible:continue
            first=key==selected and display=="eye"
            if self.style.currentData()=="bones":
                if not first:lines.extend(skeleton(p,mid,basis))
                continue
            stamp=(body,p.yaw,p.driver,p.origin,first,tuple((k,*v) for k,v in p.joints.items()))
            if key not in self.models or stamp!=self.models[key][0]:
                self.models[key]=stamp,figure(p,body,mid,basis,units,eyes=first)
            render.append(self.models[key][1])
        self.active_pose=active
        view.cabin_skeleton=self.style.currentData()=="bones"
        view.cabin_lines=lines
        self.base_count=len(lines)
        view.cabin_figures=render
        view.cabin_key=(np.array((-.49,.75,-.443))@basis)/np.linalg.norm(basis[0])
        view.cabin_transparent=self.style.currentData()=="glass"
        view.cabin_handles=self.handles.isChecked() and self.tab.currentData()=="seat" and display!="eye"
        view.cabin_handles=view.cabin_handles and selected in view.targets
        view.cabin_targets=("left","right","steering")
        camera=getattr(view,"cabin_camera",None)
        if active and display!="outside":
            if camera is None or (camera.mode,camera.side)!=(display,selected):
                camera=Camera(display,selected)
            base=layout.position(selected,cfg,self.fitted.isChecked())
            camera.section=self.depth.field.value()*.01
            camera.follow(active,base,mid,basis,units)
        else:camera=None
        view.cabin_camera=camera
        for w in (self.depth.caption,self.depth):w.setVisible(camera is not None and display=="cut")
        self._values(cfg,active)
        self._labels(cfg,active,wheel)
        self.result.set_rows([])
