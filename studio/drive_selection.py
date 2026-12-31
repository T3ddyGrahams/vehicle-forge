"""Rank compatible drive trains with explicit, optional evidence."""
from copy import deepcopy
from dataclasses import dataclass
import math

from startup_family import VEHICLE_CLASSES

CATEGORIES = {value:name.replace("_"," ").title() for name,value in VEHICLE_CLASSES.items()}
CATEGORIES.update({8:"Motorcycle",9:"Off-road",10:"Industrial",11:"Utility",12:"Van",13:"Cycle",
                   14:"Watercraft",15:"Helicopter",16:"Aircraft",17:"Service",18:"Emergency",
                   19:"Military",20:"Commercial",21:"Rail",28:"Pickup",29:"Pickup"})


def number(value):
    return float(value) if type(value) in (float,int) and math.isfinite(value) else None


def traction(bias):
    return "RWD" if bias<=0 else "FWD" if bias>=1 else "AWD"


def targets(project, dimensions=None):
    info = project.get("gta5",{})
    fit = project.get("fit",{})
    raw = info.get("sourceHandling",{})
    engine = info.get("vehicle",{}).get("audioNameHash") or ""
    if not isinstance(engine,str):
        engine = ""
    meta = {key:number(raw.get(field)) for key,field in (
        ("mass","fMass"),("steering","fSteeringLock"),("bias","fDriveBiasFront"),
        ("ratios","nInitialDriveGears"), ("force","fInitialDriveForce"))}
    if meta["steering"] is not None:
        meta["steering"] = math.radians(meta["steering"])
    if meta["mass"] is None:
        meta["mass"] = number(fit.get("handling_overrides",{}).get("fMass"))
    meta.update(category=VEHICLE_CLASSES.get(fit.get("vehicle_class")),engine=engine.strip().lower())
    if dimensions:
        for name in ("length","width","height","wheelbase","category","cylinders"):
            if meta.get(name) is None:
                meta[name]=number(dimensions.get(name))
    return meta


@dataclass(frozen=True)
class Match:
    profile: object
    score: int
    reasons: tuple
    title: str = ""


def sound_rank(project, profiles, src, measurements):
    """Compare audio evidence independently from the structural vehicle fit."""
    reference = profiles.get(src["engine"])
    direct = reference is not None
    if not direct:
        reference = profiles.get(project.get("fit",{}).get("handling_profile"))
    target = reference.name if reference else ""
    label = ("source profile" if direct else "selected drive") + (" " + target if target else "")
    items = []
    for key, p in profiles.items():
        score = 0.
        reasons = []
        def vote(weight, similarity, reason):
            nonlocal score
            if similarity > 0:
                score += weight * min(similarity, 1.)
                reasons.append(reason)

        linked = key == src["engine"]
        if linked:
            vote(100, 1., "Matches the imported audio reference")
        elif reference and hasattr(p, "affinity"):
            common = p.affinity(reference)
            if common:
                count = len(set(p.layers).intersection(reference.layers))
                vote(60 if direct else 33, common, f"{count} audio links shared with {label}")
        elif reference is p:
            vote(20, 1., "Matches the selected drive")

        if src["category"] is not None and src["category"] == p.category:
            vote(12, 1., "Same vehicle class")
        drive = getattr(p, "drive", p)
        if drive:
            gears = number(drive.ratios)
            if gears and src.get("ratios"):
                gap = abs(gears - src["ratios"])
                vote(11, 1. - gap / 3.,
                     f"{gears:g} gears match" if not gap else f"Similar gear count ({gears:g})")
            if src.get("bias") is not None and 0 <= src["bias"] <= 1:
                if traction(src["bias"]) == traction(drive.bias):
                    vote(4, 1., "Same drive type")
            inertia = number(getattr(drive, "inertia", None))
            if inertia and inertia>0 and src.get("inertia") and src["inertia"]>0:
                difference = abs(math.log(inertia/src["inertia"]))
                vote(9, 1. - difference / .5, "Similar engine inertia")
        # Only count explicit measured data from a matching source, never bounds.
        observed = measurements.get(key, {})
        for attr, phrase, weight in (("cylinders","cylinder count",24), ("layout","engine layout",16),
                                     ("aspiration","aspiration",12), ("fuel","fuel type",10)):
            if src.get(attr) and src[attr] == observed.get(attr):
                vote(weight,1., "Same "+phrase)
        for attr, phrase in (("displacement_l", "displacement"), ("redline_rpm","redline")):
            value = number(observed.get(attr))
            if value and value>0 and number(src.get(attr)) and src[attr]>0:
                vote(10, 1.-abs(math.log(value/src[attr]))/.25, "Similar "+phrase)
        items.append(Match(p, 100 if linked else min(99,round(score)),
                           tuple(reasons) or ("No matching sound evidence",)))
    return sorted(items,key=lambda m:(-m.score,m.profile.name))


