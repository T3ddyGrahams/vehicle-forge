"""Source lighting workspace. Selection never writes to the project."""
import base64
from collections import Counter
from typing import NamedTuple
from pathlib import Path
import numpy as np
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QTreeWidget,QTreeWidgetItem,
    QAbstractItemView,QLabel,QLineEdit,QCheckBox,QFileDialog,QMessageBox)
from PySide6.QtGui import QPixmap
from PySide6.QtCore import Qt, QSignalBlocker, QEvent
from editor_widgets import SectionTabs, tool
from lighting_controls import (button, caption, Tint, column, combo, field, form,
                               lamp_label, number, row, section)
from light_assignments import (FUNCTIONS,MASKS,primitives,triangles,islands,fingerprint,
                               resolve_auto,resolve,custom_image,mapped_texture)


class Surface(NamedTuple):
    index: int
    indices: np.ndarray
    color: list
    selected: bool
    mask: bool | str = False


class RearSignal(NamedTuple):
    tone: str
    combined: bool

    def appearance(self):
        from lamp_simulation import AMBER, GROUPS, RED
        channel = "brake" if self.combined else "left"
        return dict(color=RED if self.tone=="red" else AMBER, strength=GROUPS[channel].strength)


def functions(role, marker):
    if role=="brake" and isinstance(marker, RearSignal) and marker.combined:
        return ("brake", "rear")
    return (role,)


def _find_lights(source, doc, data, cfg, rows):
    rear, middle, bounds = {}, [], []
    scan = resolve_auto(source, doc, data, cfg, rows, rear, middle, bounds)
    return (*scan, rear, middle, bounds)


def _prepare_lights(host, roles):
    """Prepare both editors in one pass. No Qt objects cross into the worker."""
    from types import SimpleNamespace
    from activity import read_task
    from light_simulator import collect

    view = host.view
    tier = host.lod.currentIndex()
    inputs = SimpleNamespace(
        p=host.p, doc=host.doc, data=host.data,
        material_editor=SimpleNamespace(original=host.material_editor.original),
        lod=SimpleNamespace(currentIndex=lambda: tier),
        view=SimpleNamespace(rows=view.rows, source_bounds=view.source_bounds,
                             part_keys=view.part_keys, parts=view.parts))
    def prepare():
        scan = _find_lights(Path(inputs.p["source"]), inputs.doc, inputs.data,
                            inputs.p["config"], inputs.view.rows)
        try:
            preview = collect(inputs, scan, roles)
        except (ValueError,TypeError,KeyError,OSError,IndexError,ZeroDivisionError) as exc:
            # Even without a simulation, the detected surfaces remain editable.
            preview = exc.with_traceback(None)
        return scan, preview

    # read_task blocks editing. The status and recovery timers also sync GUI
    # values to the project, so keep them from writing during this short read.
    with QSignalBlocker(host.dirty_tick), QSignalBlocker(host.backup):
        result = read_task(host, "Finding lights…", prepare)
    if hasattr(inputs, "_lamp_switches"):
        host._lamp_switches = inputs._lamp_switches
    return result


