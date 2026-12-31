"""Session-only lamp controls. No simulation setting is stored in a project."""
import time
from PySide6.QtCore import QTimer, Qt, QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QSizePolicy, QWidget
from copy import deepcopy
from dataclasses import replace
from design import S, XS, icon
from editor_widgets import Caption, SectionTabs, tool
from lighting_controls import button, caption, Tint, column, combo, field, form, number, row, section
from lamp_simulation import GROUPS, HEADLAMPS, INDICATORS, collect, posed_beam, project


class LightSimulator(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.panel = panel
        self.host = panel.host
        self.view = self.host.view
        self.view.simulator = self
        self.enabled = False
        # PanelPreview has already moved the visible vertices when this runs.
        self.openings = getattr(self.host, "panel_preview", None)
        if hasattr(self.openings, "changed"):
            self.openings.changed.connect(self.relight)
        elif self.openings is not None:
            for slider in self.openings.sliders.values():
                slider.valueChanged.connect(self.relight)
        self.optics, self.surfaces, self.lights = [], [], ()
        self.controlled, self.available = set(), set()
        self.parameters, self.preview_roles = {}, {}
        self.token = self.scene = self.merged = self.phase = None
        self.clock = QTimer(self)
        self.clock.setInterval(33)
        self.clock.timeout.connect(self.tick)
        self.seconds, self.started = 0., time.monotonic()
        self.playing = True
        self.states = set()
        self.side = ""
        self.kelvin = 0

        self.isolation = ""
        self.solo = frozenset()
        self.previous = None
        self.steady = False
        self.draft_optics = {}
        self.draft_surfaces = self.draft_mask = None
        self._tuning = None

        box = column(self)
        self.toggle = QCheckBox("Enabled")
        self.toggle.setAccessibleName("Live lighting preview")
        self.toggle.setToolTip("Preview lights while editing. Turn off to see the original model.")
        self.toggle.toggled.connect(self.enable)
        self.header, body = section(box, "Live preview", True, self.toggle)
        self.main = QWidget()
        body.addWidget(self.main)
        actions_row = column(self.main)
        self.all_button = button("All on", "Keep all detected lights on, including indicators.", self.all_on)
        self.off_button = button("All off", "Switch off all simulated lights. Source artwork remains visible.", self.all_off)
        self.reset_button = button("Reset", "Restore default simulation and clear temporary assignments.", self.reset)
        self.actions_bar = QWidget()
        row(column(self.actions_bar), self.all_button, self.off_button, self.reset_button)
        actions_row.addWidget(self.actions_bar)
        self.pinned = False
        self.buttons = {}
        self.grid = QGridLayout()
        self.grid.setSpacing(XS)
        self.grid.setHorizontalSpacing(S)
        actions_row.addLayout(self.grid)
        self.columns = 2
        # The frequent functions stay at the top even on a narrow laptop.
        self.primary = ("low","high","daytime","tail","brake","reverse","left","right","hazards","fog")
        names = {k:p.name for k,p in GROUPS.items()}
        names.update(daytime="DRL", tail="Tail lights", hazards="Hazards", mirror="Mirror indicators",
                     side="Side indicators")
        for key in (*self.primary, *(k for k in names if k not in self.primary)):
            control = QCheckBox(names[key])
            control.setAccessibleName("Simulate " + ("daytime running lights" if key=="daytime" else names[key]))
            control.setToolTip(control.accessibleName() + " in Studio only.")
            control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            control.toggled.connect(self.user_changed)
            self.buttons[key] = control
            self.grid.addWidget(control)
        self.cycle = QCheckBox("Cycle lights")
        self.cycle.setToolTip("Show each light function in turn. Turn off to restore your selection.")
        self.cycle.toggled.connect(self.start_cycle)
        self.transport = button("Pause", "Play or pause the light animation.", self.transport_click, "pause")
        self.repeat = tool("Restart animation", "reset", self.restart, tip="Return to the first phase and play.")
        self.frame_button = tool("Frame lights", "frame", self.frame_lights,
                                 tip="Aim the view along the strongest beam. Use the viewport reset to return.")
        self.frame_button.setEnabled(False)
        row(actions_row, self.cycle, self.transport, self.repeat, self.frame_button)
        self.summary = caption(body)
        self.message("Open a vehicle to preview its lights.")
        self.mode = combo("Simulation mode", "Realistic follows linked vehicle functions. Inspect enables separate repeaters.")
        self.mode.addItem("Realistic", "realistic")
        self.mode.addItem("Inspection", "inspection")
        self.mode.setItemData(0, "Coupled turn signals, shared optics and brake priorities.", Qt.ToolTipRole)
        self.mode.setItemData(1, "Test separate mirror and side repeaters with independent lamp combinations.", Qt.ToolTipRole)
        self.mode.currentIndexChanged.connect(self.changed)
        self.mode_tabs = SectionTabs(self.mode)
        actions_row.addWidget(self.mode_tabs)
        self.solo_button = button("Solo", "Show only the selected light or group.", self.solo_selected)
        self.left_button = button("Left", "Isolate the vehicle's left lights.", lambda:self.isolate("left"))
        self.right_button = button("Right", "Isolate the vehicle's right lights.", lambda:self.isolate("right"))
        self.restore_button = tool("Restore previous light selection", "undo", self.restore_selection)
        self.restore_button.setEnabled(False)
        self.left_button.setCheckable(True)
        self.right_button.setCheckable(True)
        self.solo_button.setCheckable(True)
        row(actions_row, self.solo_button, self.left_button, self.right_button, self.restore_button)

        self.more_toggle, more = section(actions_row, "More lights")
        self.more = QGridLayout()
        self.more.setSpacing(XS)
        self.more.setHorizontalSpacing(S)
        more.addLayout(self.more)
        self.sides = combo("Headlight side", "Restrict the headlight pair only. Other functions keep their own side.")
        for text,side in (("Both headlights",""),("Left headlight","left"),("Right headlight","right")):
            self.sides.addItem(text,side)
        self.sides.currentIndexChanged.connect(self.user_changed)
        more.addWidget(self.sides)

        self.playback, anim = section(actions_row, "Playback")
        self.sequential = QCheckBox("Sequential indicators")
        self.sequential.setToolTip("Animate separate indicator segments from the centre outwards.")
        anim.addWidget(self.sequential)
        self.sequential.toggled.connect(self.user_changed)
        rates = form(anim)
        self.speed_row = number(rates,"Speed",(.1,4.),.1," ×",1.,"Speed of the preview clock.",decimals=1)
        self.speed = self.speed_row.field
        self.blink_row = number(rates,"Blink rate",(.25,4.),.05," Hz",1.5,"Indicator cycles per second.")
        self.frequency = self.blink_row.field
        self.rate = self.speed.value()
        self.speed.valueChanged.connect(self.adjust_speed)
        self.frequency.valueChanged.connect(self.changed)
        self.main.hide()
        self.build_projection()
        self._preview_before = self.tuning()
        for control in (*self.field_rows.values(), self.temp_row, self.speed_row, self.blink_row):
            control.begin.connect(self.begin_tune)
            control.finish.connect(self.finish_tune)
            control.cancelled.connect(self.cancel_tune)
            control.field.valueChanged.connect(self.record_tune)

    def build_projection(self):
        # The property tabs host these controls. The live switches below
        # remain available when another property tab is active.
        self.projection = QWidget()
        box = column(self.projection)
        self.group = combo("Projected light group", "Choose which beams to adjust in the preview.")
        self.group.currentIndexChanged.connect(self.load_values)
        self.projector_key = None
        self.link = tool("Selected lamp only","focus",self.load_values,checked=False,
                         tip="Edit only the projector selected on the vehicle. Turn off to edit the entire group.")
        self.link.setEnabled(False)
        row(box,self.group,self.link)
        self.group.activated.connect(lambda:self.light_changed())
        self.origin = Caption("", "muted")
        self.hint = QLabel("Preview only")
        self.hint.setObjectName("muted")
        self.hint.setToolTip("These beam settings stay in Studio. Use Surface for saved light colours.")
        self.hint.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row(box, self.origin, self.hint).setStretch(0, 1)
        self.fields, self.field_rows = {}, {}
        optics = form(box)
        self.tint = Tint("Projection colour", "Preview this beam colour. Save lamp colours under Surface.")
        self.tint.changed.connect(self.choose_color)
        field(optics, "Colour", self.tint)
        self.cone_header, cone = section(box, "Cone and aim",True)
        self.cone_header.hide()
        angles = form(cone)
        label_width = self.fontMetrics().horizontalAdvance("Outer cone")+4
        for grid in (optics,angles):
            grid.setColumnMinimumWidth(0,label_width)
        self.extra_toggle, details = section(box, "Output and temperature")
        extra = form(details)
        for key,label,lo,hi,step,unit,tip in (
                ("power","Power",0,2000,.5,"","Relative light power at one metre."),
                ("reach","Range",.05,300,.5," m","Maximum reach from the lamp."),
                ("inner","Inner cone",0,89.9,1,"°","Half-angle of full illumination."),
                ("outer","Outer cone",.1,90,1,"°","Half-angle at which illumination falls to zero."),
                ("falloff","Falloff",.25,4,.1,"","Attenuation exponent over distance."),
                ("pitch","Pitch",-90,90,.5,"°","Vertical offset from the native aim."),
                ("yaw","Yaw",-180,180,.5,"°","Horizontal offset from the native aim."),
                ("gain","Bulb output",0,8,.1," ×","Preview multiplier for the bulb and its projection.")):
            target = extra if key in ("yaw","gain") else optics if key in ("power","reach") else angles
            control = number(target,label,(lo,hi),step,unit,lo,"Preview only. "+tip,
                             logarithmic=key in ("power","reach"),on_reset=lambda k=key:self.reset_parameter(k))
            control.field.valueChanged.connect(lambda value,k=key:self.tune(k,value))
            self.field_rows[key] = control
            self.fields[key] = control.field
        self.heat = QWidget()
        details.addWidget(self.heat)
        heat = column(self.heat)
        self.heat_label = caption(heat,"Original headlight colour")
        self.temp_row = number(form(heat),"Temperature",(2000,12000),100," K",5500,
                               "Headlight colour temperature for the simulation only.",
                               decimals=0,on_reset=lambda:self.set_temperature(0))
        self.temperature = self.temp_row.field
        self.temperature.valueChanged.connect(self.set_temperature)
        row(heat, button("Warm", "3200 K", lambda:self.set_temperature(3200)),
                  button("Neutral", "5500 K", lambda:self.set_temperature(5500)),
                  button("Cool", "8500 K", lambda:self.set_temperature(8500)))
        details.addWidget(button("Reset group", "Restore source spotlight data or the group presets.", self.reset_group))
        self.projection.setEnabled(False)


    def message(self, text):
        self.summary.setText(text)
        self.summary.setVisible(bool(text))

    def enable(self, active):
        self.enabled = bool(active)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(self.enabled)
        if not active:
            self.frame_button.setEnabled(False)
            self.header.setText("Live preview")
            if hasattr(self,"inventory"):
                self.message(self.inventory)
        for control in (self.panel.preview,self.panel.braking):
            control.setEnabled(not active)
            control.setToolTip("Disable the simulator to use static preview." if active else "")
        if active:
            self.refresh()
        else:
            self.clock.stop()
            self.lights = ()
            self.view.update()
        self.panel.outline_projector()

    def emitter_materials(self):
        from lamp_preview import emitter_materials
        return emitter_materials(self.view.rows)

    def material_changed(self):
        if self.enabled and self.emitter_materials()!=getattr(self,"_emitter_materials",None):
            self.refresh(True)
        else:
            self.relight()

    def refresh(self, force=False, *, prepare=False, prepared=None):
        if not self.host.p:
            self.actions_bar.hide()
            self.clock.stop()
            self.optics, self.lights, self.surfaces = [], (), []
            self.merged = self.scene = self.token = None
            self.controlled.clear()
            self.draft_surfaces = self.draft_mask = None
            self.available.clear()
            self.projection.setEnabled(False)
            self.main.hide()
            self.message("Open a vehicle to preview its lights.")
            return
        cfg = self.host.p["config"]
        scene = (id(self.host.p),id(self.host.doc))
        if self.scene != scene:
            self.scene = scene
            self.clock.stop()
            self.optics, self.lights, self.surfaces = [], (), []
            self.merged = self.phase = None
            self.available.clear()
            self.controlled.clear()
            self.seconds,self.started = 0., time.monotonic()
            self.preview_roles.clear()
            self.parameters.clear()
            self.projector_key = None
            self.states.clear()
            self.token = None
            self.kelvin = 0
            self.display_temperature()
            self.rate = 1.
            self.speed_row.set_value(1.)
            self.blink_row.set_value(1.5)
            self.previous = None
            self.steady = False
            self.restore_button.setEnabled(False)
            self.restrict()
            self.draft_optics.clear()
            self._tuning = None
            self._preview_before = self.tuning()
            self.mode.setCurrentIndex(0)
            for w in [*self.buttons.values(), self.cycle, self.sequential]:
                with QSignalBlocker(w):
                    w.setChecked(False)
            with QSignalBlocker(self.sides):
                self.sides.setCurrentIndex(0)
            self.side = ""
        if not (self.enabled or prepare):
            return
        # An edited anchor can exist without visible emitter triangles. Rebuild
        # only when membership changes, retaining the draw ranges during drags.
        edited = set(cfg.get("light_positions",{})) | set(cfg.get("headlamp_aim",{}))
        active = frozenset(key for key in edited if not cfg.get("inactive_lamp_edits",{}).get(key))
        from lamp_preview import assembly_key, donor_key, source_key
        scan = source_key(self.host)
        token = (scan,id(self.view.parts),repr(cfg.get("lighting")),donor_key(self.host.p),active,assembly_key(cfg))
        if token==self.token and not force:
            self.relight()
            return
        self.token = token
        self.draft_optics.clear()
        self._emitter_materials = self.emitter_materials()
        self.merged = self.draft_surfaces = self.draft_mask = None
        self.optics, self.surfaces, self.controlled = [], [], set()
        self.available = set()
        self.lights = ()
        automatic = None
        if self.panel.token == scan:
            automatic = self.panel.automatic
        try:
            if isinstance(prepared,Exception):
                raise prepared
            self.records,self.space,self.optics = (prepared if prepared is not None else
                                                    collect(self.host,automatic,self.preview_roles))
            self.surfaces = [optic.surface for optic in self.optics if optic.surface]
            self.controlled = {surface.index for surface in self.surfaces} | self.space.unlit
            self.available = {o.kind for o in self.optics}
            self.available.update(o.turn_side for o in self.optics if o.turn_side)
            self.available.update(o.repeater for o in self.optics if o.repeater)
            if INDICATORS <= self.available:
                self.available.add("hazards")
            count = len({id(surface.indices) for surface in self.surfaces})
            if self.optics:
                estimate = "" if self.space.verified else "Offline estimate\n"
                self.header.setToolTip(estimate + f"Light regions   {count}\nFunctions   {len(self.available - {'hazards'})}")
                self.message("")
            else:
                self.header.setToolTip("")
                self.message("Select a surface and assign a light function.")
        except (ValueError,TypeError,KeyError,OSError,IndexError,ZeroDivisionError) as exc:
            self.message("Check the light assignments.")
            self.header.setToolTip(str(exc))
            self.summary.setToolTip(str(exc))
        self.populate()

    def populate(self):
        group = self.group.currentData()
        with QSignalBlocker(self.group):
            self.group.clear()
            for key,control in self.buttons.items():
                exists = key in self.available
                self.grid.removeWidget(control)
                self.more.removeWidget(control)
                control.setVisible(exists)
                if exists:
                    if key in GROUPS:
                        self.group.addItem(GROUPS[key].name,key)
                # Hidden controls remain inactive in changed(). Remember
                # their preference if a muted material is enabled again.
                # All off and a new scene still clear every control.
            self.group.setCurrentIndex(max(0,self.group.findData(group)))
        head = {o.side for o in self.optics if o.kind in HEADLAMPS}
        self.sides.setVisible(INDICATORS <= head)
        if not INDICATORS <= head:
            with QSignalBlocker(self.sides):
                self.sides.setCurrentIndex(0)
        self.more_toggle.setVisible(bool(self.available.difference(self.primary)) or INDICATORS <= head)
        self.blink_row.setVisible(bool(self.available & INDICATORS))
        self.blink_row.label.setVisible(bool(self.available & INDICATORS))
        self.projection.setEnabled(bool(self.group.count()))
        if self.solo and not any(o.key in self.solo for o in self.optics):
            self.restrict()
        self.sequences = {}
        # Repeaters at the front and rear blink together. Only separate
        # segments of a given assembly can take part in an outward sweep.
        sequences = {}
        for o in self.optics:
            if o.kind in INDICATORS:
                sequences.setdefault((o.kind,o.aim[0]),[]).append(o)
        for lamps in sequences.values():
            offsets = sorted({round(o.order,5) for o in lamps})
            rank = {offset:int(14*i/max(1,len(offsets)-1)) for i,offset in enumerate(offsets)}
            self.sequences.update((o.key,rank[round(o.order,5)]) for o in lamps)
        sequential = any(self.sequences.values())
        self.sequential.setVisible(sequential)
        if not sequential:
            with QSignalBlocker(self.sequential):
                self.sequential.setChecked(False)
        self.main.setVisible(bool(self.optics))
        self.actions_bar.setVisible(bool(self.optics))
        self.inventory = self.summary.text()
        self.layout_groups()
        self.load_values()
        self.changed()

    def pin_actions(self, pinned):
        """Keep the original three buttons above the scroll area on short displays."""
        if self.pinned == pinned:
            return
        self.pinned = pinned
        if pinned:
            layout = self.host.inspector.layout()
            layout.insertWidget(layout.indexOf(self.host.tabs), self.actions_bar)
        else:
            self.main.layout().insertWidget(0, self.actions_bar)
        self.actions_bar.setVisible(bool(self.optics))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.layout_groups()

    def layout_groups(self):
        if not self.available:
            return
        columns = 1 if self.width() < 260 else 2
        for grid,primary in ((self.grid,True),(self.more,False)):
            items = [b for k,b in self.buttons.items() if k in self.available and (k in self.primary)==primary]
            for i,control in enumerate(items):
                if columns!=self.columns or grid.indexOf(control)<0:
                    grid.removeWidget(control)
                    grid.addWidget(control,i//columns,i%columns)
        self.columns = columns

    @staticmethod
    def projector(optic):
        return optic.anchor or optic.contact or optic.key.partition("@")[0]

    def focus(self,selection):
        """Narrow edits to one physical projector, including its shared chips."""
        lamps = {self.projector(o):o for o in selection}
        optic = next(iter(lamps.values())) if len(lamps)==1 else None
        self.projector_key = self.projector(optic) if optic else None
        with QSignalBlocker(self.link):
            self.link.setChecked(bool(optic))
        if optic:
            with QSignalBlocker(self.group):
                self.group.setCurrentIndex(self.group.findData(optic.kind))
        self.load_values()

    def scoped_lamps(self,key):
        if not self.projector_key:
            return []
        return [o for o in self.optics if key in (o.kind,o.turn_side) and self.projector(o)==self.projector_key]

    def scope_key(self):
        key = self.group.currentData()
        return (key,self.projector_key) if self.link.isChecked() and self.link.isEnabled() else key

    def settings(self,kind,optic):
        base = self.parameters.get(kind,{})
        own = self.parameters.get((kind,self.projector(optic)))
        return {**base,**own} if own else base

    def spotlight(self):
        key = self.scope_key()
        return self.scoped_lamps(key[0]) if isinstance(key,tuple) else ()

    def light_changed(self):
        # Direct interactions should be visible even when the preview was off.
        if not self.enabled and self.optics:
            self.set_states(self.group.currentData())

    def group_defaults(self):
        key = self.group.currentData()
        if not key:
            return {}, ()
        preset = GROUPS[key]
        scoped = self.scoped_lamps(key)
        self.link.setEnabled(bool(scoped))
        if not scoped:
            with QSignalBlocker(self.link):
                self.link.setChecked(False)
        optics = scoped if self.link.isChecked() else [o for o in self.optics if key in (o.kind, o.turn_side)]
        params = dict(power=preset.power,reach=preset.reach,inner=preset.inner,outer=preset.outer,
                      falloff=2.,yaw=0.,pitch=0.,gain=1.)
        if optics:
            params.update(optics[0].photometry or {})
        if self.link.isChecked():
            params.update(self.parameters.get(key,{}))
        return params, optics

    def load_values(self,*_):
        defaults, optics = self.group_defaults()
        if not optics:
            self.origin.setText("No matching projection")
            return
        key = self.group.currentData()
        from emitter_panel import light_name
        sources = {o.source for o in optics}
        if any(o.turn_side for o in optics):
            name = "Combined brake and indicator"
        elif self.link.isChecked():
            name = light_name(key, optics[0].side)
        elif sources == {"Surface assignment"}:
            name = "Manual assignment"
        elif sources == {"Imported joint"}:
            name = "Imported lights"
        elif sources.issubset({"Optional donor joint","Fitted donor"}):
            name = "Donor lights"
        else:
            name = "All matching lights"
        self.origin.setText(name)
        self.origin.setToolTip("\n".join(sorted(sources)))
        params = {**defaults, **self.parameters.get(self.scope_key(),{})}
        for name,control in self.field_rows.items():
            value = params[name]
            spin = control.field
            # A punctual source may exceed the useful slider range.
            with QSignalBlocker(spin):
                lo, hi = control.preview_range
                spin.setRange(min(lo,defaults[name],value), max(hi,defaults[name],value))
            control.set_value(value)
            control.set_reset(defaults[name])
        self.heat.setVisible(key in HEADLAMPS)
        self.refresh_tint(optics)
        self.panel.outline_projector()

    def refresh_tint(self,optics=None):
        key = self.group.currentData()
        if not key:
            return
        if not optics:
            optics = self.group_defaults()[1]
        colors = {tuple(project(o,self.space,self.records,self.host.p["config"],
                                self.settings(key,o),self.view.rows,self.kelvin,
                                self.host.doc["materials"],function=key)[0].color) for o in optics}
        if colors:
            self.color = next(iter(colors))
            self.tint.display(self.color)
            if len(colors)>1:
                self.tint.mixed()

    def tuning(self):
        return deepcopy(self.parameters), self.kelvin, self.speed.value(), self.frequency.value()

    def restore_tuning(self,state):
        self.parameters, self.kelvin, rate, freq = deepcopy(state)
        self.speed_row.set_value(rate)
        self.blink_row.set_value(freq)
        self.adjust_speed(rate)
        self.display_temperature()
        self.load_values()
        self._preview_before = self.tuning()
        self.relight()

    def begin_tune(self):
        self._tuning = self.tuning()

    def cancel_tune(self):
        if self._tuning is not None:
            self.restore_tuning(self._tuning)

    def finish_tune(self):
        self._tuning = None
        self.record_tune()

    def record_tune(self,*_):
        if self._tuning is None:
            after = self.tuning()
            if after != self._preview_before:
                self.panel.remember("preview",self._preview_before)
                self._preview_before = after

    def tune(self,name,value):
        key = self.group.currentData()
        if not key:
            return
        self.light_changed()
        values = self.parameters.setdefault(self.scope_key(),{})
        values[name] = value
        if name in ("inner","outer"):
            inner = self.fields["inner"].value()
            outer = self.fields["outer"].value()
            if inner>=outer:
                if name=="inner":
                    values["outer"] = min(90.,inner+.1)
                else:
                    values["inner"] = max(0.,outer-.1)
                self.load_values()
        self.relight()

    def choose_color(self,color):
        self.light_changed()
        self.parameters.setdefault(self.scope_key(),{})["color"] = color
        self.refresh_tint()
        self.record_tune()
        self.relight()

    def reset_parameter(self,name):
        key = self.scope_key()
        values = self.parameters.get(key,{})
        values.pop(name,None)
        if name in ("inner","outer"):
            params = {**self.group_defaults()[0],**values}
            if params["inner"] >= params["outer"]:
                values.pop("outer" if name=="inner" else "inner",None)
        if not values:
            self.parameters.pop(key,None)
        self.load_values()
        self.record_tune()
        self.relight()

    def reset_group(self):
        key = self.scope_key()
        self.parameters.pop(key,None)
        if key in HEADLAMPS:
            self.kelvin = 0
            self.display_temperature()
        self.load_values()
        self.record_tune()
        self.relight()

    def display_temperature(self):
        self.temp_row.set_value(self.kelvin or 5500)
        self.heat_label.setText("Temperature override" if self.kelvin else "Original headlight colour")

    def set_temperature(self,value):
        self.kelvin = int(max(2000,min(value,12000))) if value else 0
        self.display_temperature()
        # The temperature control belongs to the headlight pair. A prior
        # manual preview tint must not silently hide this new adjustment.
        if self.kelvin:
            for key,settings in self.parameters.items():
                group = key[0] if isinstance(key,tuple) else key
                if group in HEADLAMPS:
                    settings.pop("color",None)
        self.refresh_tint()
        self.record_tune()
        self.relight()

    def user_changed(self,*_):
        self.steady = False
        if self.sender() in self.buttons.values():
            with QSignalBlocker(self.cycle):
                self.cycle.setChecked(False)
        if not self.enabled:
            self.enable(True)
        self.changed()

    def start_cycle(self,checked):
        if checked:
            self.steady = False
            if not self.enabled:
                self.enable(True)
            self.restart()
        self.changed()

    def set_states(self,*groups):
        if not self.enabled:
            self.enable(True)
        with QSignalBlocker(self.cycle):
            self.cycle.setChecked(False)
        for key,control in self.buttons.items():
            with QSignalBlocker(control):
                control.setChecked(key in groups and key in self.available)
        self.steady = False
        self.changed()

    def changed(self,*_):
        self.states = {k for k,b in self.buttons.items() if b.isChecked() and k in self.available}
        self.side = self.sides.currentData()
        self.relight()

    def snapshot(self):
        return (frozenset(self.states),self.isolation,self.solo,self.side,self.steady,
                self.cycle.isChecked(),self.playing,self.now())

    def stash(self):
        if not self.solo and not self.isolation:
            self.previous = self.snapshot()
            self.restore_button.setEnabled(True)

    def restrict(self,side="",solo=frozenset()):
        self.isolation = side
        self.solo = solo
        self.left_button.setChecked(side=="left")
        self.right_button.setChecked(side=="right")
        self.solo_button.setChecked(bool(solo))

    def restore_selection(self):
        if self.previous is not None:
            states,side,solo,head,steady,cycle,playing,seconds = self.previous
            self.previous = None
            self.restore_button.setEnabled(False)
            self.restrict(side,solo)
            with QSignalBlocker(self.sides):
                self.sides.setCurrentIndex(max(0,self.sides.findData(head)))
            self.set_states(*states)
            with QSignalBlocker(self.cycle):
                self.cycle.setChecked(cycle)
            self.steady = steady
            self.seek(seconds)
            if playing:
                self.play()
            else:
                self.pause()

    def isolate(self,side):
        if self.isolation == side:
            self.restore_selection()
            return
        self.stash()
        self.restrict(side)
        with QSignalBlocker(self.sides):
            self.sides.setCurrentIndex(0)
        self.set_states(*(self.states or self.available))

    def solo_selected(self):
        if self.solo:
            self.restore_selection()
            return
        key = self.group.currentData()
        if self.panel.mode.currentIndex()==2:
            selected = self.spotlight() or [o for o in self.optics if key in (o.kind,o.turn_side)]
        else:
            selected = self.panel.selected_optics()
        if not selected:
            self.solo_button.setChecked(False)
            self.message("Select a light or group first.")
            return
        self.stash()
        self.restrict(solo=frozenset(o.key for o in selected))
        with QSignalBlocker(self.sides):
            self.sides.setCurrentIndex(0)
        self.set_states(*(key if key and key in (o.kind,o.turn_side) else o.kind for o in selected))

    def frame_lights(self):
        """Pan toward the active footprint, independently of source orientation."""
        if not self.lights:
            return
        import math
        x,_,z = self.lights[0].direction
        if math.hypot(x,z)<.01:
            x,_,z = self.lights[0].position
        angle = math.degrees(math.atan2(x,z))
        v = self.view
        self.host.camera_picker.setCurrentIndex(0)
        v.perspective = True
        v.yaw = (36.-angle+180.)%360.-180.
        v.pitch = 25.
        v.zoom = .43
        v.pan[:] = (-1.,.75)
        v.update()

    def all_on(self):
        self.stash()
        self.restrict()
        with QSignalBlocker(self.sides):
            self.sides.setCurrentIndex(0)
        self.set_states(*self.available)
        self.steady = True
        self.seek(0)
        self.pause()

    def all_off(self):
        self.stash()
        self.restrict()
        self.set_states()

    def reset(self):
        self.previous = None
        self.restore_button.setEnabled(False)
        self.restrict()
        self.parameters.clear()
        self.preview_roles.clear()
        self.set_states()
        with QSignalBlocker(self.sides):
            self.sides.setCurrentIndex(0)
        with QSignalBlocker(self.sequential):
            self.sequential.setChecked(False)
        self.mode.setCurrentIndex(0)
        self.kelvin = 0
        self.display_temperature()
        self.blink_row.set_value(1.5)
        self.speed_row.set_value(1.)
        self.rate = 1.
        self.record_tune()
        self.refresh(True)
        self.restart()

    def now(self):
        return self.seconds + ((time.monotonic()-self.started)*self.rate if self.playing else 0.)

    def seek(self,seconds):
        self.seconds = max(0.,float(seconds))
        self.started = time.monotonic()
        self.tick()

    def adjust_speed(self,value):
        self.seek(self.now())
        self.rate = value
        self.relight()

    def transport_click(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def pause(self):
        self.seconds = self.now()
        self.playing = False
        self.clock.stop()
        self.transport.setText("Play")
        self.transport.setIcon(icon("play",size=16))
        self.tick()

    def play(self):
        if not self.playing:
            self.started = time.monotonic()
        self.playing = True
        self.steady = False
        self.transport.setText("Pause")
        self.transport.setIcon(icon("pause",size=16))
        self.relight()

    def restart(self):
        self.seek(0)
        self.play()

    def relight(self):
        if not self.enabled:
            return
        animated = self.cycle.isChecked() or bool(self.states & (INDICATORS | {"hazards","mirror","side"}))
        if self.playing and self.optics and animated:
            if not self.clock.isActive():
                self.clock.start()
        else:
            self.clock.stop()
        self.phase = None
        self.tick()

    def tick(self):
        if not self.enabled:
            return
        t = self.now()
        states = self.states.copy()
        cycle = None
        if self.cycle.isChecked() and self.group.count():
            index = int(t/2.) % self.group.count()
            cycle = self.group.itemData(index)
            states = {cycle}
        if "hazards" in states:
            states.update(INDICATORS)
        if "high" in states:
            # The high setting replaces low only where a single optic is shared.
            shared = {o.key.partition("/")[0] for o in self.optics
                      if o.kind=="high" and o.source in ("Shared low-beam optic","Single optic (high-beam preview only)")}
        else:
            shared = set()
        # A combined stop/turn circuit follows its own turn signal for BOTH
        # phases. During the dark half the pedal must not relight that side.
        turning = states & INDICATORS
        phase = t*self.frequency.value()%1.
        flash = INDICATORS | {"mirror","side"}
        if not self.steady and phase>=.5:
            states.difference_update(flash)
        signals = not self.steady and self.sequential.isChecked() and bool(states & flash)
        step = int(phase*40) if signals else 0
        if not self.host.p:
            self.refresh()
            return
        hidden = getattr(self.view,"hidden",())
        key = (states, turning, step, frozenset(hidden),cycle)
        if self.phase==key:
            return
        self.phase = key
        if cycle:
            self.header.setText("Cycling " + GROUPS[cycle].name.lower())
            self.message("")
        else:
            self.header.setText("Live preview")
            self.message("All lights held on" if self.steady else getattr(self,"inventory",""))
        inspection = self.mode.currentData()=="inspection"
        beams = {}
        pose = self.openings.pose if self.openings is not None else None
        if pose is not None and pose.parts is not self.view.parts:
            pose = None
        cfg = self.host.p["config"]
        for optic in self.optics:
            kind = optic.turn_side if optic.turn_side in turning else optic.kind
            lit = optic.static or kind in states
            if optic.repeater and not optic.static:
                coupled = not inspection or "hazards" in states or bool(cycle) or bool(self.solo)
                lit = (lit and coupled) or optic.repeater in states
            if self.solo and optic.key not in self.solo:
                lit = False
            if ((kind=="low" and optic.key.partition("/")[0] in shared) or
                    (kind=="tail" and "brake" in states and optic.source=="Shared brake optic")):
                lit = False
            if optic.surface:
                optic.surface.color[:] = (0.,0.,0.)
                if (self.view.parts[optic.surface.index][0] in hidden or
                        (getattr(pose, "isolated", None) and not pose.contains(optic.surface))):
                    lit = False
            if not lit:
                continue
            if signals and optic.kind in INDICATORS:
                order = self.sequences[optic.key]
                if step<order:
                    continue
            for lamp in ((optic,optic.partner) if optic.partner else (optic,)):
                if ((self.isolation and lamp.side!=self.isolation) or
                        (kind in HEADLAMPS and self.side and lamp.side!=self.side)):
                    continue
                if lamp.key in self.draft_optics:
                    lamp = replace(lamp,**self.draft_optics[lamp.key])
                beam,glow = project(lamp,self.space,self.records,cfg,self.settings(kind,lamp),
                                    self.view.rows,self.kelvin,self.host.doc["materials"],function=kind)
                if lamp.surface:
                    lamp.surface.color[:] = glow
                if beam.intensity>0 and any(beam.color):
                    # Multiple chips behind the same lens share a single projector.
                    identity = (kind,self.projector(lamp))
                    if identity not in beams or beam.intensity>beams[identity].intensity:
                        beams[identity] = posed_beam(beam, optic.surface, pose)
        self.lights = tuple(sorted(beams.values(),key=lambda light:-light.intensity))
        self.frame_button.setEnabled(bool(self.lights))
        self.view.update()

    def preview_mask(self,optics,mask="",png=None):
        """Keep colours and draw ranges shared. Only replace masks on explicit edits."""
        token = (tuple(o.key for o in optics),mask,png) if mask else None
        if token==self.draft_mask:
            return
        self.draft_mask = token
        self.draft_surfaces = self.merged = None
        if mask:
            from lamp_simulation import surface_mask
            masks = {id(o.surface):surface_mask(dict(mask=mask,png=png),self.host.doc["materials"][o.material])
                     for o in optics if o.surface and 0<=o.material<len(self.host.doc["materials"])}
            self.draft_surfaces = [p._replace(mask=masks[id(p)]) if id(p) in masks else p
                                   for p in self.surfaces]

    def combined(self,overlay):
        """Keep the island index buffer valid while the lamp colours animate."""
        if not self.enabled:
            return overlay
        layers = self.draft_surfaces if self.draft_surfaces is not None else self.surfaces
        if not overlay:
            return layers
        if self.merged is None or self.merged[0] is not overlay:
            selected = [part for part in overlay if part.selected]
            self.merged = overlay,[*selected,*layers]
        return self.merged[1]