def rank(project, profiles, *, dimensions=None, measurements=None, sound=False):
    """Missing evidence has no positive vote. Ties are stable across rescans."""
    src = targets(project,dimensions)
    measurements = measurements or {}
    if sound:
        src["inertia"] = number(project.get("gta5",{}).get("sourceHandling",{}).get("fDriveInertia"))
        if dimensions:
            for field in ("layout","aspiration","fuel","displacement_l","redline_rpm"):
                src[field] = dimensions.get(field)
        return sound_rank(project, profiles, src, measurements)
    engine = profiles.get(src["engine"])
    results = []
    for key,p in profiles.items():
        scores = []
        def vote(weight,similarity,label):
            scores.append((weight,max(0.,min(1.,similarity)),label))

        def compare(field,value,weight,scale):
            target = src.get(field)
            if value is not None and target is not None and target>0 and value>0:
                vote(weight,1.-abs(math.log(value/target))/scale,field)

        if src["category"] is not None:
            family = ({0,1,3},{4,5,6,7},{2,9,29},{12,17,18,20})
            similar = any({src["category"],p.category}<=group for group in family)
            vote(24,1. if p.category==src["category"] else .45 if similar else 0.,"class")
        drive = getattr(p,"drive",p)
        if drive:
            compare("mass",drive.mass,24,.5)
            compare("steering",drive.steering,10,.5)
            compare("ratios",drive.ratios,10,.7)
            if src["bias"] is not None and 0<=src["bias"]<=1:
                same = traction(src["bias"])==traction(drive.bias)
                vote(18,(1.-abs(drive.bias-src["bias"])) if same else 0.,"drivetrain")
        if key==src["engine"]:
            vote(18,1.,"original engine reference")
        elif engine:
            vote(9,1.-abs(math.log(engine.inertia/p.inertia)), "engine inertia")
        meta = measurements.get(key,{})
        for field,wt in (("wheelbase",22),("length",10),("width",8),("height",6)):
            compare(field,number(meta.get(field)),wt,.28)
        if number(meta.get("cylinders")) and src.get("cylinders"):
            vote(12,int(meta["cylinders"]==src["cylinders"]),"cylinders")
        if not scores:
            result = 0
            reasons = ("Insufficient source evidence",)
        else:
            result = round(100*sum(w*x for w,x,_ in scores)/sum(w for w,x,_ in scores))
            reasons = tuple(f"{k} {x:.0%}" for _,x,k in scores)
        results.append(Match(p,result,reasons,meta.get('title','')))
    return sorted(results,key=lambda m:(-m.score,m.profile.name!=project["template"],m.profile.name))


def select(project, profile, *, preserve=True, sound=False):
    """Build a candidate. Confirmation is required to drop existing coefficients."""
    from handling_catalog import validate
    result = deepcopy(project)
    fit = result["fit"]
    if sound:
        if profile is None:
            fit.pop("native_audio",None)
        else:
            fit["native_audio"]=profile.name
        return result
    if profile is None:
        fit.pop("handling_profile",None)
    else:
        fit["private_handling_info"]=True
        fit["handling_profile"]=profile.name
    if not preserve:
        fit.pop("handling_overrides",None)
    donor=fit.get("handling_profile",result["template"])
    values=fit.get("handling_overrides",{})
    if donor=="deviant" and values:
        raise ValueError("This drive requires stock settings. Clear overrides explicitly first.")
    validate(values,fit.get("private_handling_info",False),donor=donor)
    return result