class LightingPanel(QWidget):
    def __init__(self,host):
        super().__init__()
        self.host=host
        self.overlay=[]
        self.token=None
        self.tree_items={}
        self.undo,self.redo=[],[]
        self.color=[1.,1.,1.]
        self.png=None
        self.selecting = False
        self.anchor = None
        self.selected = ()
        self.pending = False
        self.drawing = None
        self.source_mask = None
        self.before = None
        self.automatic = None
        self._compact = None
        self._watched = None
        self._outlined = None
        self._project = None

        from emitter_panel import EmitterPanel
        from light_simulator import LightSimulator
        from lamp_simulation import GROUPS
        box = column(self)
        self.mode = combo("Light properties","Edit an assignment, its attachment, or its simulated projection.")
        self.mode.addItems(["Emissive surfaces","Light emitters","Projected light"])
        self.mode_tabs = SectionTabs(self.mode, labels={0:"Surface",1:"Position",2:"Projection"})
        history = QWidget()
        actions = QHBoxLayout(history)
        actions.setSpacing(0)
        actions.setContentsMargins(0,0,0,0)
        self.undo_button = tool("Undo light edit","undo",lambda:self.history(False))
        self.redo_button = tool("Redo light edit","redo",lambda:self.history(True))
        actions.addWidget(self.undo_button)
        actions.addWidget(self.redo_button)
        self.history_changed()
        self.properties, props = section(box,"Light properties",True,history)
        props.addWidget(self.mode_tabs)
        self.emitters = EmitterPanel(host)
        self.emitters.panel = self
        self.emitters.undo, self.emitters.redo = self.undo,self.redo
        self.emitters.hide()
        self.simulator = LightSimulator(self)
        self.simulator.projection.hide()
        self.surfaces = QWidget()
        props.addWidget(self.surfaces)
        props.addWidget(self.emitters)
        props.addWidget(self.simulator.projection)
        box.addWidget(self.simulator)
        self.mode.currentIndexChanged.connect(self.switch_mode)
        body = column(self.surfaces)
        self.quick = combo("Assigned surface","Click the model to select a light. Ctrl-click to add a surface.")
        self.quick.activated.connect(self.select_quick)
        body.addWidget(self.quick)
        self.prompt = "Click a light on the model."
        self.detail = caption(body,self.prompt)
        self.assignment = QWidget()
        body.addWidget(self.assignment)
        edit = column(self.assignment)
        self.assignment.hide()
        self.attachment = caption(edit)
        self.role = combo("Light function","Choose the function to save on the selected geometry.")
        for key,name in FUNCTIONS.items():
            self.role.addItem(name,key)
        self.mask = combo("Emission mask","Native switch uses a matching socket. Other masks export fixed emission.")
        self.mask.addItems(MASKS)
        self.tint = Tint("Emission colour","Surface colour where supported. Beam colours are preview only.")
        self.tint.changed.connect(self.choose_color)
        fields = form(edit)
        field(fields,"Function",self.role)
        source = QWidget()
        self.image = QLabel()
        self.image.setFixedSize(48,26)
        self.image.setAlignment(Qt.AlignCenter)
        row(column(source),self.mask,self.image)
        field(fields,"Source",source)
        field(fields,"Colour",self.tint)
        self.power = number(fields,"Intensity",(0,100),.1," ×",10,
                            "Surface emission multiplier. Click Apply to save for compilation.",
                            logarithmic=True)
        self.strength = self.power.field
        self.load_png = button("Load PNG…","Use a local PNG as an emission mask.",self.choose_mask)
        edit.addWidget(self.load_png)
        self.scope = caption(edit)
        self.apply_button = button("Apply","Save this assignment to the project. Compile to install.",self.apply,"check")
        self.apply_button.setObjectName("primary")
        row(edit,self.apply_button,
            button("Exclude","Remove automatic assignment and keep the original material.",
                   lambda:self.change({"role":"ignore"})),
            button("Restore auto","Remove the manual assignment and restore detection.",lambda:self.change(None)))
        self.browser, browse = section(body,"Browse all surfaces")
        self.info = caption(browse,"Open a vehicle to begin.")
        self.connection = caption(browse)
        self.connection.hide()
        self.functions = combo("Filter functions","Filter geometry by assigned light function.")
        self.functions.addItem("All functions",None)
        for key,name in FUNCTIONS.items():
            self.functions.addItem(name,key)
        browse.addWidget(self.functions)
        self.search=QLineEdit()
        self.search.setAccessibleName("Find surfaces")
        self.search.setPlaceholderText("Search meshes, materials or status")
        browse.addWidget(self.search)
        self.tree=QTreeWidget()
        self.tree.setAccessibleName("Vehicle surfaces and light assignments")
        self.tree.setHeaderLabels(["Mesh / surface","Assignment"])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(154)
        self.tree.setColumnWidth(0,148)
        self.tree.setUniformRowHeights(True)
        browse.addWidget(self.tree)
        row(browse,button("Detect lights","Rescan automatic assignments. Manual edits are retained.",lambda:self.refresh(True)),
            button("Reset edits","Clear all manual light surface edits after confirmation.",self.reset))
        self.advanced, temporary = section(browse,"Preview tools")
        self.preview = QCheckBox("Static emission preview")
        self.braking = QCheckBox("Brake pressed in static preview")
        temporary.addWidget(self.preview)
        temporary.addWidget(self.braking)
        self.preview_role = combo("Temporary function","Assign a function to the selection until Reset or another project opens.")
        for key,preset in GROUPS.items():
            self.preview_role.addItem(preset.name,key)
        row(temporary,self.preview_role,button("Preview only","Temporarily assign the selected function.",self.assign_preview))
        temporary.addWidget(button("Advanced preview…","Open additional lighting preview tools.",host.lighting_dialog))
        self.functions.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(self.filter)
        self.tree.itemExpanded.connect(self.expand)
        self.tree.itemSelectionChanged.connect(self.selection)
        self.preview.toggled.connect(self.highlight)
        self.braking.toggled.connect(self.highlight)
        self.role.currentIndexChanged.connect(self.property_changed)
        self.mask.currentIndexChanged.connect(self.property_changed)
        self.strength.valueChanged.connect(self.property_changed)
        self.power.begin.connect(self.begin_strength)
        self.power.finish.connect(self.finish_strength)
        self.power.cancelled.connect(self.cancel_strength)
        self.paint_button()
        self.mapping_scope()

    def showEvent(self,event):
        super().showEvent(event)
        area = getattr(self.host,"page_widgets",{}).get("Lighting")
        if area is not None and self._watched is None:
            self._watched = area.viewport()
            self._watched.installEventFilter(self)
        if self._watched is not None:
            self.adapt(self._watched.height())

    def hideEvent(self,event):
        self.simulator.pin_actions(False)
        super().hideEvent(event)

    def eventFilter(self,obj,event):
        if obj is self._watched and event.type()==QEvent.Resize:
            self.adapt(event.size().height())
        return super().eventFilter(obj,event)

    def adapt(self,height):
        if self.isVisible() and hasattr(self.host,"inspector"):
            # Measure the entire inspector so pinning cannot flip its own breakpoint.
            self.simulator.pin_actions(self.host.inspector.height()<520)
        compact = height<660
        if compact==self._compact:
            return
        self._compact = compact
        self.simulator.cone_header.setChecked(not compact)
        self.simulator.cone_header.setVisible(compact)
        self.emitters.aim_header.setChecked(not compact)
        self.emitters.aim_header.setVisible(compact)
        self.detail.setVisible(not compact)
        self.emitters.origin_note.setVisible(not compact)

    def show_simulator(self):
        if getattr(self.host.view,"lighting",None) is not self:
            self.host.navigate(11)
        self.simulator.header.setChecked(True)
        self.simulator.enable(True)

    def history_changed(self):
        self.undo_button.setEnabled(bool(self.undo))
        self.redo_button.setEnabled(bool(self.redo))

    def remember(self,kind,state):
        self.undo.append((kind,state))
        self.redo.clear()
        self.history_changed()

    def history(self,forward=False):
        src,dest = (self.redo,self.undo) if forward else (self.undo,self.redo)
        if not src or not self.host.p:
            return
        kind,state = src.pop()
        if kind=="surface":
            dest.append((kind,self.host.p["config"].get("lighting")))
            self.set_state(state,False)
        elif kind=="anchor":
            emitter = self.emitters
            key,previous = state
            dest.append((kind,(key,emitter.snapshot())))
            if emitter.saved is not None and key in emitter.records:
                emitter.pick(key)
            emitter.apply(previous)
            if emitter.saved is None:
                self.simulator.refresh(prepare=True)
                self.connect_selection()
        elif kind=="preview":
            dest.append((kind,self.simulator.tuning()))
            self.simulator.restore_tuning(state)
        else:
            dest.append((kind,self.draft_values()))
            self.restore_draft(state)
        self.history_changed()

    def assign_preview(self):
        if not self.keys():
            self.detail.setText("Select a surface or island first.")
            return
        key=self.preview_role.currentData()
        self.simulator.refresh()
        self.simulator.preview_roles.update(dict.fromkeys(self.keys(),key))
        self.simulator.token=None
        self.show_simulator()
        self.simulator.set_states(*self.simulator.states,key)

    def switch_mode(self,index):
        self.surfaces.setVisible(index==0)
        self.emitters.setVisible(index==1)
        self.simulator.projection.setVisible(index==2)
        self.properties.setChecked(True)
        previous = self.selected_optics()
        if index!=1:
            self.emitters.stop()
        self.refresh()
        if index==2 and previous:
            self.simulator.focus(previous)
        if index==1 and previous:
            anchor = next((o.anchor for o in previous if o.anchor in self.emitters.records),None)
            if anchor:
                self.emitters.pick(anchor)

    def refresh(self,force=False):
        h=self.host
        if not h.p:
            self.simulator.refresh()
            return
        actual = getattr(h.view,"lighting",None) is self and hasattr(h.view,"source_bounds")
        cfg=h.p["config"]
        from lamp_preview import source_key
        token=source_key(h)
        prepared=None
        if token!=self.token or force:
            identity = (id(h.p),id(h.doc))
            if self._project!=identity:
                self._project = identity
                self.anchor = None
                self.selected = ()
                self.undo.clear()
                self.redo.clear()
                with QSignalBlocker(self.tree):
                    self.tree.clearSelection()
                if actual and not self.token:
                    with QSignalBlocker(self.mode):
                        self.mode.setCurrentIndex(2)
                    self.mode_tabs.refresh()
                    self.surfaces.hide()
                    self.simulator.projection.show()
            self.overlay=[]
            self.digest=fingerprint(getattr(getattr(h,"material_editor",None),"original",None) or h.doc,h.data)
            self.prims={"%s:%s"%pair:p for pair,p in primitives(h.doc,cfg) if "material" in p}
            self.auto={}
            self.side_hints = {}
            self.rear={}
            self.warning=""
            self.islands={}
            try:
                self.automatic=None
                if (actual and h.isVisible() and not h.proc and not getattr(h,"reading",False)
                        and (force or self.simulator.scene!=identity or self.simulator.token is None)):
                    from activity import CancelledError
                    roles=dict(self.simulator.preview_roles) if self.simulator.scene==identity else {}
                    try:
                        self.automatic,prepared=_prepare_lights(h,roles)
                    except CancelledError:
                        from project_sections import Page
                        self.token=None
                        h.navigate(Page.OVERVIEW)
                        h.statusBar().showMessage("Light detection cancelled",3000)
                        return
                else:
                    self.automatic=_find_lights(Path(h.p["source"]),h.doc,h.data,cfg,h.view.rows)
                lamps,regions,white,led,self.rear,middle,bounds=self.automatic
                from lamp_preview import combined_turn, rear_tone, surface_roles
                for key,role,ids,item in surface_roles(h.doc,h.view.rows,cfg,lamps,regions,
                                                       self.rear,white,led,include_review=True):
                    root=key.rsplit(":",1)[0]
                    lamp=lamps.get(item.get("signalKey",key),{})
                    if lamp.get("side") in ("left", "right", "center"):
                        self.side_hints.setdefault(root,set()).add(lamp["side"])
                    if role=="indicator":
                        role="side" if abs(lamp.get("yaw",0))==90 or lamp.get("mirrorIndicator") else (
                            "rear" if lamp.get("yaw") else "front")
                    confidence=item.get("confidence") or lamp.get("confidence","medium")
                    label=("Static source texture" if item.get("static") else
                           "Review" if role=="review" else "Auto "+confidence)
                    # A strip split at UV seams need not share the cluster's
                    # first vertex. Index all its vertices once, without a
                    # second connected-component scan on each filter change.
                    vertices=self.auto.setdefault(root,{})
                    marker=None
                    if not item.get("static"):
                        turn=combined_turn(lamp) if role=="brake" else ""
                        tone="red" if turn else rear_tone(lamp) if role=="rear" else ""
                        if tone:
                            marker=RearSignal(tone,bool(turn))
                            label+=(" combined "+turn+" red rear indicator" if turn else " "+tone)
                    value=(role,label,marker)
                    for i in ids:
                        vertices.setdefault(i,value)
            except (ValueError,KeyError,IndexError,OSError) as exc:
                self.warning="Check the remaining light assignments."
                self.info.setToolTip(str(exc))
                if hasattr(h,"say"):h.say("Light detection: "+str(exc),"warning")
            else:
                self.info.setToolTip("")
            self.token=token
            self.rebuild()
        self.simulator.refresh(force,prepare=actual,prepared=prepared)
        if self.mode.currentIndex()==2 and not self.simulator.optics:
            self.mode.setCurrentIndex(0)
            return
        if self.mode.currentIndex():
            self.overlay=[]
            self._outlined = None
            if self.mode.currentIndex()==1:
                self.emitters.start()
            else:
                self.outline_projector()
        else:
            self.highlight()
            if self.pending:
                self.preview_values()

    @property
    def changes(self):
        return self.host.p["config"].get("lighting",{}).get("changes",{})

    def resolve_rows(self):
        """Apply whole-surface edits first, then more specific island edits."""
        self.resolved=dict(self.auto)
        split={}
        for key in self.changes:
            root=key.rsplit(":",1)[0] if key.count(":")==2 else key
            if root in self.prims:
                split.setdefault(root,[]).append(key)
        for root,keys in split.items():
            vertices=self.resolved[root]=dict(self.auto.get(root,{}))
            groups=self.groups(root)
            for k in sorted(keys,key=lambda s:s.count(":")):
                role=self.changes[k]["role"]
                status="Excluded" if role=="ignore" else "Manual"
                ids=groups.values() if k==root else [groups.get(int(k.rsplit(":",1)[1]),())]
                for part in ids:
                    vertices.update(dict.fromkeys(part,(role,status,k)))
        self.options={k:set(v.values()) for k,v in self.resolved.items()}

    def assignments(self,key):
        if key in self.prims:
            return self.options.get(key,())
        root,n=key.rsplit(":",1)
        match=self.resolved.get(root,{}).get(int(n))
        return (match,) if match else ()

    def state(self,key):
        choices=self.assignments(key)
        if not choices:return None,"Unassigned"
        roles={r for r,_,_ in choices}
        if len(roles)>1:
            return None,"Mixed assignments to review" if "review" in roles else "Mixed"
        if "review" in roles:return None,"Review"
        statuses={label for _,label,_ in choices}
        status=min(statuses) if len(statuses)==1 else "Mixed"
        return next(iter(roles)),status

    def functions_for(self,key):
        return {k for role,_,marker in self.assignments(key)
                for k in functions(role,marker) if k in FUNCTIONS}

    def row(self,parent,key,name):
        role,status=self.state(key)
        assigned=FUNCTIONS.get(role,"")
        offered=self.functions_for(key)
        if len(offered)>1 or (not role and status.startswith("Mixed")):
            assigned=", ".join(FUNCTIONS[r] for r in FUNCTIONS if r in offered)
        item=QTreeWidgetItem(parent,[name,(assigned+" "+status).strip()])
        item.setData(0,Qt.UserRole,key)
        item.setToolTip(0,name)
        item.setToolTip(1,item.text(1))
        self.tree_items[key]=item
        return item

    def rebuild(self):
        selected=self.keys()
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree_items={}
        doc=self.host.doc
        counts=Counter()
        self.resolve_rows()
        for key,p in self.prims.items():
            i,j=map(int,key.split(":"))
            mat=doc["materials"][p["material"]]
            mesh_name = doc["nodes"][i].get("name") or f"Mesh {i+1}"
            item = self.row(self.tree, key, mesh_name)
            item.setToolTip(0, f"{mesh_name}\nSurface {j+1}\nMaterial   {mat.get('name') or p['material']}")
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            counts.update(self.functions_for(key))
        for key in set(self.changes)|set(selected):
            root=key.rsplit(":",1)[0]
            if root in self.prims:
                self.expand(self.tree_items[root])
                self.tree_items[root].setExpanded(True)
        for key,item in self.tree_items.items():
            if key in selected:item.setSelected(True)
        self.tree.blockSignals(False)
        for i,k in enumerate(FUNCTIONS,1):
            self.functions.setItemText(i,f"{FUNCTIONS[k]}    {counts[k] or 'missing'}")
        stale=self.host.p["config"].get("lighting",{}).get("source",self.digest)!=self.digest
        uncertain=sum(any(r=="review" for r,_,_ in items) for items in self.options.values())
        notice = "Model changed. Reset old light edits before compiling." if stale else self.warning
        self.info.setText(notice or "")
        self.info.setVisible(bool(notice))
        self.browser.setText("Browse all surfaces" if not uncertain else f"Browse surfaces ({uncertain} to review)")
        self.browser.setToolTip(notice or f"All surfaces   {len(self.prims)}\nEdits   {len(self.changes)}\nTo review   {uncertain}")
        if stale or self.warning:
            self.browser.setChecked(True)
        self.refresh_quick()
        self.filter()

    def groups(self,key):
        if key not in self.islands:
            self.islands[key]=islands(triangles(self.host.doc,self.host.data,self.prims[key]))
        return self.islands[key]

    def expand(self,item):
        key=item.data(0,Qt.UserRole)
        if key in self.prims and not item.childCount():
            for n,ids in self.groups(key).items():
                child = self.row(item,f"{key}:{n}",f"Region {item.childCount()+1}")
                child.setToolTip(0, f"{item.toolTip(0)}\nIsland {n}\nVertices   {len(ids)}")
            if not self.tree.signalsBlocked():
                self.filter()

    def keys(self):
        return [i.data(0,Qt.UserRole) for i in self.tree.selectedItems() if not i.isHidden()]

    def filter(self,*_):
        if self.token is None:return
        role=self.functions.currentData()
        q=self.search.text().lower()
        blocked=self.tree.blockSignals(True)
        for root in self.prims:
            item=self.tree_items[root]
            mixed=bool(role and len({functions(r,m) for r,_,m in self.options.get(root,())})>1
                       and role in self.functions_for(root))
            if mixed:
                self.expand(item)
                item.setExpanded(True)
                item.setSelected(False)
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable if mixed else item.flags() | Qt.ItemIsSelectable)
        for k,it in reversed(list(self.tree_items.items())):
            name=it.toolTip(0)+" "+it.text(0)+" "+it.text(1)+(" "+it.parent().text(0) if it.parent() else "")
            match=q in name.lower() and (not role or role in self.functions_for(k))
            it.setHidden(not match and not any(not it.child(i).isHidden() for i in range(it.childCount())))
        self.tree.blockSignals(blocked)
        self.selection()

    def mapping_scope(self,*_):
        role=self.role.currentData()
        native=self.mask.currentText()=="Native switch"
        self.tint.setEnabled(not native)
        self.power.setEnabled(not native)
        self.load_png.setVisible(self.mask.currentText()=="Custom PNG")
        self.image.setVisible(not native and self.mask.currentIndex()!=0)
        if native:
            self.scope.setText("Game controls colour and brightness")
            self.scope.setToolTip("High and Medium use the game light state, tint and intensity. "
                                  "Requires a matching socket on this panel. Distant LOD shows the lens only.")
            return
        if role=="daytime":
            self.scope.setText("Static glow. Choose Native switch for DRL.")
            self.scope.setToolTip("Auto uses a daytime running light socket when available. "
                                  "Applying this mask creates a static emission override.")
            return
        binding=("No dedicated native joint." if role in ("fog","side") else
                 "Uses a unique matching joint where available.")
        self.scope.setText("Static glow")
        self.scope.setToolTip("Static emission at high and medium detail where supported. "+binding+
                              " Switching and road illumination require in-game checks.")

    def refresh_quick(self):
        from emitter_panel import choices, light_name
        labels = {}
        for root in self.prims:
            offered = self.functions_for(root)
            if not offered:
                continue
            sides = getattr(self,"side_hints",{}).get(root,())
            side = next(iter(sides)) if len(sides)==1 else ""
            kind = self.state(root)[0] or "mixed"
            if kind=="brake" and "rear" in offered:
                kind = "combined"
            labels[root] = light_name(kind, side)
        with QSignalBlocker(self.quick):
            self.quick.clear()
            self.quick.addItem("Select a light…",None)
            for root,label in choices(labels):
                item = self.tree_items[root]
                self.quick.addItem(label,root)
                self.quick.setItemData(self.quick.count()-1,item.toolTip(0)+"\n"+item.text(1),Qt.ToolTipRole)

    def select_quick(self,index):
        key = self.quick.itemData(index)
        if key in self.tree_items:
            if self.state(key)[1].startswith("Mixed"):
                # A mixed mesh is not a request to overwrite its neighbours.
                self.browser.setChecked(True)
                self.tree.clearSelection()
                self.search.clear()
                self.functions.setCurrentIndex(0)
                parent = self.tree_items[key]
                parent.setExpanded(True)
                self.tree.scrollToItem(parent)
                self.detail.setText("Choose one of the regions below.")
                return
            self.select_region(key)
        else:
            self.tree.clearSelection()

    def select_region(self,key,vertex=None,add=False):
        with QSignalBlocker(self.search), QSignalBlocker(self.functions):
            self.search.clear()
            self.functions.setCurrentIndex(0)
        self.selecting = True
        try:
            self.filter()
            item = self.tree_items[key]
            with QSignalBlocker(self.tree):
                if not add:
                    self.tree.clearSelection()
                if vertex is not None:
                    groups = self.groups(key)
                    if len(groups)>1:
                        region = next((n for n,ids in groups.items() if vertex in ids),None)
                        if region is not None:
                            self.expand(item)
                            item.setExpanded(True)
                            item = self.tree_items[f"{key}:{region}"]
                            item.parent().setSelected(False)
                else:
                    for n in range(item.childCount()):
                        item.child(n).setSelected(False)
                item.setSelected(not item.isSelected())
                self.tree.scrollToItem(item)
        finally:
            self.selecting = False
        self.selection()

    def selection(self):
        if self.selecting:
            return
        keys = self.keys()
        if keys and self.mode.currentIndex() and self.sender() is self.tree:
            self.mode.setCurrentIndex(0)
        self.selecting = True
        try:
            self.discard_draft()
            self.load_selection(keys)
        finally:
            self.selecting = False
        self.mapping_scope()
        self.before = self.draft_values()
        self.source_mask = self.mask.currentText(),self.png
        self.power.set_reset(self.strength.value())
        self.highlight()

    def load_selection(self,keys):
        root = ":".join(keys[0].split(":")[:2]) if len(keys)==1 else ""
        with QSignalBlocker(self.quick):
            self.quick.setCurrentIndex(max(0,self.quick.findData(root)))
        self.assignment.setVisible(bool(keys))
        self.quick.setToolTip(self.prompt)
        if len(keys)==1:
            k=keys[0]
            role,status=self.state(k)
            name = self.tree_items[k].toolTip(0)
            description = "Automatically detected" if status.startswith("Auto ") else status
            if "combined" in status:
                description = "Combined brake light and red indicator"
            elif status.endswith((" red"," amber")):
                description = status.rsplit(" ",1)[-1].capitalize()+" rear indicator"
            self.detail.setText(description)
            self.detail.setToolTip(f"{status}\n{name}")
            self.quick.setToolTip(self.detail.toolTip())
            if role in FUNCTIONS:self.role.setCurrentIndex(self.role.findData(role))
            e=self.changes.get(k,self.changes.get(":".join(k.split(":")[:2]),{}))
            mat=self.host.doc["materials"][self.prims[":".join(k.split(":")[:2])]["material"]]
            factor=mat.get("emissiveFactor",[])
            markers={m for _,_,m in self.assignments(k)}
            marker=next(iter(markers)) if len(markers)==1 else None
            if not e and isinstance(marker,RearSignal):
                e=marker.appearance()
            if not e and k in self.rear:
                e=self.rear[k][3]
            if not e and role in ("tail","brake") and not any(factor):
                e=dict(color=[1.,.004,.001],strength=8 if role=="brake" else 2)
            self.color=e.get("color",factor if any(factor) else [1.,1.,1.])
            strength=mat.get("extensions",{}).get("KHR_materials_emissive_strength",{}).get("emissiveStrength",1)
            authored = e.get("strength",strength if any(factor) else 10)
            with QSignalBlocker(self.strength):
                self.strength.setMaximum(max(100,authored))
            self.power.set_value(authored)
            self.png=e.get("png")
            root=":".join(k.split(":")[:2])
            mat=self.host.doc["materials"][self.prims[root]["material"]]
            default="Source emission" if "emissiveTexture" in mat else "Solid"
            self.mask.setCurrentText(e.get("mask",default))
            self.paint_button()
            self.show_mask()
        else:self.detail.setText(f"{len(keys)} surfaces selected" if keys else self.prompt)

    def paint_button(self):
        self.tint.display(self.color)

    def choose_color(self,color):
        self.color = color
        self.paint_button()
        self.property_changed()

    def draft_values(self):
        return (self.role.currentIndex(),self.color,self.strength.value(),self.mask.currentIndex(),self.png,self.pending)

    def restore_draft(self,state):
        role,self.color,intensity,mask,self.png,self.pending = state
        with QSignalBlocker(self.role),QSignalBlocker(self.mask):
            self.role.setCurrentIndex(role)
            self.mask.setCurrentIndex(mask)
        self.power.set_value(intensity)
        self.paint_button()
        self.mapping_scope()
        self.show_mask()
        self.before = state
        self.highlight()
        self.preview_values()

    def discard_draft(self):
        for stack in (self.undo,self.redo):
            stack[:] = [(k,state) for k,state in stack if k!="draft"]
        self.history_changed()
        self.pending = False
        self.drawing = None
        if self.simulator.draft_optics or self.simulator.draft_mask:
            self.simulator.draft_optics.clear()
            self.simulator.preview_mask(())
            if self.simulator.scene==(id(self.host.p),id(self.host.doc)):
                self.simulator.relight()

    def begin_strength(self):
        self.drawing = self.draft_values()

    def cancel_strength(self):
        if self.drawing:
            self.restore_draft(self.drawing)
            self.drawing = None

    def finish_strength(self):
        if self.drawing and self.before!=self.drawing:
            self.remember("draft",self.drawing)
        self.drawing = None

    def property_changed(self,*_):
        if self.selecting or not self.before or not self.keys():
            return
        if self.sender() is self.mask:
            self.show_mask()
        if self.sender() is self.mask or self.sender() is self.role:
            self.mapping_scope()
            self.highlight()
        self.pending = True
        if self.drawing is None and self.before!=self.draft_values():
            self.remember("draft",self.before)
        self.before = self.draft_values()
        self.preview_values()

    def preview_values(self):
        """Scalar drags update colours in place, retaining every index buffer."""
        sim = self.simulator
        sim.draft_optics.clear()
        source = self.mask.currentText()
        manual = self.pending and source!="Native switch"
        sim.preview_mask(self.selected,source if manual and (source,self.png)!=self.source_mask else "",self.png)
        if manual:
            for optic in self.selected:
                sim.draft_optics[optic.key] = dict(color=tuple(self.color),strength=self.strength.value(),manual=True)
        self.apply_button.setText("Apply edits" if self.pending else "Apply")
        if self.preview.isChecked():
            for part in self.overlay:
                if part.selected:
                    role = self.role.currentData()
                    current = dict(color=self.color,strength=self.strength.value(),mask=self.mask.currentText(),png=self.png)
                    key = "%s:%s"%self.host.view.part_keys[part.index]
                    part.color[:] = self.preview_surface(part.index,part.indices,key,role,current,True).color
        if sim.enabled:
            sim.relight()
        else:
            self.host.view.update()

    def selected_optics(self):
        if self.emitters.saved is not None:
            return [o for o in self.simulator.optics if o.anchor==self.host.view.selected]
        # A low/high source lens or a shared stop/tail surface represents
        # two states of one optic. Solo must honour the chosen function.
        key = self.simulator.group.currentData()
        chosen = {o.key.partition("/")[0] for o in self.selected if key in (o.kind,o.turn_side)}
        return tuple(o for o in self.selected if key in (o.kind,o.turn_side)
                     or o.key.partition("/")[0] not in chosen)

    def connect_selection(self):
        self.anchor = None
        self.selected = ()
        view, sim = self.host.view, self.simulator
        parts = [part for part in self.overlay if part.selected]
        sync = getattr(self.host,"reveal_lamps",None)
        if sync:
            sync(parts)
        self.attachment.hide()
        self.connection.hide()
        if not parts:
            self.attachment.setText("")
            return
        points = []
        matches = []
        for part in parts:
            mesh = view.parts[part.index]
            if len(mesh)>=5:
                points.append(mesh[2][part.indices])
            for o in sim.optics:
                draw = o.surface
                if draw and draw.index==part.index and np.isin(draw.indices,part.indices).any():
                    matches.append(o)
        self.selected = tuple(matches)
        if matches:
            optic = next((o for o in matches if o.kind==self.role.currentData()),matches[0])
            group = sim.group.findData(optic.kind)
            if group>=0:
                sim.group.setCurrentIndex(group)
            socket = optic.contact or optic.anchor
            name = sim.records[optic.anchor][0] if optic.anchor in sim.records else socket
            detail = "\n".join(dict.fromkeys(filter(None,(name, socket, optic.source))))
            from emitter_panel import light_name
            self.connection.setText("Connected to " + light_name(optic.kind, optic.side).lower()
                                    if name else optic.source)
            self.connection.setToolTip(detail)
            self.connection.show()
            self.quick.setToolTip(self.detail.toolTip()+"\n"+detail)
            label = lamp_label(optic.kind) + " (centre)" if optic.side == "center" else lamp_label(optic.kind,optic.side)
        else:
            self.attachment.setText("No light connection. Check before applying.")
            self.attachment.show()
            label = "Light surface"
        if points:
            vertices = np.concatenate(points)
            self.anchor = (label if len(parts)==1 else f"{len(parts)} surfaces",
                           (vertices.min(0)+vertices.max(0))*.5)

    def outline_projector(self):
        """Keep the original region visible when editing one projected beam."""
        if self.mode.currentIndex()!=2:
            return
        sim = self.simulator
        parts = [o.surface for o in sim.spotlight() if o.surface] if sim.enabled else []
        signature = tuple(id(part) for part in parts)
        if self._outlined==signature:
            return
        self._outlined = signature
        # The renderer treats selected parts as outlines. Simulation remains
        # the only owner of emission, even for a lens shared by both beams.
        self.overlay = [part._replace(selected=True) for part in parts]
        sync = getattr(self.host,"reveal_lamps",None)
        if sync:
            sync(self.overlay)
        self.host.view.update()

    def selection_anchor(self):
        if self.mode.currentIndex()==1:
            v = self.host.view
            if self.emitters.saved is not None and v.selected in v.targets:
                return self.emitters.records[v.selected][0], v.targets[v.selected]
            return None
        if self.mode.currentIndex()==2:
            sim = self.simulator
            lamps = sim.spotlight()
            if not lamps:
                return None
            from lamp_simulation import active_parameters
            point,_ = active_parameters(lamps[0],sim.records,self.host.p["config"])
            return lamp_label(sim.group.currentData(),lamps[0].side), np.asarray(sim.space.point(point))
        return self.anchor

    def choose_mask(self):
        path,_=QFileDialog.getOpenFileName(self,"Emission mask","","PNG (*.png)")
        if not path:return
        try:
            if Path(path).stat().st_size>9*1024*1024:raise ValueError("Mask exceeds 9 MiB")
            data=base64.b64encode(Path(path).read_bytes()).decode()
            custom_image(data)
            self.png=data
            self.mask.setCurrentText("Custom PNG")
            self.show_mask()
            self.property_changed()
            self.highlight()
        except (ValueError,OSError) as exc:self.image.setText(str(exc))

    def show_mask(self,*_):
        keys=self.keys()
        self.image.clear()
        self.image.setToolTip("")
        if not keys or self.mask.currentIndex()==0 or self.mask.currentText()=="Native switch":return
        try:
            if self.mask.currentIndex()==3:
                data=custom_image(self.png)
            else:
                h=self.host
                prim=self.prims[":".join(keys[0].split(":")[:2])]
                mat=h.doc["materials"][prim["material"]]
                ref=mat.get("emissiveTexture") if self.mask.currentIndex()==1 else mat.get("pbrMetallicRoughness",{}).get("baseColorTexture")
                if not ref:raise ValueError("No compatible texture")
                data=mapped_texture(Path(h.p["source"]),h.doc,h.data,ref)
                if self.mask.currentIndex()==2:
                    from native_materials import led_mask
                    data=led_mask(data)
            pic=QPixmap()
            if not pic.loadFromData(data):raise ValueError("Cannot preview this texture")
            self.image.setPixmap(pic.scaled(48,26,Qt.KeepAspectRatio,Qt.SmoothTransformation))
            from PySide6.QtCore import QByteArray, QBuffer, QIODevice
            data = QByteArray()
            stream = QBuffer(data)
            stream.open(QIODevice.WriteOnly)
            pic.scaled(240,128,Qt.KeepAspectRatio,Qt.SmoothTransformation).save(stream,"PNG")
            self.image.setToolTip('<img src="data:image/png;base64,'+bytes(data.toBase64()).decode()+'">')
        except (OSError,ValueError,KeyError) as exc:
            self.image.setText("Check")
            self.image.setToolTip(str(exc))

    def warning_text(self,text):
        self.info.setText(text)
        self.info.show()
        self.browser.setChecked(True)
        self.scope.setText(text)

    def apply(self):
        edit=dict(role=self.role.currentData(),color=self.color,strength=self.strength.value(),mask=self.mask.currentText())
        if edit["mask"]=="Native switch" and edit["role"]=="fog":
            self.warning_text("No verified fog socket. Use a surface mask or temporary fog simulation.")
            return
        if edit["mask"]=="Custom PNG":
            if not self.png:
                self.warning_text("Load a PNG first.")
                return
            edit["png"]=self.png
        self.change(edit)

    def change(self,edit):
        if not self.keys():return
        cfg=self.host.p["config"]
        if cfg.get("lighting",{}).get("source",self.digest)!=self.digest:
            self.warning_text("Reset stale lighting before editing.")
            return
        changes=dict(self.changes)
        for k in self.keys():
            if k in self.prims:
                changes={n:v for n,v in changes.items() if not n.startswith(k+":")}
            if edit:changes[k]=edit
            else:changes.pop(k,None)
        state=dict(version=1,source=self.digest,changes=changes)
        try:
            resolve(self.host.doc,self.host.data,dict(cfg,lighting=state),
                    source_doc=getattr(getattr(self.host,"material_editor",None),"original",None))
        except (ValueError,KeyError,IndexError) as exc:
            self.warning_text(str(exc))
            return
        self.set_state(state if changes else None)

    def set_state(self,state,record=True):
        cfg=self.host.p["config"]
        if record:
            self.remember("surface",cfg.get("lighting"))
        if state:cfg["lighting"]=state
        else:cfg.pop("lighting",None)
        from lamp_preview import source_key
        if self.token!=source_key(self.host):
            self.refresh()
            return
        self.rebuild()
        self.simulator.refresh(prepare=hasattr(self.host.view,"source_bounds"))
        self.connect_selection()

    def reset(self):
        if self.token and QMessageBox.question(self,"Reset lighting","Remove all manual lighting assignments and exclusions?")==QMessageBox.Yes:
            self.set_state(None)

    def preview_surface(self,index,indices,key,role,item,selected):
        from lamp_simulation import GROUPS, surface_mask
        if not self.preview.isChecked():
            return Surface(index,indices,[.02,.85,.7],selected)
        mask=False
        if item.get("mask")=="Native switch":
            # The game's circuit supplies the light. Disabled controls retain
            # the last manual colour and strength for a return to static mode.
            preset=GROUPS["left" if role in ("front","rear","side") else role]
            color,gain=preset.color,preset.strength
        else:
            color=item.get("color",[1.,.004,.001] if role in ("tail","brake") else [1.,1.,1.])
            gain=item.get("strength",8 if role=="brake" else 2 if role=="tail" else 1)
            if item.get("mask"):
                mat=self.host.doc["materials"][self.prims[key]["material"]]
                mask=surface_mask(item,mat)
        if role=="brake" and not self.braking.isChecked():
            gain=0.
        return Surface(index,indices,[c*gain for c in color],selected,mask)

    def highlight(self,*_):
        self.overlay=[]
        if not self.token or self.mode.currentIndex():return
        v=self.host.view
        selected=set(self.keys())
        role=self.functions.currentData()
        for index,(pair,part) in enumerate(zip(getattr(v,"part_keys",[]),v.parts)):
            if not pair:continue
            key="%s:%s"%pair
            ix=part[-1]
            requested=[k for k in selected if k==key or k.startswith(key+":")]
            visible=self.preview.isChecked()
            if not requested and not (visible and key in self.resolved):
                continue
            faces=ix.reshape(-1,3)
            chosen=set()
            for k in requested:
                if k==key:break
                chosen.update(self.groups(key).get(int(k.rsplit(":",1)[1]),()))
            if key in requested:
                chosen_indices=ix
            elif chosen:
                chosen_indices=faces[np.isin(faces[:,0],list(chosen))].ravel()
            else:
                chosen_indices=None
            if chosen_indices is not None and chosen_indices.size:
                current=dict(color=self.color,strength=self.strength.value(),
                             mask=self.mask.currentText(),png=self.png)
                assigned=self.role.currentData()
                if assigned=="brake" and role=="rear" and all("rear" in self.functions_for(k) for k in requested):
                    assigned="rear"
                self.overlay.append(self.preview_surface(index,chosen_indices,key,assigned,current,True))
            if not visible or key in requested:continue
            groups={}
            for vertex,(r,_,edit) in self.resolved.get(key,{}).items():
                if r in FUNCTIONS and (not role or role in functions(r,edit)) and vertex not in chosen:
                    groups.setdefault((role or r,edit),[]).append(vertex)
            for (r,edit),ids in groups.items():
                indices=faces[np.isin(faces[:,0],ids)].ravel()
                if not indices.size:continue
                item=edit.appearance() if isinstance(edit,RearSignal) else self.changes.get(edit,{})
                self.overlay.append(self.preview_surface(index,indices,key,r,item,False))
        self.connect_selection()
        if not self.selecting:
            self.apply_button.setText("Apply edits" if self.pending else "Apply")
        v.update()

    def hit_light(self,point):
        """A transparent cover must not intercept its visible emitter.

        Retain the original hit if the next opaque part is not an actual
        lamp. This also keeps uncovered glass selectable for assignments.
        """
        view = self.host.view
        first = hit = view.hit_surface(point)
        if not first or not self.simulator.optics:
            return first
        skip = set()
        while hit and hit[0] not in skip:
            index,vertex = hit
            if any(part.index==index and vertex in part.indices for part in self.simulator.surfaces):
                return hit
            material = view.parts[index][1]
            if not (0<=material<len(view.rows) and view.rows[material].get("role")=="glass"):
                break
            skip.add(index)
            hit = view.hit_surface(point,skip=frozenset(skip))
        return first

    def pick(self,point,add):
        view = self.host.view
        hit = self.hit_light(point)
        if not hit or not view.part_keys[hit[0]]:
            if not add:
                self.tree.clearSelection()
            return
        key = "%s:%s"%view.part_keys[hit[0]]
        if key in self.tree_items:
            self.mode.setCurrentIndex(0)
            self.properties.setChecked(True)
            self.select_region(key,hit[1],add)
