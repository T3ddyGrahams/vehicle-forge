"""Studio's local donor comparison. Selection becomes an edit only on Apply."""
from concurrent.futures import CancelledError
from copy import deepcopy
from functools import partial
from pathlib import Path
import numpy as np
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QButtonGroup, QMenu, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QToolButton, QVBoxLayout, QWidget)

from activity import Activity, read_task
from design import COLORS, XS, S, M, L, disclosure, icon
from editor_widgets import Caption, IconChoice, tool
from property_controls import NumericField
import donor_display as show
import donor_inventory
import donor_matching as matching
import donor_overlays as overlays
from viewport import View


def label(text="",style="muted"):
    value=QLabel()
    value.setTextFormat(Qt.PlainText)
    value.setText(text)
    value.setObjectName(style)
    value.setWordWrap(True)
    value.setMinimumWidth(0)
    value.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
    return value


def button(title,tip,handler):
    value=QPushButton(title)
    value.setToolTip(tip)
    value.setAutoDefault(False)
    value.clicked.connect(lambda:handler())
    return value


def line(*items):
    box=QHBoxLayout()
    box.setSpacing(S)
    for it in items:
        if it is None:
            box.addStretch()
        else:
            box.addWidget(it)
    return box


def combo(name,items=()):
    field=QComboBox()
    field.setAccessibleName(name)
    field.setToolTip(name)
    field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    field.setMinimumContentsLength(8)
    field.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    for value,caption in items:
        field.addItem(caption,value)
    return field


def scroller(layout):
    widget=QWidget()
    widget.setLayout(layout)
    scroll=QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    return scroll