def measurements(project,doc,data):
    import numpy as np
    from fit_scene import inspect_scene, occupant_units
    from import_rules import dimensions
    scene=inspect_scene(doc,data,project["config"])
    dims=dimensions(scene)
    scale=occupant_units(scene)
    if project.get("gta5") or .6<=scale<=1.6:
        scale=1.
    w,h,l=np.array(dims["source_extent"])/scale
    result=dict(width=float(w),height=float(h),length=float(l))
    if "axles" in dims:
        result["wheelbase"]=abs(float(dims["axles"][0]))/scale
    return result


def compare(project,doc,data,sound=False):
    from drive_profiles import catalogue
    if sound:
        import engine_audio
        from dataclasses import replace
        from title_data import current_archive, vehicles
        archive=current_archive()
        voices=engine_audio.catalogue(archive)
        try:
            engines,_=catalogue(archive)
        except (ValueError,OSError):
            engines={}
        available={k:replace(v,drive=engines.get(k)) for k,v in voices.items()}
        excluded=vehicles(archive).keys()-available.keys()
        from engine_sound.settings import source_values
        return rank(project,available,dimensions=source_values(project,doc),sound=True),len(excluded)
    else:
        available,excluded=catalogue()
    dims=measurements(project,doc,data)
    # Body proportions matter here only for the handling fit.
    from donor_inventory import Inventory
    try:
        index=Inventory()
        sizes={}
        for key,row in index.scan().items():
            if key not in available:continue
            label=index.names.get(key,{})
            title=" ".join(filter(None,(label.get("make"),label.get("name"))))
            sizes[key]=dict(row.get("dimensions") or {},title=title)
    except (OSError,ValueError):
        sizes={}
    return rank(project,available,dimensions=dims,measurements=sizes,sound=sound),len(excluded)


from PySide6.QtCore import QTimer, Qt, QEvent
from PySide6.QtWidgets import QHeaderView, QSplitter, QComboBox, QWidget, QScrollArea, QSizePolicy
from design import COLORS, M, S, icon
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)


class _Column(QTableWidgetItem):
    def __init__(self, value, index, key=None):
        super().__init__(value)
        self.setData(Qt.UserRole,index)
        self.key = key if key is not None else value.casefold()

    def __lt__(self, other):
        return self.key < other.key


def sound_kind(voice):
    routes = getattr(voice,"routes",())
    if "electricengine" in routes:
        return "Dual" if "engine" in routes else "Electric"
    return "Combustion" if "engine" in routes else "—"


def sound_attributes(voice):
    drive = getattr(voice,"drive",None)
    kind = sound_kind(voice)
    setup = [("Class", CATEGORIES.get(voice.category,str(voice.category)))]
    if kind!="—":
        setup.append(("Sound",kind))
    if drive:
        setup.extend((("Drive",traction(drive.bias)), ("Transmission", f"{drive.ratios} gears"),
                      ("Inertia", f"{drive.inertia:.3f}")))
    effects = [effect.title() for effect in getattr(voice,"routes",()) if effect not in ("engine","electricengine")]
    if effects:
        setup.append(("Effects",", ".join(effects)))
    return setup


def sound_facts(voice):
    return "\n".join(f"{'Effect routes' if key=='Effects' else key}  {value}"
                     for key,value in sound_attributes(voice))


