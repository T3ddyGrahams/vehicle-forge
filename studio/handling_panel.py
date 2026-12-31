"""Handling controls edit only explicit project choices. Donor defaults stay inherited."""
from copy import deepcopy
import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from design import S, disclosure
from donor_profiles import FIXED_PROFILES, PINS, RETAINED_PROFILES
from editor_widgets import InfoRows, TaskHint
from handling_catalog import DONOR_DEFAULTS, FIELDS, validate
from property_controls import NumericField


# Display units only. Steering angles in the existing game profile are radians.
_FIELDS = {
    "fMass": ("Mass", "mass", 1., " kg", 2, 10., "Mass of the complete vehicle."),
    "fSuspensionRaise": ("Ride height", None, 1000., " mm", 2, 1., "Suspension offset on both axles."),
    "fBrakeForce": ("Braking", "brake", 1., "", 5, .01, "Braking strength of the profile."),
    "fSteeringLock": ("Steering", "steering", 180/math.pi, "°", 3, 1., "Maximum steering angle."),
    "fEngineInertia": ("Inertia", "inertia", 1., "", 5, .005, "How quickly engine speed responds.")
}
_KEYS=("handling_profile","private_handling_info","handling_overrides")


def snapshot(fit):
    return {k:deepcopy(fit[k]) for k in _KEYS if k in fit}


def _fmt(value,scale,unit):
    return f"{value*scale:,.5f}".rstrip("0").rstrip(".")+unit


def _stock(name,profile):
    if name in RETAINED_PROFILES:return {}
    if name in DONOR_DEFAULTS:return dict(DONOR_DEFAULTS[name])
    if name in PINS and name not in FIXED_PROFILES:
        return {k:v[2] for k,v in FIELDS.items() if k in _FIELDS}
    if not profile or profile.name!=name:return {}
    return {k:getattr(profile,attr) for k,(_,attr,*_) in _FIELDS.items() if attr}


def _accepts(name,key):
    try:
        validate({key:FIELDS[key][2]},True,donor=name)
        return True
    except ValueError:
        return False