class Filters(QWidget):
    def __init__(self,records,refresh,*,all_rows=False,imperial=False):
        super().__init__()
        self.refresh=refresh
        self.unit=.3048 if imperial else 1.
        root=QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(S)
        self.search=QLineEdit()
        self.search.setPlaceholderText("Search by name or class")
        self.search.addAction(icon("search",COLORS["muted"]),QLineEdit.LeadingPosition)
        self.search.setToolTip("Search by make, model, year, class or ID (Ctrl+F)")
        self.search.setAccessibleName("Search donors")
        self.search.setClearButtonEnabled(True)
        self.fit=QCheckBox("Hide unavailable")
        self.fit.setToolTip("Hide donors that cannot be used with this vehicle.")
        self.fit.setChecked(not all_rows)
        root.addWidget(self.search)
        root.addLayout(line(self.fit,None,button("Reset","Show all donors",self.reset)))
        self.options={}
        self.caps={}
        self.ranges={}
        fold=disclosure(root,"More filters")
        inside=QVBoxLayout()
        inside.setSpacing(S)
        scroll=scroller(inside)
        scroll.setMaximumHeight(205)
        scroll.setMinimumHeight(70)
        fold.addWidget(scroll)
        form=QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        inside.addLayout(form)

        def option(key,title,items):
            field=self.options[key]=combo(title,[(None,"All"),*items])
            form.addRow(title,field)
        categories={v["category"]:show.category(v) for v in records}
        option("vehicle","Class",sorted(categories.items(),key=lambda i:i[1]))
        for key in ("doors","seats"):
            counts=sorted({len(row[key]) for row in records if key in row})
            option(key,key.title(),[(n,str(n)) for n in counts])
        option("status","Validation",[(stage,stage) for stage in sorted({v["status"] for v in records})])
        for key in ("wheelbase","length","width","height"):
            title=show.FIELDS[key]
            lo,hi=self.ranges[key]=QDoubleSpinBox(),QDoubleSpinBox()
            for field,role in ((lo,"Min"),(hi,"Max")):
                field.setRange(0,50/self.unit)
                field.setDecimals(2)
                field.setSingleStep(.1)
                field.setSpecialValueText(role)
                field.setKeyboardTracking(False)
                field.setSuffix(" ft" if imperial else " m")
                field.setAccessibleName(title+" "+role)
                form.addRow(title+" "+role.lower(),NumericField(field,title+" "+role,reset=0))
        inside.addWidget(label("Require all selected capabilities"))
        capabilities=QGridLayout()
        inside.addLayout(capabilities)
        for i,(key,title) in enumerate(show.CAPABILITIES.items()):
            flag=self.caps[key]=QCheckBox(title)
            capabilities.addWidget(flag,i//2,i%2)
        self.delay=QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(110)
        self.delay.timeout.connect(refresh)
        for widget in self.findChildren(QComboBox):
            widget.currentIndexChanged.connect(lambda *_:self.delay.start())
        for widget in self.findChildren(QDoubleSpinBox):
            widget.valueChanged.connect(lambda *_:self.delay.start())
        for widget in self.findChildren(QCheckBox):
            widget.toggled.connect(lambda *_:self.delay.start())
        self.search.textChanged.connect(lambda *_:self.delay.start())

    def reset(self):
        for f in self.findChildren(QComboBox):
            f.setCurrentIndex(0)
        for f in self.findChildren(QDoubleSpinBox):
            f.setValue(0)
        for f in self.findChildren(QCheckBox):
            f.setChecked(False)
        self.search.clear()
        self.delay.stop()
        self.refresh()

    def arguments(self):
        return dict(query=self.search.text().strip(),fit=self.fit.isChecked(),
                    required={k for k,w in self.caps.items() if w.isChecked()},
                    ranges={k:(lo.value()*self.unit,hi.value()*self.unit) for k,(lo,hi) in self.ranges.items() if lo.value() or hi.value()},
                    **{k:w.currentData() for k,w in self.options.items()})


GUIDE_ICONS={
    "clean":"eye-off", "donor":"donor", "shell":"cube", "collision":"collision",
    "outside":"warning", "damage":"damage", "wheels":"wheels", "steer":"steering",
    "suspension":"suspension", "seats":"seat", "doors":"doors", "lids":"hood",
    "glass":"glass", "lights":"lighting", "trim":"mirror",
}
PRESETS={
    "fit":("Wheel fit",("wheels","shell")),
    "entry":("Getting in",("doors","seats")),
    "opening":("Door glass",("glass","doors")),
    "contact":("Body contact",("collision","outside")),
}
LEGEND={
    overlays.SUBJECT:"Imported",overlays.NATIVE:"Fitted",overlays.GRID:"Guides",
    overlays.WARNING:"Check",overlays.HALF:"Offset",
}


class FitView(QWidget):
    """Reuse the editor's fitted scene and camera. Switch evidence without changing the project."""
    def __init__(self,dialog):
        super().__init__()
        self.dialog=dialog
        self.scene=self.raw=self.key=self.owner=None
        self.model="fitted"
        self.layers=["wheels"]
        self.cache={}
        panel=QVBoxLayout(self)
        panel.setContentsMargins(S,S,S,S)
        panel.setSpacing(XS)
        top=QHBoxLayout()
        top.setSpacing(XS)
        self.models={}
        self.group=QButtonGroup(self)
        for key,title,symbol,tip in (
                ("imported","Imported","import","Show the original vehicle, including source wheels."),
                ("fitted","Fitted","fit","Show the source aligned to this donor."),
                ("donor","Donor","donor","Show the donor body as a set of points.")):
            item=QToolButton()
            item.setCheckable(True)
            item.setFocusPolicy(Qt.StrongFocus)
            item.setObjectName("sectionTab")
            item.setText(title)
            item.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            item.setIcon(icon(symbol))
            item.setToolTip(tip)
            item.setAccessibleName(title+" vehicle")
            item.clicked.connect(lambda checked=False,k=key:self.show_model(k))
            self.group.addButton(item)
            self.models[key]=item
            top.addWidget(item)
        self.models["fitted"].setChecked(True)
        self.load=button("Load 3D","Fit without changing the open vehicle",dialog.preview)
        top.addStretch()
        top.addWidget(self.load)
        self.mode=IconChoice("wireframe","Selection style")
        for key,title in (("wireframe","Wireframe overlay"),("outline","Outline only"),("solid","Solid highlight")):
            self.mode.addItem(title,key)
        self.mode.setCurrentIndex(max(0,self.mode.findData(dialog.parent().view.selection_style)))
        self.mode.currentIndexChanged.connect(self.display_style)
        self.reset=tool("Reset camera","reset",self.recenter)
        top.addWidget(self.mode)
        top.addWidget(self.reset)
        self.expand=tool("Expand comparison","maximize",dialog.focus_preview,checked=False)
        top.addWidget(self.expand)
        panel.addLayout(top)
        self.view=View()
        self.view.pan=np.zeros(2)
        self.view.setMinimumSize(170,74)
        self.view.setAccessibleName("Vehicle comparison")
        self.view.setToolTip("Left drag or arrows rotate. Right drag pans. Scroll to zoom. Double-click to reset.")
        self.view.setFocusPolicy(Qt.StrongFocus)
        self.view.select_mesh=self.pick
        panel.addWidget(self.view,1)
        self.legend=QLabel()
        self.legend.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        panel.addWidget(self.legend)
        controls=QHBoxLayout()
        self.layer=combo("Comparison preset or individual guide")
        self.layer.addItem(icon("eye-off"),"No guides","clean")
        for key,(title,layers) in PRESETS.items():
            self.layer.addItem(icon(GUIDE_ICONS[layers[0]]),title,key)
            self.layer.setItemData(self.layer.count()-1," + ".join(overlays.GROUPS[k] for k in layers),Qt.ToolTipRole)
        self.layer.insertSeparator(self.layer.count())
        self.toggle=QToolButton()
        self.toggle.setAccessibleName("Choose individual guides")
        self.toggle.setText("Guides")
        self.toggle.setStyleSheet("QToolButton {padding: 3px 17px 3px 7px}")
        self.toggle.setToolTip("Combine guides. The last one added controls the editor and travel slider.")
        self.toggle.setPopupMode(QToolButton.InstantPopup)
        self.toggle.setFocusPolicy(Qt.StrongFocus)
        self.toggle.setMenu(QMenu(self.toggle))
        self.choices={}
        for key,title in overlays.GROUPS.items():
            if key=="clean":
                continue
            symbol=icon(GUIDE_ICONS[key])
            self.layer.addItem(symbol,title,key)
            self.layer.setItemData(self.layer.count()-1,overlays.EXPLANATIONS[key],Qt.ToolTipRole)
            item=self.toggle.menu().addAction(symbol,title)
            item.setCheckable(True)
            item.setToolTip(overlays.EXPLANATIONS[key])
            item.toggled.connect(partial(self.add_guide,key))
            self.choices[key]=item
        self.toggle.menu().setToolTipsVisible(True)
        self.layer.addItem("Custom guides","custom")
        self.layer.model().item(self.layer.count()-1).setEnabled(False)
        self.layer.currentIndexChanged.connect(self.layer_changed)
        controls.addWidget(self.layer,1)
        controls.addWidget(self.toggle)
        self.edit=button("Edit in Studio","Return to the matching editor without applying a donor",dialog.jump)
        controls.addWidget(self.edit)
        panel.addLayout(controls)
        self.parts=combo("Collision group")
        self.parts.currentIndexChanged.connect(self.refresh)
        self.parts.hide()
        panel.addWidget(self.parts)
        self.travel=QSpinBox()
        self.travel.setKeyboardTracking(False)
        self.default=0
        self.adjust=NumericField(self.travel,"Test travel",reset=lambda:self.default)
        self.slider=self.adjust.slider
        self.travel.valueChanged.connect(self.refresh)
        self.adjust.hide()
        panel.addWidget(self.adjust)
        self.note=Caption("","muted")
        panel.addWidget(self.note)
        for sequence,dy,dp in (("Left",-10,0),("Right",10,0),("Up",0,-10),("Down",0,10)):
            shortcut=QShortcut(QKeySequence(sequence),self.view)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(partial(self.orbit,dy,dp))
        self.clear()

    def display_style(self):
        # Changing the display of a manual pick must not reselect the guide.
        self.view.selection_style=self.mode.currentData()
        self.view.update()

    def pick(self,index,add):
        key=("mesh",index)
        picks=set(self.view.selection) if add else set()
        if index is not None:
            picks.symmetric_difference_update({key})
        self.view.selection=frozenset(picks)
        self.view.update()

    def orbit(self,dy,dp):
        self.view.pitch=max(-89,min(89,self.view.pitch+dp))
        self.view.yaw+=dy
        self.view.update()

    def recenter(self):
        self.view.pan=np.zeros(2)
        self.view.reset()

    def clear(self):
        self.key=self.scene=self.owner=None
        self.cache.clear()
        self.view.focus=None
        self.view.parts=[]
        self.view.lines=[]
        self.view.update()
        for widget in (*self.models.values(),self.reset,self.mode,self.layer,self.toggle,self.edit):
            widget.setEnabled(False)
        self.parts.hide()
        self.adjust.hide()
        self.legend.hide()
        self.expand.setChecked(False)
        self.expand.setEnabled(False)
        self.load.show()
        self.note.setText("Choose Load 3D to measure and display this fit.")

    def display(self,key,built,*,original=True):
        self.scene=built
        self.key=key
        self.cache.clear()
        s=self.dialog.cmp.source
        self.view.set_source(s.project["source"],s.doc,s.data,self.dialog.say)
        self.view.rows=s.materials
        self.view.world=deepcopy(self.dialog.parent().view.world)
        with QSignalBlocker(self.parts):
            self.parts.clear()
            self.parts.addItem("All contact shapes",None)
            for name in sorted({v["joint"] for v in self.dialog.cmp.get(key).details["shapes"]}):
                self.parts.addItem(show.label_for(name),name)
        available=bool(built.donor)
        self.models["imported"].setEnabled(True)
        self.models["fitted"].setEnabled(True)
        self.models["donor"].setEnabled(available)
        self.models["donor"].setToolTip(overlays.EXPLANATIONS["donor"] if available else
            "No supported donor point data. Use the body bounds for this fit.")
        self.choices["donor"].setEnabled(available)
        self.layer.model().item(self.layer.findData("donor")).setEnabled(available)
        if not available and "donor" in self.layers:
            self.set_guides([k for k in self.layers if k!="donor"])
        self.reset.setEnabled(True)
        self.load.hide()
        self.expand.setEnabled(True)
        self.set_guides(self.layers)
        if not original or not self.show_model("imported"):
            self.show_model("fitted")

    def show_model(self,key):
        if self.scene is None:
            return
        if key=="imported" and self.raw is None:
            self.raw=self.dialog.task("Loading the imported vehicle",
                                       lambda **kw:overlays.imported(self.dialog.cmp.source))
            if self.raw is None:
                self.models[self.model].setChecked(True)
                return
        if (key=="imported")!=(self.model=="imported"):
            from viewport import matching_orbit
            self.view.yaw,self.view.pitch=matching_orbit(
                self.view.yaw,self.view.pitch,self.scene.cfg["orientation"],fitted=key!="imported")
        self.model=key
        self.models[key].setChecked(True)
        built=self.raw if key=="imported" else self.scene
        self.view.edit_config=built.cfg
        self.view.parts=[] if key=="donor" else built.parts
        self.view.part_keys=[] if key=="donor" else built.keys
        self.view.source_bounds=built.frame
        self.mode.setEnabled(key!="donor")
        self.layer.setVisible(key=="fitted")
        self.toggle.setVisible(key=="fitted")
        self.edit.setVisible(key=="fitted")
        self.layer.setEnabled(key=="fitted")
        self.toggle.setEnabled(key=="fitted")
        self.owner=None
        self.configure()
        return True

    def layer_changed(self,*args):
        layer=self.layer.currentData()
        if layer=="custom":
            return
        self.layers=list(PRESETS[layer][1]) if layer in PRESETS else [] if layer=="clean" else [layer]
        self.configure()

    def add_guide(self,key,showing):
        keys=[item for item in self.layers if item!=key]
        if showing:
            # Put the last requested part in control of the travel slider.
            keys.insert(0,key)
        self.set_guides(keys)

    def set_guides(self,keys):
        self.layers=list(keys)
        with QSignalBlocker(self.layer):
            key=("clean" if not keys else keys[0] if len(keys)==1 else "custom")
            self.layer.setCurrentIndex(self.layer.findData(key))
        self.configure()

    @property
    def primary(self):
        return self.layers[0] if self.layers else "clean"

    def configure(self):
        self.owner=None
        for key,item in self.choices.items():
            with QSignalBlocker(item):
                item.setChecked(key in self.layers)
        self.toggle.setText(f"Guides ({len(self.layers)})" if self.layers else "Guides")
        fitted=bool(self.scene) and self.model=="fitted"
        adjustment=overlays.ADJUST.get(self.primary) if fitted else None
        self.adjust.setVisible(bool(adjustment))
        self.parts.setVisible(fitted and "collision" in self.layers)
        if adjustment:
            lo,hi,self.default,unit=adjustment
            with QSignalBlocker(self.travel):
                self.travel.setRange(lo,hi)
                self.travel.setSuffix("°" if unit=="degrees" else " "+unit)
                self.travel.setValue(self.default)
            self.adjust.sync()
            self.adjust.setToolTip(overlays.EXPLANATIONS[self.primary])
        self.refresh()

    def refresh(self,*args):
        self.view.selection_style=self.mode.currentData()
        self.edit.setEnabled(self.model=="fitted" and self.primary in show.PAGES
                             and self.dialog.cmp.source is not None)
        if self.scene is None:
            return
        src=self.dialog.cmp.source
        row=self.dialog.cmp.rows[self.key]
        match=self.dialog.cmp.get(self.key)
        layers=self.layers if self.model=="fitted" else ["donor"] if self.model=="donor" else []
        lines=[]
        picks=set()
        hints=[]
        for layer in layers:
            picks.update(show.selection(src,layer,self.owner if layer==self.primary else None))
            sample=overlays.ADJUST.get(layer)
            travel=self.travel.value() if layer==self.primary and sample else sample[2] if sample else 0
            only=self.parts.currentData() if layer=="collision" else None
            previous=self.cache.get(layer)
            if previous is None or previous[:2]!=(travel,only):
                strokes=overlays.lines(src,row,match,self.scene,layer,travel,only=only)
                self.cache[layer]=travel,only,strokes
            else:
                strokes=previous[2]
            lines.extend(strokes)
            if layer==self.primary and sample:
                self.adjust.setVisible(bool(strokes))
            hints.append(overlays.EXPLANATIONS[layer] if strokes else
                         "No measurements for "+overlays.GROUPS[layer].lower()+".")
        if self.model=="imported":
            hints=["Choose Fitted to compare positions."]
        elif not layers:
            hints=[overlays.EXPLANATIONS["clean"]]
            if src.facts["wheelMode"]!="imported":
                hints.insert(0,"Use Wheel fit to see donor wheel positions.")
        if "wheels" in layers and src.facts["wheelMode"]!="imported":
            hints.insert(0,"Donor wheels shown as guides.")
        self.view.selection=frozenset(picks)
        self.view.lines=lines
        colours={item[0] for item in lines}
        legend=[]
        for colour,text in LEGEND.items():
            if colour in colours:
                if colour==overlays.GRID and "donor" in layers:
                    text="Donor points" if len(layers)==1 else "Donor and guides"
                tint=QColor.fromRgbF(*colour).name()
                legend.append(f'<span style="color:{tint}">●</span> {text}')
        self.legend.setText(" &nbsp; ".join(legend))
        self.legend.setVisible(bool(legend))
        self.legend.setToolTip("\n".join(hints))
        # Show a single short caption. Keep the complete legend available on hover.
        missing=[key for key in layers if not self.cache[key][2]]
        caption=("Missing measurements for "+", ".join(overlays.GROUPS[key] for key in missing)
                 if missing else hints[0])
        self.note.setText(caption)
        self.note.setToolTip("\n".join(hints))
        self.view.update()


class ComparisonDialog(QDialog):
    def __init__(self,parent,comparison,focus=None):
        super().__init__(parent)
        self.setWindowTitle("Compare donor vehicles")
        self.setWindowIcon(icon("donor"))
        self.imperial=hasattr(parent,"prefs") and parent.prefs.value("displayUnits","metric")=="imperial"
        self.proc=None
        self.reading=False
        self.selection=self.route=None
        self.cmp=comparison
        self.messages=[]
        self.key=None
        self.sourceProject=deepcopy(parent.p)
        self.activity=Activity(self)
        self.panes=QSplitter(Qt.Horizontal)
        self.panes.setChildrenCollapsible(False)
        content=QVBoxLayout(self)
        content.setSpacing(S)
        content.setContentsMargins(M,M,M,M)
        self.header=QWidget()
        header=QHBoxLayout(self.header)
        header.setContentsMargins(0,0,0,0)
        symbol=QLabel()
        symbol.setPixmap(icon("donor").pixmap(22,22))
        header.addWidget(symbol)
        header.addWidget(QLabel("Compare donors",objectName="head"))
        active=comparison.rows.get(parent.p["template"])
        current=matching.description(active) if active else parent.p["template"].replace("_"," ").title()
        self.current=Caption("Using "+current,"muted")
        header.addSpacing(S)
        header.addWidget(self.current,1)
        self.reset=button("Show recommendation","Show the best measured fit without applying it",self.go_best)
        header.addWidget(self.reset)
        content.addWidget(self.header)
        self.search_jump=QShortcut(QKeySequence.Find,self)
        content.addWidget(self.panes,1)
        left=self.sidebar=QWidget()
        self.panes.addWidget(left)
        sidebar=QVBoxLayout(left)
        sidebar.setContentsMargins(0,0,S,0)
        self.filters=Filters(list(comparison.rows.values()),self.fill,imperial=self.imperial,
                             all_rows=not any(not r.blocked for r in comparison.matches))
        self.search_jump.activated.connect(self.find_donor)
        sidebar.addWidget(self.filters)
        self.table=QTreeWidget()
        self.table.setAccessibleName("Donors ranked by fit")
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QTreeWidget.SingleSelection)
        self.table.setHeaderLabels(["Donor","Fit","Class"])
        self.table.headerItem().setToolTip(1,"~ marks an estimate. Measure the fit before choosing.")
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setMinimumHeight(62)
        head=self.table.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0,QHeaderView.Stretch)
        head.setSectionResizeMode(1,QHeaderView.Fixed)
        head.setSectionResizeMode(2,QHeaderView.Fixed)
        self.table.setColumnWidth(1,85)
        self.table.setColumnWidth(2,106)
        self.table.setMinimumWidth(237)
        self.panes.splitterMoved.connect(self.adjust_list)
        self.table.currentItemChanged.connect(self.change)
        self.table.itemActivated.connect(lambda *_:self.preview())
        sidebar.addWidget(self.table,1)
        self.count=Caption("","muted")
        sidebar.addWidget(self.count)

        right=QWidget()
        self.panes.addWidget(right)
        body=QVBoxLayout(right)
        body.setContentsMargins(S,0,0,0)
        body.setSpacing(XS)
        self.title=Caption("","head")
        self.status=QLabel()
        self.status.setTextFormat(Qt.PlainText)
        title=QHBoxLayout()
        title.addWidget(self.title,1)
        title.addWidget(self.status)
        body.addLayout(title)
        self.subtitle=Caption("","muted")
        body.addWidget(self.subtitle)
        self.tabs=QTabWidget()
        body.addWidget(self.tabs,1)
        about=QVBoxLayout()
        about.setSpacing(S)
        about.setContentsMargins(XS,M,S,S)
        self.dimensions=QGridLayout()
        self.dimensions.setVerticalSpacing(XS)
        self.dimensions.setHorizontalSpacing(M)
        for column in (1,3,5):
            self.dimensions.setColumnStretch(column,1)
        about.addLayout(self.dimensions)
        self.why=QLabel("Why it fits",objectName="panelTitle")
        about.addWidget(self.why)
        self.summary=label("","")
        about.addWidget(self.summary)
        self.inspect=button("Measure fit","Check the fit without changing your project.",self.measure)
        self.inspect.setIcon(icon("fit"))
        self.openView=button("Inspect in 3D","Compare the imported and fitted models",self.preview)
        self.openView.setIcon(icon("cube"))
        about.addLayout(line(self.inspect,self.openView))
        self.note=label()
        about.addWidget(self.note)
        self.actions=QVBoxLayout()
        about.addLayout(self.actions)
        self.evidence=QLabel("Component fit",objectName="panelTitle")
        about.addWidget(self.evidence)
        self.facts=QGridLayout()
        self.facts.setColumnStretch(1,1)
        self.facts.setVerticalSpacing(XS)
        about.addLayout(self.facts)
        self.caveat=label("Check movement, damage and appearance in game.")
        about.addWidget(self.caveat)
        about.addStretch()
        self.overview=scroller(about)
        self.tabs.addTab(self.overview,icon("overview"),"Overview")
        self.geometry=FitView(self)
        self.tabs.addTab(self.geometry,icon("compare"),"3D comparison")
        self.details=QPlainTextEdit()
        self.details.setAccessibleName("Measured differences and reasons")
        self.details.setReadOnly(True)
        self.tabs.addTab(self.details,icon("diagnostics"),"Measurements")
        self.tabs.currentChanged.connect(self.show_page)
        self.footer=QWidget()
        buttons=QHBoxLayout(self.footer)
        buttons.setContentsMargins(0,0,0,0)
        self.auto=button("Use recommended","Choose the best measured fit automatically.",
                         lambda:self.choose(True))
        self.manual=button("Use selected","Keep the highlighted donor in manual mode.",
                           lambda:self.choose(False))
        self.cancel=button("Cancel","Keep the current project unchanged",self.reject)
        buttons.addStretch()
        for w in (self.auto,self.cancel,self.manual):
            buttons.addWidget(w)
        content.addWidget(self.activity)
        content.addWidget(self.footer)
        self.job_controls=(self.panes,self.footer,self.reset)
        self.fill(focus)
        area=self.screen().availableGeometry()
        width,height=min(1290,area.width()-48),min(809,area.height()-74)
        self.resize(max(480,width),max(350,height))
        self.panes.setSizes([int(width*.37),int(width*.63)])
        self.adjust_list()

    def showEvent(self,event):
        super().showEvent(event)
        self.adjust_list()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.adjust_list()

    def adjust_list(self):
        if not isinstance(self.geometry,FitView):
            return
        large=self.geometry.expand.isChecked()
        short=self.height()<=505
        small=short and self.tabs.currentIndex()==1
        self.table.setColumnHidden(2,self.sidebar.width()<390)
        self.header.setVisible(not (small or large))
        self.subtitle.setVisible(not (small or large))
        inset=XS if short or large else M
        self.layout().setContentsMargins(inset,inset,inset,inset)

    def focus_preview(self,large):
        self.sidebar.setVisible(not large)
        self.footer.setVisible(not large)
        self.tabs.tabBar().setVisible(not large)
        control=self.geometry.expand
        control.setIcon(icon("collapse" if large else "maximize"))
        control.setAccessibleName("Return to donor list" if large else "Expand comparison")
        control.setToolTip(control.accessibleName()+("  (Esc)" if large else ""))
        self.adjust_list()

    def find_donor(self):
        self.geometry.expand.setChecked(False)
        self.filters.search.setFocus()

    def reject(self):
        if self.reading:
            if callable(self.activity.on_cancel) and self.activity.cancel.isEnabled():
                self.activity.stop()
            return
        if self.geometry.expand.isChecked() and not self.route:
            self.geometry.expand.setChecked(False)
            return
        super().reject()

    def say(self,text,level=None):
        self.messages.append(text)

    def task(self,title,job):
        try:
            self.filters.delay.stop()
            return read_task(self,title,job,progressive=True)
        except (CancelledError,donor_inventory.Cancelled):
            self.activity.report("Cancelled. The current vehicle is unchanged.")
        except (ValueError,OSError,KeyError,IndexError,TypeError) as exc:
            self.activity.failed(title,exc)
        return None

    def go_best(self):
        self.filters.reset()
        self.filters.fit.setChecked(self.cmp.best is not None)
        self.filters.delay.stop()
        self.fill(self.cmp.best.key if self.cmp.best else None)

    def fill(self,focus=None):
        settings=self.filters.arguments()
        current=focus or self.key
        if not current and self.cmp.best:
            current=self.cmp.best.key
        chosen=None
        with QSignalBlocker(self.table):
            self.table.clear()
            best=self.cmp.best
            for match in self.cmp.matches:
                row=self.cmp.rows[match.key]
                if not show.include(row,match,**settings):
                    continue
                score=("Blocked" if match.blocked else
                       ("" if match.measured else "~")+f"{match.score:.1f}%")
                entry=QTreeWidgetItem([matching.description(row),score,show.category(row)])
                entry.setTextAlignment(1,Qt.AlignRight|Qt.AlignVCenter)
                entry.setToolTip(2,show.proportions(row,imperial=self.imperial))
                if match.blocked:
                    entry.setForeground(1,QColor(COLORS["error"]))
                elif not match.measured:
                    entry.setForeground(1,QColor(COLORS["muted"]))
                entry.setData(0,Qt.UserRole,match.key)
                entry.setToolTip(0,show.heading(row)+"\n"+show.top_line(row,match)+"\n"+match.summary)
                entry.setToolTip(1,show.top_line(row,match)+"\n"+match.summary)
                if best is match:
                    entry.setIcon(0,icon("check",COLORS["accent"]))
                    entry.setForeground(1,QColor(COLORS["accent"]))
                    font=entry.font(0)
                    font.setBold(True)
                    entry.setFont(0,font)
                self.table.addTopLevelItem(entry)
                if match.key==current:
                    chosen=entry
            if not chosen and self.table.topLevelItemCount():
                chosen=self.table.topLevelItem(0)
        count,total=self.table.topLevelItemCount(),len(self.cmp.rows)
        self.count.setText((f"{count} of {total}" if count!=total else str(total))+
                           (" donor" if total==1 else " donors"))
        if chosen:
            self.table.setCurrentItem(chosen)
            self.table.scrollToItem(chosen)
        else:
            self.change(None)

    def clear_actions(self):
        for section in (self.actions,self.facts,self.dimensions):
            while section.count():
                widget=section.takeAt(0).widget()
                widget.hide()
                widget.deleteLater()
        self.overview.verticalScrollBar().setValue(0)

    def change(self,item,*_):
        key=item.data(0,Qt.UserRole) if item else None
        if key!=self.key:
            self.geometry.clear()
            if self.tabs.currentIndex()==1:
                self.tabs.setCurrentIndex(0)
        self.key=key
        self.tabs.setTabEnabled(1,bool(key and not self.cmp.get(key).blocked))
        self.clear_actions()
        best=self.cmp.best
        self.auto.setEnabled(best is not None)
        self.auto.setText("Use recommended" if best else "No automatic fit")
        self.auto.setToolTip("Automatically choose "+matching.description(self.cmp.rows[best.key]) if best else self.cmp.advice())
        self.reset.setEnabled(best is not None)
        self.reset.setIcon(icon("check",COLORS["accent"]) if best else icon("info",COLORS["muted"]))
        self.reset.setToolTip(("Show "+matching.description(self.cmp.rows[best.key])+" without applying it")
                              if best else self.cmp.advice())
        self.reset.setVisible(best is not None)
        self.reset.setText("Show recommendation")
        for action in (self.auto,self.manual):
            primary=self.auto if best and best.key==key else self.manual
            action.setObjectName("primary" if action is primary else "")
            action.style().polish(action)
        self.status.clear()
        self.why.hide()
        self.inspect.hide()
        self.openView.hide()
        self.note.hide()
        self.evidence.hide()
        self.caveat.hide()
        for w in (self.manual,self.inspect,self.openView,self.geometry.load):
            w.setEnabled(False)
        self.details.clear()
        self.note.clear()
        self.subtitle.clear()
        self.summary.show()
        if not key:
            self.title.setText("No matches")
            self.summary.setText("Try a different search or clear the filters.")
            return
        row=self.cmp.rows[key]
        fit=self.cmp.get(key)
        self.title.setText(show.heading(row))
        recommended=bool(best and key==best.key)
        state=("Unavailable" if fit.blocked else "Recommended" if recommended else
               "Review fit" if fit.measured else "Estimate")
        colour="error" if fit.blocked else "accent" if recommended else "issue" if fit.uncertain else "muted"
        self.status.setText(state)
        self.status.setStyleSheet("font-weight:600;color:"+COLORS[colour])
        self.subtitle.setText(show.top_line(row,fit) if not fit.blocked else "")
        self.subtitle.setToolTip("Confidence    "+fit.confidence+"\nDonor    "+row["status"])
        fields=show.dimensions(row,imperial=self.imperial)
        for field,y,x,width in (("Class",0,0,1),("Doors",0,2,1),("Seats",0,4,1),
                                ("Wheelbase",1,0,1),("L × W × H",1,2,3)):
            if field in fields:
                name=QLabel(field,objectName="muted")
                if field=="L × W × H":
                    name.setToolTip("Length, width and height")
                self.dimensions.addWidget(name,y,x)
                self.dimensions.addWidget(label(fields[field],""),y,x+1,1,width)
        self.details.setPlainText(show.details(row,fit,self.cmp.source))
        self.manual.setEnabled(not fit.blocked)
        self.manual.setText("Use selected" if fit.measured else "Review selected")
        self.manual.setToolTip("Keep this donor in manual mode." if fit.measured else
                               "Measure the selected donor before choosing it in manual mode.")
        self.inspect.setEnabled(not fit.blocked and not fit.measured)
        self.inspect.setVisible(not fit.blocked and not fit.measured)
        self.openView.setVisible(not fit.blocked)
        self.openView.setEnabled(not fit.blocked)
        self.geometry.load.setEnabled(not fit.blocked)
        if fit.blocked:
            self.summary.setText("\n".join(fit.blocked))
            return
        reasons=fit.strengths
        self.why.setVisible(bool(reasons))
        self.summary.setText("\n".join(
            message.replace("seat anchors","seat positions").replace("sampled body coverage","body coverage")
            for message in reasons))
        self.summary.setVisible(bool(reasons))
        self.evidence.setText("Fitted parts" if fit.measured else "Donor features")
        self.evidence.show()
        self.caveat.setVisible(fit.measured)
        note="\n".join(filter(None,[
            matching.change_note(self.sourceProject,key),
            "Check these parts in 3D." if fit.concerns else
            "" if fit.measured else "Measure the fit before choosing this donor."]))
        self.note.setText(note)
        self.note.setVisible(bool(note))
        for warning in dict.fromkeys(fit.concerns):
            group,role=show.guide(warning,self.cmp.source)
            title=overlays.GROUPS[group]
            action=button(title,"Inspect this finding on the fitted source",partial(self.warning,group,role))
            action.setIcon(icon(GUIDE_ICONS[group]))
            action.setAccessibleName(warning+"  Open "+title)
            self.actions.addWidget(label(warning,""))
            self.actions.addWidget(action)
        for i,(group,title,evidence) in enumerate(show.fit_evidence(row,fit,self.cmp.source,imperial=self.imperial)):
            item=QToolButton()
            item.setIcon(icon(GUIDE_ICONS[group]))
            item.setText(title)
            item.setAccessibleName("Inspect "+title+" in 3D")
            item.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            item.setFocusPolicy(Qt.StrongFocus)
            item.setToolTip("Show "+overlays.GROUPS[group].lower()+" on the fitted vehicle.")
            item.clicked.connect(lambda checked=False,g=group:self.warning(g,None))
            self.facts.addWidget(item,i,0)
            value=label(evidence,"")
            if group=="damage" and fit.measured and fit.details.get("coverage") is not None:
                value.setToolTip("Share of flexible body samples within 1 mm of the deformation grid.")
            self.facts.addWidget(value,i,1)

    def show_page(self,index):
        if index!=1:
            self.geometry.expand.setChecked(False)
        self.adjust_list()
        if index==1 and self.geometry.scene is None and self.geometry.load.isEnabled():
            self.preview()

    def measure(self):
        key=self.key
        if not key:
            return False
        match=self.cmp.get(key)
        if not match.measured and not match.blocked:
            name=matching.description(self.cmp.rows[key])
            result=self.task("Checking the fit for "+name,lambda **kw:self.cmp.inspect(key))
            if result is None:
                return False
            if result.blocked:
                self.filters.fit.setChecked(False)
                self.filters.delay.stop()
            self.fill(key)
        return not self.cmp.get(key).blocked

    def preview(self,*,original=True):
        if not self.measure():
            return False
        key=self.key
        if self.geometry.key!=key:
            scene=self.task("Preparing 3D comparison",lambda **kw:overlays.fitted(self.cmp,key))
            if scene is None:
                return False
            self.geometry.display(key,scene,original=original)
        self.tabs.setCurrentIndex(1)
        return True

    def warning(self,group,role):
        if self.preview(original=False):
            view=self.geometry
            view.show_model("fitted")
            view.set_guides([group])
            view.owner=role
            view.refresh()

    def jump(self):
        layer=self.geometry.primary
        self.route=(show.PAGES[layer],self.geometry.view.selection)
        self.reject()

    def choose(self,automatic):
        if not automatic and (not self.key or not self.cmp.get(self.key).measured):
            self.measure()
            self.tabs.setCurrentIndex(0)
            return
        key=None if automatic else self.key
        result=self.task("Verifying original resources",lambda **kw:self.cmp.choose(key,**kw))
        if result is not None:
            self.selection=result
            self.accept()