class DriveDialog(QDialog):
    def __init__(self,parent,project,doc,data,*,sound=False,comparison=None):
        super().__init__(parent)
        self.original=project
        self.selection=None
        self.sound=sound
        self.rows=[]
        self.matches=None
        self.key="native_audio" if sound else "handling_profile"
        self.setWindowTitle("Select native engine sound" if sound else "Choose a handling profile")
        layout=QVBoxLayout(self)
        layout.setContentsMargins(M,M,M,M)
        layout.setSpacing(S)
        area=self.screen().availableGeometry()
        self.resize(min(1080 if sound else 925,area.width()-40),
                    min(684 if sound else 590,area.height()-68))
        self.info=QLabel("Checking sound profiles…" if sound else "Checking handling profiles…")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.PlainText)
        heading=QHBoxLayout()
        heading.addWidget(self.info,1)
        self.count=QLabel()
        self.count.setObjectName("muted")
        heading.addWidget(self.count)
        layout.addLayout(heading)
        self.split=QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split,1)
        list_widget=QWidget()
        self.split.addWidget(list_widget)
        left=QVBoxLayout(list_widget)
        left.setContentsMargins(0,0,S if sound else 0,0)
        left.setSpacing(S)
        self.filter=QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("Search sounds" if sound else "Search handling")
        self.filter.setToolTip("Find a vehicle, engine or effect" if sound else "Find a model, class or drive type")
        self.filter.setAccessibleName(self.filter.placeholderText())
        self.filter.addAction(icon("search",COLORS["muted"]), QLineEdit.LeadingPosition)
        search=QHBoxLayout()
        search.addWidget(self.filter,1)
        left.addLayout(search)
        headings=["Vehicle","Match","Class","Mass (kg)","Drive","Gears","Steering","Brake","Inertia"]
        if sound:
            from voice_preview import VoicePreview
            self.family=QComboBox()
            self.family.setAccessibleName("Sound filter")
            self.family.setToolTip("Filter by confirmed audio routing. Effect routes do not prove physical engine equipment.")
            self.family.addItems(["All sounds","Combustion","Electric","Dual","Turbo","Supercharger","Intake"])
            self.family.currentIndexChanged.connect(lambda _:self.search(self.filter.text()))
            search.addWidget(self.family)
            self.more=QCheckBox("Details")
            self.more.setToolTip("Show full profile details and additional columns.")
            self.more.toggled.connect(self._fit_columns)
            self.more.toggled.connect(self.highlight)
            search.addWidget(self.more)
            self.preview=VoicePreview(parent)
            tools=QScrollArea()
            tools.setWidgetResizable(True)
            tools.setWidget(self.preview)
            tools.setMinimumWidth(316)
            self.split.addWidget(tools)
            self.split.setSizes([630,390])
            self.split.setStretchFactor(0,1)
            self.finished.connect(lambda _r:self.preview.shutdown())
            self.finished.connect(self._stop_reading)
            headings=["Vehicle","Class","Audio","Gears","Inertia","Links"]
        self.table=QTableWidget(0,len(headings))
        self.table.setHorizontalHeaderLabels(headings)
        self.table.setAccessibleName("Native engine profiles" if sound else "Handling profiles")
        self.table.setShowGrid(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        left.addWidget(self.table,1)
        self.details=QLabel()
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True)
        self.details.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        left.addWidget(self.details)
        self.keep=QCheckBox("Keep my adjustments")
        self.keep.setToolTip("Carry over the values you changed. Clear the check to use the new profile’s settings.")
        self.keep.setChecked(True)
        self.keep.setVisible(not sound and bool(project["fit"].get("handling_overrides")))
        layout.addWidget(self.keep)
        bar=QHBoxLayout()
        reset=QPushButton("Use default sound" if sound else "Use donor handling")
        reset.setAutoDefault(False)
        reset.clicked.connect(lambda:self.apply(None))
        bar.addWidget(reset)
        self.best=QPushButton("Best match")
        self.best.setAutoDefault(False)
        self.best.setEnabled(False)
        self.best.clicked.connect(self.recommend)
        bar.addWidget(self.best)
        bar.addStretch()
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        self.ok=buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("Use profile")
        self.ok.setObjectName("primary")
        self.ok.setEnabled(False)
        buttons.accepted.connect(self.confirm)
        buttons.rejected.connect(self.reject)
        self.table.cellDoubleClicked.connect(lambda *_: self.confirm())
        bar.addWidget(buttons)
        layout.addLayout(bar)
        self.filter.textChanged.connect(self.search)
        self.table.itemSelectionChanged.connect(self.highlight)
        self.filter.setFocus()
        self.table.viewport().installEventFilter(self)
        if sound:
            self.split.installEventFilter(self)
        if comparison is not None:
            self.populate(*comparison)
        else:
            from concurrent.futures import ThreadPoolExecutor
            self.pool=ThreadPoolExecutor(1)
            self.job=self.pool.submit(compare,project,doc,data,sound)
            self.pool.shutdown(wait=False)
            self.poll=QTimer(self)
            self.poll.timeout.connect(self.finish)
            self.poll.start(100)
            self.finished.connect(lambda *_: self.poll.stop())

    def finish(self):
        if not self.job.done():
            return
        self.poll.stop()
        try:
            self.populate(*self.job.result())
        except Exception as exc:
            self.info.setText("Can’t read profiles. Check the game folder in Settings.")
            self.info.setToolTip(str(exc))

    def _stop_reading(self):
        if hasattr(self,"job"):
            self.poll.stop()
            self.job.cancel()

    def eventFilter(self, source, event):
        if event.type()==QEvent.Resize and hasattr(self,"table") and source is self.table.viewport():
            self._fit_columns()
        if event.type()==QEvent.Resize and self.sound and source is self.split:
            if self.preview.set_compact(event.size().height()<464):
                self.highlight()
        return super().eventFilter(source,event)

    def _fit_columns(self):
        # Every hidden audio field is repeated in the preview description.
        if self.sound:
            width=self.table.viewport().width()
            header=self.table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Stretch)
            for column,limit in ((5,574),(4,486),(3,385),(2,351),(1,233)):
                self.table.setColumnHidden(column,width<limit or (column>=4 and not self.more.isChecked()))
        else:
            header=self.table.horizontalHeader()
            header.setSectionResizeMode(0,QHeaderView.Stretch)
            width=self.table.viewport().width()
            # Leave room for the name. The tooltip keeps every value at small widths.
            space=width-162
            for column,nominal in enumerate((76,105,90,68,64,86,75,79),1):
                size=max(nominal,header.sectionSizeHint(column))
                header.setSectionResizeMode(column,QHeaderView.Fixed)
                header.resizeSection(column,size)
                space-=size
                self.table.setColumnHidden(column,space<0)

    def populate(self,rows,excluded):
        self.rows=rows
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        fit=self.original["fit"]
        current=fit.get(self.key,"Default donor sound" if self.sound else self.original["template"])
        selected=None
        for i,row in enumerate(rows):
            p=row.profile
            if p.name==current:
                selected=i
            category=CATEGORIES.get(p.category,str(p.category))
            if self.sound:
                d=getattr(p,"drive",None)
                fields=[(p.name,None),(category,None),(sound_kind(p),None),
                        (str(d.ratios) if d else "—",d.ratios if d else -1),
                        (f"{d.inertia:.3f}" if d else "—",d.inertia if d else -1),
                        (str(len(getattr(p,"layers",()))),len(getattr(p,"layers",())))]
                tip=sound_facts(p)+"\n"+"\n".join(row.reasons)
            else:
                fields=[(row.title or p.name.replace("_"," ").title(),None),(f"{row.score}%" if row.score else "—",row.score),
                    (category,None),(f"{p.mass:g}",p.mass),(traction(p.bias),None),(str(p.ratios),p.ratios),
                    (f"{math.degrees(p.steering):.1f}°",p.steering),(f"{p.brake:.3f}",p.brake),(f"{p.inertia:.3f}",p.inertia)]
                tip=p.name+"\n"+"\n".join(
                    f"{self.table.horizontalHeaderItem(k).text()}    {v}" for k,(v,_) in enumerate(fields))
                if row.reasons:tip+="\n\n"+"\n".join(row.reasons)
            for j,(value,number_key) in enumerate(fields):
                item=_Column(value,i,number_key)
                item.setToolTip(tip)
                self.table.setItem(i,j,item)
        header=self.table.horizontalHeader()
        header.setSortIndicator(-1,Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        header.sortIndicatorChanged.connect(self._resort)
        self._fit_columns()
        self.best.setEnabled(bool(rows and rows[0].score))
        if self.sound:
            count=sum(row.score==rows[0].score for row in rows) if rows and rows[0].score else 0
            self.ties=count
            self.info.setText("Current sound    " + current)
            self.info.setToolTip("The vehicle and handling stay unchanged.")
            self.count.setToolTip(f"{len(rows)} available sound profiles\n{excluded} outside this set")
            self.best.setText(f"Top {count} matches" if count>1 else "Best match")
            self.best.setToolTip("Show the highest-ranked available profiles. Equal scores have no preferred order.")
            for j,hint in enumerate(("Vehicle associated with this native voice","Original vehicle class",
                    "Types of active engine sound routes, not a physical engine specification.",
                    "Gears in the original drive profile","Engine inertia in the original drive profile",
                    "Number of non-universal audio links, including shared effects.")):
                self.table.horizontalHeaderItem(j).setToolTip(hint)
        else:
            caption=self.table.item(selected,0).text() if selected is not None else current.replace("_"," ").title()
            self.info.setText("Current handling    " + caption)
            self.info.setToolTip("Handling    "+current+"\nVehicle donor    "+self.original["template"])
            self.table.horizontalHeaderItem(1).setToolTip("Estimated fit from available vehicle data.")
            self.count.setToolTip(f"{len(rows)} compatible profiles\n{excluded} outside the supported car layout")
        self.search(self.filter.text())
        if selected is not None and not self.table.isRowHidden(selected):
            self.table.selectRow(selected)
        elif self.sound and rows and not self.filter.text() and not self.family.currentIndex():
            self.table.selectRow(0)

    def _resort(self,*_):
        # Table sorting moves item identities, but hidden rows belong to the view.
        self.search(self.filter.text())

    def recommend(self):
        self.filter.clear()
        if self.sound:
            self.family.setCurrentIndex(0)
        if self.rows:
            header=self.table.horizontalHeader()
            header.setSortIndicator(-1,Qt.AscendingOrder)
            self.table.setSortingEnabled(False)
            for i in range(len(self.rows)):
                self.table.item(i,0).key=self.table.item(i,0).data(Qt.UserRole)
            self.table.sortItems(0,Qt.AscendingOrder)
            for i in range(len(self.rows)):
                name=self.table.item(i,0)
                name.key=name.text().casefold()
            header.setSortIndicator(-1,Qt.AscendingOrder)
            self.table.setSortingEnabled(True)
            self.table.selectRow(0)
            self.table.scrollToTop()
            self.highlight()

    def search(self,text):
        for i in range(len(self.rows)):
            item=self.table.item(i,0)
            if item is None:
                continue
            p=self.rows[item.data(Qt.UserRole)].profile
            if self.sound:
                kind=self.family.currentText()
                effects=[k.casefold() for k in getattr(p,"routes",())]
                values=p.name+" "+sound_facts(p)
                hidden=(self.family.currentIndex()>0 and kind!=sound_kind(p) and kind.lower() not in effects)
            else:
                values=p.name+" "+" ".join(self.table.item(i,k).text() for k in (0,2,4))
                hidden=False
            self.table.setRowHidden(i,hidden or not all(word in values.casefold() for word in text.casefold().split()))
        found = sum(1 for i in range(len(self.rows)) if not self.table.isRowHidden(i))
        self.matches=found
        self.count.setText(f"{found} profiles" if found != 1 else "1 profile")
        self.highlight()

    def current(self):
        i=self.table.currentRow()
        if 0<=i<len(self.rows) and not self.table.isRowHidden(i) and self.table.selectedItems():
            return self.rows[self.table.item(i,0).data(Qt.UserRole)]

    def highlight(self):
        row=self.current()
        reasons="\n".join(row.reasons) if row else "Select a profile."
        if self.sound:
            if row:
                voice=row.profile
                layers=len(getattr(voice,"layers",()))
                facts=sound_attributes(voice)
                if self.more.isChecked():
                    facts.append(("Audio links", layers))
                self.preview.select(row,facts,expanded=self.more.isChecked())
                tip=f"{voice.name}\n{sound_facts(voice)}\nAudio links  {layers}\n{reasons}"
                title="Recommended" if row.score and row.score==self.rows[0].score else ""
                if title and self.ties>1:
                    title=f"One of {self.ties} equal matches"
                reasons="\n".join(filter(None,(title, row.reasons[0] if row.reasons else "")))
            else:
                self.preview.select(None)
                tip=reasons
        else:
            tip=reasons
            if row:
                tip=self.table.item(self.table.currentRow(),0).toolTip()
                if row.reasons:
                    reasons="\n".join(t[:1].upper()+t[1:] for t in row.reasons[:2])
        self.details.setToolTip(tip)
        self.details.setText("No matching profiles" if self.matches == 0 else reasons)
        self.ok.setEnabled(bool(row))

    def confirm(self):
        row=self.current()
        if row:
            self.apply(row.profile)

    def apply(self,profile):
        try:
            self.selection=select(self.original,profile,preserve=self.keep.isChecked(),sound=self.sound)
        except ValueError as exc:
            self.details.setText(str(exc))
            return
        self.chosen=next((r for r in self.rows if r.profile.name==self.selection["fit"].get(self.key,self.original["template"])),None)
        self.accept()