class HandlingPanel:
    def __init__(self,ui,body,action):
        self.ui=ui
        self.profile=None
        self.profile_title=""
        self.stock={}
        self.edits={}
        self.refreshing=False
        profile=disclosure(body,"Driving profile",True)
        ui.drive_summary=InfoRows()
        profile.addWidget(ui.drive_summary)
        action(profile,"Compare handling…",ui.choose_drive,True).setToolTip(
            "Choose handling independently of the body and engine sound.")
        ui.phoenix_handling=QWidget()
        frame=QVBoxLayout(ui.phoenix_handling)
        frame.setContentsMargins(0,0,0,0)
        profile.addWidget(ui.phoenix_handling)
        ui.private_info=QCheckBox("Custom handling")
        ui.private_info.setToolTip("Change this car’s settings without affecting the donor.")
        ui.private_info.toggled.connect(self.toggle)
        frame.addWidget(ui.private_info)
        self.hint=TaskHint()
        profile.addWidget(self.hint)
        self.pending=InfoRows()
        profile.addWidget(self.pending)
        self.recheck=action(profile,"Read profile data",self.inspect)
        self.recheck.setToolTip("Read the matching handling data from your configured game folder.")
        self.tuning=QWidget()
        area=QVBoxLayout(self.tuning)
        area.setContentsMargins(0,0,0,0)
        area.setSpacing(S)
        profile.addWidget(self.tuning)
        grid=QGridLayout()
        grid.setContentsMargins(0,0,0,0)
        grid.setColumnStretch(1,1)
        grid.setSpacing(S)
        area.addLayout(grid)
        ui.coefficients={}
        for i,(key,(title,_,scale,unit,precision,step,tip)) in enumerate(_FIELDS.items()):
            _,_,default,low,high=FIELDS[key]
            caption=QLabel(title)
            grid.addWidget(caption,i,0)
            spin=QDoubleSpinBox()
            spin.setDecimals(precision)
            spin.setRange(low*scale,high*scale)
            spin.setSingleStep(step)
            spin.setSuffix(unit)
            spin.setKeyboardTracking(False)
            field=NumericField(spin,caption,live=False,tip=tip)
            grid.addWidget(field,i,1)
            self.edits[key]=caption,field
            ui.coefficients[key]=spin,default
            spin.valueChanged.connect(lambda value,k=key:self.change(k,value))
        self.clear=action(area,"Restore profile values",self.reset)
        self.clear.setToolTip("Clear handling changes for this vehicle. Undo restores them.")
        self.presets=QWidget()
        row=QHBoxLayout(self.presets)
        row.setContentsMargins(0,0,0,0)
        profile.addWidget(self.presets)
        action(row,"Save preset…",lambda:ui.handling_preset(True))
        action(row,"Load preset…",lambda:ui.handling_preset(False))
        self.source=InfoRows()
        body.addWidget(self.source)
        defaults=disclosure(body,"Inherited properties")
        ui.profile_search=QLineEdit()
        ui.profile_search.setPlaceholderText("Find a property")
        ui.profile_search.setAccessibleName("Find an inherited property")
        ui.profile_search.setClearButtonEnabled(True)
        defaults.addWidget(ui.profile_search)
        ui.profile_fields=[]
        for title,items in (
            ("Engine","Power and torque"), ("Transmission","Gears, shifts, ratios"),
            ("Drivetrain","Drive bias and torque split"), ("Brakes","Bias and parking brake"),
            ("Steering","Response curve"), ("Traction","Grip and lateral curves"),
            ("Suspension","Springs, damping, travel"), ("Chassis","Body inertia and centre of mass"),
            ("Aerodynamics","Drag and downforce"), ("Damage","Deformation and durability")):
            line=TaskHint(title+"    "+items)
            ui.profile_fields.append(line)
            defaults.addWidget(line)
        ui.profile_search.textChanged.connect(ui.filter_handling)
        detail=disclosure(body,"Installed settings")
        action(detail,"Check installed vehicle",ui.inspect_handling)
        ui.handling=TaskHint()
        detail.addWidget(ui.handling)
        self.technical=TaskHint()
        self.technical.setTextInteractionFlags(Qt.TextSelectableByMouse)
        disclosure(detail,"Technical details").addWidget(self.technical)

    def reload(self):
        self.profile=None
        self.profile_title=""
        self.attempted=None
        self.render()

    def enter(self):
        # Only the opened section may start this local read. Failed reads can be retried explicitly.
        if self.recheck.isHidden() or self.ui.proc or getattr(self.ui,"reading",False):return
        import reference_data
        try:
            path=reference_data.settings()
            if not path.is_file():return
            key=self.name(),str(path),path.stat().st_mtime_ns
        except (ValueError,OSError):return
        if key!=self.attempted:
            self.attempted=key
            self.inspect()

    def inspect(self):
        from drive_profiles import require
        from activity import read_task, CancelledError
        name=self.name()
        try:
            self.profile=read_task(self.ui,"Reading handling…",lambda:require(name))
            self.profile_title=""
        except CancelledError:return
        except (ValueError,OSError,KeyError,TypeError,IndexError) as exc:
            self.hint.setText("Check the game folder to read this profile.")
            self.hint.setToolTip(str(exc))
            self.ui.say(str(exc),"warning")
        else:self.render()

    def name(self):
        p=self.ui.p
        return p["fit"].get("handling_profile",p["template"])

    def render(self):
        self.refreshing=True
        try:self._load()
        finally:self.refreshing=False

    def _load(self):
        ui=self.ui
        p=ui.p
        name=self.name()
        fit=p["fit"]
        same=name==p["template"]
        profile=self.profile if self.profile and self.profile.name==name else None
        values=fit.get("handling_overrides",{})
        self.stock=_stock(name,profile)
        retained=p["template"] in RETAINED_PROFILES or name in RETAINED_PROFILES
        optional=(p["template"] in PINS and p["template"] not in FIXED_PROFILES and
                  not retained and "handling_profile" not in fit)
        independent=fit.get("private_handling_info",False)
        ui.phoenix_handling.setVisible(optional)
        self.presets.setVisible(optional)
        with QSignalBlocker(ui.private_info):ui.private_info.setChecked(bool(independent))
        selection=p.get("donorSelection") or {}
        title=selection.get("name") if same and selection.get("id")==name else ""
        display=title or (self.profile_title if profile else "") or name.replace("_"," ").title()
        summary=[("Vehicle",display),("Base","Donor" if "handling_profile" not in fit else "Selected profile")]
        if profile:
            from drive_selection import traction
            summary.extend((("Drive",traction(profile.bias)),("Gears",profile.ratios)))
        ui.drive_summary.set_rows(summary)
        ui.drive_summary.setToolTip(name)
        self.recheck.setVisible(name not in PINS and not profile and not retained)
        custom=independent and not retained
        rows=[]
        warnings=[]
        editable=0
        for key,(title,attr,scale,unit,precision,step,tip) in _FIELDS.items():
            caption,field=self.edits[key]
            default=self.stock.get(key)
            current=values.get(key,default)
            allowed=custom and default is not None and _accepts(name,key)
            _,_,_,low,high=FIELDS[key]
            visible=allowed and type(current) in (float,int) and low<=current<=high
            caption.setVisible(visible)
            field.setVisible(visible)
            if not visible:
                if key in values:
                    if type(current) in (float,int):
                        rows.append((title,_fmt(current,scale,unit)))
                    if type(current) not in (float,int) or not low<=current<=high or retained:
                        warnings.append(title)
                elif default is not None and independent:
                    rows.append((title,_fmt(default,scale,unit)))
                continue
            editable+=1
            field.set_value(current*scale)
            # Reset restores inheritance, including originals outside the allowed edit range.
            field.set_reset(None)
            field.set_reset_action((lambda k=key:self.change(k,None)) if key in values else None)
            text=tip+"\nProfile    "+_fmt(default,scale,unit)
            caption.setToolTip(text)
            field.field.setToolTip(text)
        self.pending.set_rows(rows)
        self.tuning.setVisible(bool(editable or values))
        self.clear.setVisible(bool(values))
        self.hint.setToolTip("")
        self.hint.setText("Check "+", ".join(warnings)+" before compiling." if warnings else
                          "This vehicle uses fixed settings." if retained else
                          "Custom values are experimental." if editable else "")
        self.technical.clear()
        ui.handling.clear()
        raw=(p.get("gta5") or {}).get("sourceHandling") or {}
        self.source.set_rows((("Imported mass",f"{raw['fMass']:g} kg" if type(raw.get("fMass")) in (int,float) else None),
            ("Imported gears",raw.get("nInitialDriveGears"))))
        self.source.setToolTip("These values are a reference from the import. The selected profile controls driving.")

    def restore(self,state):
        fit=self.ui.p["fit"]
        for key in _KEYS:fit.pop(key,None)
        fit.update(deepcopy(state))
        self.render()
        self.ui.update_status()

    def apply(self,fit,chosen=None):
        if chosen is not None and chosen.profile.name==fit.get("handling_profile",self.ui.p["template"]):
            self.profile=chosen.profile
            self.profile_title=chosen.title
        before=snapshot(self.ui.p["fit"])
        after=snapshot(fit)
        if before==after:return
        self.restore(after)
        self.ui.edits.append(("handling",before,after))
        self.ui.redos.clear()

    def toggle(self,enabled):
        if self.refreshing or not self.ui.p or self.ui.phoenix_handling.isHidden():return
        edit=snapshot(self.ui.p["fit"])
        if enabled:edit["private_handling_info"]=True
        else:
            edit.pop("private_handling_info",None)
            edit.pop("handling_overrides",None)
        self.apply(edit)

    def reset(self):
        edit=snapshot(self.ui.p["fit"])
        edit.pop("handling_overrides",None)
        self.apply(edit)

    def change(self,key,value):
        if self.refreshing or self.edits[key][1].isHidden():return
        edit=snapshot(self.ui.p["fit"])
        changes=edit.setdefault("handling_overrides",{})
        if value is None:
            changes.pop(key,None)
        else:
            low,high=FIELDS[key][-2:]
            # Spin ranges round at display precision. Snap only the two exact end stops.
            spin=self.edits[key][1].field
            val=low if value==spin.minimum() else high if value==spin.maximum() else value/_FIELDS[key][2]
            validate({key:val},True,donor=self.name())
            changes[key]=val
        if not changes:edit.pop("handling_overrides")
        self.apply(edit)
