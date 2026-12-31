import sys,struct
from pathlib import Path
if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from launch_site import configure_site
    configure_site()
    if sys.platform != "win32" and sys.argv[1:2] in (["--startup"], ["--launch-active"]):
        raise SystemExit("Native runner operations require Windows.")
_verify_offline = __name__ == "__main__" and sys.argv[1:] == ["--verify-offline"]
if _verify_offline:
    import os, tempfile
    _verification = tempfile.TemporaryDirectory(prefix="forge-check-")
    os.environ.update(LOCALAPPDATA=_verification.name, APPDATA=_verification.name)
    if os.name != "nt":
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            os.environ[key] = str(Path(_verification.name) / key)
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if sys.argv[1:2] in (["--worker"], ["--build"], ["--startup"]):
        if sys.platform == "win32":
            from runtime_terms import require_accepted
            try:
                require_accepted()
            except ValueError as exc:
                raise SystemExit(str(exc))
    else:
        from preview_backend import configure
        configure()
        from qt_appdata import configure_identity
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtWidgets import QApplication
        from design import install_theme
        configure_identity()
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setDepthBufferSize(24)
        from studio_settings import antialias_samples
        fmt.setSamples(4 if _verify_offline else antialias_samples())
        QSurfaceFormat.setDefaultFormat(fmt)
        app = QApplication(sys.argv)
        install_theme(app)
        from vehicle_runtime.app_release import VERSION
        app.setApplicationVersion(VERSION)
        # The isolated UI self-check has no runner, encoder or player setup.
        if sys.platform == "win32" and not _verify_offline:
            from runtime_terms import start_windows_session
            if not start_windows_session():
                raise SystemExit(0)
from project import *

sys.path.insert(0,str(ROOT))
if __name__=="__main__" and sys.argv[1:2]==["--worker"]:
    from build_worker import run
    sys.exit(run(Path(sys.argv[2])))
if __name__=="__main__" and sys.argv[1:2] in (["--build"],["--startup"]):
    import traceback
    with open(sys.argv[3],"w",encoding="utf8",buffering=1) as log:
        sys.stdout=sys.stderr=log
        try:
            if sys.argv[1]=="--build":
                compile_project(load(sys.argv[2]))
            else:
                from vehicle_runtime import reference_host
                print("10  Checking installed packages and native profile",flush=True)
                backup=reference_host.stage()
                print("90  Private startup staged. Backup "+str(backup),flush=True)
                if sys.argv[2]=="launch":
                    print("100  Host started. PID "+str(reference_host.launch()),flush=True)
                else:print("100  Startup configuration ready",flush=True)
        except Exception:
            traceback.print_exc()
            sys.exit(1)
    sys.exit(0)

sys.path.insert(0,str(ROOT))
from vehicle_runtime import library,reference_host,runners
from viewport import View,scene,preview_config as view_config
from automotive import ROLES
from donor_selection import DonorDialog, donor_box
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt,QTimer
from PySide6.QtGui import QColor,QFont,QShortcut,QKeySequence

from first_launch import setup,first_run
from design import disclosure
from editor_widgets import Caption, InfoRows, TaskHint
from workspace import Workspace, THEME as STYLE, installed_item, confirm_removal
from project_sections import Page

def wheel_choice(cfg):
    if cfg.get("wheel_source")=="imported" and cfg.get("retain_native_tyres"):
        return "mixed"
    return cfg.get("wheel_source","native")


def panel(vertical=True):
    w=QWidget()
    layout=(QVBoxLayout if vertical else QHBoxLayout)(w)
    layout.setContentsMargins(5,4,5,4)
    layout.setSpacing(8)
    return w,layout

def label(text,style="muted"):
    q=QLabel(text)
    q.setObjectName(style)
    q.setWordWrap(True)
    return q

def action(layout,text,fn,primary=False):
    b=QPushButton(text)
    if primary:b.setObjectName("primary")
    b.clicked.connect(lambda:fn())
    layout.addWidget(b)
    return b

from identity_editor import IdentityEditor,migrate

from build_console import BuildConsole

class Studio(BuildConsole,IdentityEditor,Workspace,QMainWindow):
    def prepare_references(self, *, choose_folder=False, close_when_ready=False):
        from resource_dialog import Resources
        dialog = Resources(self,close_when_ready=close_when_ready)
        if choose_folder and dialog.controls.isEnabled():
            QTimer.singleShot(0, lambda: dialog.browse("directory"))
        dialog.exec()
        self.ready_snapshot=None
        self.requirements.setText("")

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Vehicle Forge Studio")
        self.forge_menu=forge_menu=QMenu("Vehicle Forge",self)
        forge_menu.addAction("Local setup...", lambda: setup(self))
        from support_report import preview
        forge_menu.addAction("Preview support report...", lambda: preview(self))
        forge_menu.addAction("Original game files && resources...", self.prepare_references)
        area=self.screen().availableGeometry()
        self.resize(min(1550,int(area.width()*.92)),min(960,int(area.height()*.9)))
        self.p=self.path=self.proc=None
        if not _verify_offline:
            runners.detect()
        try:
            self.runner_key=runners.active()
        except (ValueError,TypeError,KeyError,OSError):
            self.runner_key=runners.REFERENCE
            self.prefs_invalid=True
        self.package_states={}
        self.session_note=self.library_error=""
        self.saved=None
        root,col=panel()
        self._test_settings=_verify_offline
        split=self.shell(root,col)
        from editor_chrome import ViewportChrome
        self.chrome=ViewportChrome(self,split)
        self.init_inspector()
        self.fields={}
        self.sections=[]
        for tab in ["Identity","Materials","Components","Profile","Handling","Engine Sound"]:
            body=self.page(tab)
            if tab=="Identity":
                from import_dialog import diagnostics
                self.import_snapshot=None
                self.import_health=TaskHint()
                self.import_health.setToolTip("Fit checks cover the model. Test driving and damage in the game.")
                readiness=disclosure(body,"Project checks",True)
                readiness.addWidget(self.import_health)
                review=action(readiness,"Review fit and components…",lambda:diagnostics(self))
                review.setToolTip("See issues by severity, highlight individual parts and open their controls (Ctrl+Shift+D).")
                self.project_state=label("")
                self.project_state.setTextFormat(Qt.PlainText)
                readiness.addWidget(self.project_state)
                form=QFormLayout()
                form.setVerticalSpacing(8)
                disclosure(body,"Vehicle identity",True).addLayout(form)
                package=QFormLayout()
                package.setVerticalSpacing(8)
                disclosure(body,"Package details").addLayout(package)
                for k,s in zip("name manufacturer modelName modelYear variant model category author license version description".split(),
                    ["Display name","Manufacturer","Model","Model year","Variant / trim","Internal ID","Class label","Author","License","Version","Description"]):
                    self.fields[k]=v=QLineEdit()
                    (package if k in ("model","category","author","license","version","description") else form).addRow(s,v)
                    v.setAccessibleName(s)
                    if k=="model":
                        self.hash=label("")
                        v.textChanged.connect(lambda val:self.hash.setText("0x"+model_hash(val)))
                        package.addRow("Model hash",self.hash)
                        from editor_help import tip
                        v.setToolTip(tip("Internal ID"))
                self.identity_tools(disclosure(body,"Detect or restore metadata"))
                self.source=Caption("Source","eyebrow")
                self.source.setTextFormat(Qt.PlainText)
                self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            elif tab=="Materials":
                from material_controls import menu
                self.material=menu("Find a material by name or number", searchable=True)
                self.material.activated.connect(self.select_material)
                from material_editor import MaterialEditor
                self.material_editor=MaterialEditor(self,body)
            elif tab=="Components":
                from startup_family import ATTACHMENTS, PHOENIX_INDUCTION
                base=body
                def group(*pages):
                    widget,box=panel()
                    base.addWidget(widget)
                    self.sections.append((widget,pages))
                    return box
                body=group(Page.WHEELS)
                body.addWidget(label("Wheel source","eyebrow"))
                from material_controls import menu
                self.wheel_source=menu("Wheel source")
                self.wheel_source.addItem("Use imported wheels","imported")
                self.wheel_source.addItem("Use donor wheels","native")
                self.wheel_source.addItem("Imported rims with donor tyres","mixed")
                self.wheel_source.setToolTip(
                    "Imported wheels keep compatible donor parts where needed. Mixing tyres requires separate rims.")
                self.wheel_source.activated.connect(self.change_wheel_source)
                body.addWidget(self.wheel_source)
                self.wheel_note=label("")
                body.addWidget(self.wheel_note)
                action(body,"Fit wheels",lambda:self.configure_vehicle("wheels"))
                from part_inspectors import compare_action
                self.wheel_measurements=InfoRows()
                self.wheel_measurements.setToolTip("Diameter and width in the units of the source model.")
                body.addWidget(self.wheel_measurements)
                compare_action(self,body,"wheels","Wheel fit in 3D…")
                compare_action(self,body,"suspension","Suspension travel…")
                body=group(Page.INTERIOR)
                motion=group(Page.ANIMATIONS)
                from panel_preview import PanelPreview
                self.panel_preview=PanelPreview(self,motion)
                from motion_panel import edit as edit_motion
                action(motion,"Panel assignments and pivots…",lambda:edit_motion(self,role=self.panel_preview.active_role())).setToolTip(
                    "Edit the hinge for export. The donor sets opening angles and window travel in game.")
                compare_action(self,motion,"glass","Window movement in 3D…")
                from occupant_panel import SeatPanel
                self.seats_panel=SeatPanel(self,body,action,label)
                body=group(Page.INTERIOR,Page.WHEELS)
                self.guides=QCheckBox("Show editing guides")
                import anchor_editor
                self.guides.setToolTip("Edit anchor points on the source model.")
                self.guides.toggled.connect(lambda _:anchor_editor.refresh_guides(self) if self.p else None)
                body.addWidget(self.guides)
                from wheel_panel import WheelPanel
                self.wheel_panel=WheelPanel(self,body)
                anchor_editor.install(self,disclosure(body,"Precise movement"))
                body=group(Page.INTERIOR)
                body=disclosure(body,"Seat and steering coordinates")
                body.addWidget(label("Seat position and heading"))
                self.seat_fields={}
                for side in ("left","right"):
                    field=QLineEdit()
                    body.addWidget(label(side.title()+" seat"))
                    field.setAccessibleName(side.title()+" seat")
                    field.setPlaceholderText("X, Y, Z, heading in degrees")
                    field.editingFinished.connect(self.preview)
                    self.seat_fields[side]=field
                    body.addWidget(field)
                body.addWidget(label("Steering centre"))
                self.steering_field=QLineEdit()
                self.steering_field.setPlaceholderText("Automatic or X, Y, Z")
                self.steering_field.editingFinished.connect(self.preview)
                body.addWidget(self.steering_field)
                action(body,"Detect steering target",self.detect_steering_target)
                body.addWidget(label("Steering axis (experimental)"))
                self.steering_normal_field=QLineEdit()
                self.steering_normal_field.setPlaceholderText("Automatic or X, Y, Z")
                self.steering_normal_field.editingFinished.connect(self.preview)
                body.addWidget(self.steering_normal_field)
                body=group(Page.WHEELS)
                body=disclosure(body,"Wheel anchors and brakes")
                action(body,"Fit Brakes to Wheels",self.fit_brakes)
                self.brakes=label("")
                body.addWidget(self.brakes)
                self.wheels={}
                for corner,title in zip(["lf","rf","lr","rr"],["Front left","Front right","Rear left","Rear right"]):
                    body.addWidget(QLabel(title))
                    combo=QComboBox()
                    combo.setEditable(True)
                    combo.setMinimumContentsLength(12)
                    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                    combo.setAccessibleName(title+" wheel root")
                    point=QLineEdit()
                    point.setAccessibleName(title+" wheel anchor")
                    point.setToolTip("Local source coordinates. Recompile to use these anchors.")
                    body.addWidget(combo)
                    body.addWidget(point)
                    point.editingFinished.connect(self.preview)
                    self.wheels[corner]=(combo,point)
                self.orientation=QLineEdit()
                self.orientation.setAccessibleName("Source orientation")
                self.orientation.setToolTip("Rotation as a quaternion in x, y, z, w order. Changes affect fitting and compilation.")
                self.import_mode=QComboBox()
                for label_text,key in (("Automatic","auto"),("Compatibility with donor wheels","compatibility"),("Advanced manual","manual")):
                    self.import_mode.addItem(label_text,key)
                self.import_mode.setAccessibleName("Import recovery mode")
                self.import_mode.setToolTip("Compatibility mode switches to native wheels. Review the fit before rebuilding.")
                self.import_mode.activated.connect(self.change_import_mode)
                body=base
            elif tab=="Engine Sound":
                from engine_panel import EnginePanel
                self.engine_panel=EnginePanel(self,body)
            elif tab=="Handling":
                from handling_panel import HandlingPanel
                self.handling_panel=HandlingPanel(self,body,action)
            else:
                from donor_controls import select
                body.addWidget(label("Current donor","eyebrow"))
                self.donor_profile=label("")
                self.donor_profile.setTextFormat(Qt.PlainText)
                self.donor_profile.setAccessibleName("Current donor and validation")
                body.addWidget(self.donor_profile)
                action(body,"Recalculate fit",lambda:select(self,automatic=True))
                action(body,"Compare donors…",lambda:select(self)).setToolTip(
                    "Compare structure, seats, damage coverage and lighting. Inspect the fit in 3D before choosing a donor.")
                self.component_options=disclosure(body,"Optional donor parts")
                self.clean_components=action(self.component_options,"Auto Clean Donor Components",self.clean_donor)
                self.component_options.addWidget(label("Check the optional parts to include in a compiled vehicle."))
                self.attachments={}
                for part in (*ATTACHMENTS, PHOENIX_INDUCTION):
                    self.attachments[part]=QCheckBox("Phoenix blower assemblies" if part==PHOENIX_INDUCTION else part)
                    self.component_options.addWidget(self.attachments[part])
                advanced=disclosure(body,"Legacy panel profiles")
                self.template=donor_box()
                self.legacy_profiles=self.template.count()
                self.template.setAccessibleName("Legacy panel profile")
                self.template.activated.connect(self.choose_donor)
                advanced.addWidget(self.template)
                action(advanced,"Review donor and panels...",self.choose_donor)
                from startup_family import VEHICLE_CLASSES
                self.vehicleClass=QComboBox()
                self.vehicleClass.addItem("Inherit from template",None)
                for symbol in VEHICLE_CLASSES:
                    self.vehicleClass.addItem(symbol.replace("_"," ").title(),symbol)
                body.addWidget(label("Vehicle class (experimental)"))
                body.addWidget(self.vehicleClass)
                self.vehicleClass.setToolTip("The donor supplies the skeleton and attachment points. The class affects how the game groups this vehicle.")
                self.vehicleClass.setAccessibleName("Vehicle class")
            body.addStretch()
        for form in self.findChildren(QFormLayout):
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.complete_shell(col)
        if self.prefs.contains("vertical"):self.vertical.restoreState(self.prefs.value("vertical"))
        if self.prefs.contains("hierarchy"):self.project_split.restoreState(self.prefs.value("hierarchy"))
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh()
        from vehicle_runtime.app_release import VERSION
        self.say(f"Ready. Vehicle Forge {VERSION}. Exports contain source assets only.")

    def refresh(self):
        from vehicle_runtime.package_status import snapshot
        self.installed.clear()
        self.package_states={}
        label=note=""
        self.session_note=""
        try:
            self.packages=list(library.discover(runners.directory(self.runner_key)))
            self.package_states,note=snapshot(runners.directory(self.runner_key), self.packages)
            configured = (runners.directory(self.runner_key)/"multi-host.json").is_file()
            label = "No runner configured" if self.runner_key==runners.REFERENCE and not configured else runners.label(self.runner_key)
            self.session_note=("Offline · Set up a runner to install and play." if label=="No runner configured"
                               else label+" · "+note)
            self.library_error=""
        except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
            self.packages=[]
            self.library_error="Cannot verify installed library: "+str(exc)
            self.say(self.library_error,"error")
        available=not self.library_error and label!="No runner configured"
        if self.library_error:
            self.runner_target.setText("Check runner setup")
            self.session_action.setText("Can't read installed vehicles.")
        elif available:
            self.runner_target.setText(label.partition(" · ")[0])
            self.session_action.setText(note.replace(" · ","\n"))
        else:
            self.runner_target.setText("Select a runner to install and play.")
            self.session_action.setText("")
        self.runner_target.setToolTip(self.library_error or self.session_note)
        self.choose_target.setText("Change runner…" if available else "Choose runner…")
        removed = set(self.package_states)-{row["modelId"] for row in self.packages}
        self.package_summary.setText(("Rebuild to remove vehicles." if any("Pending removal" in self.package_states[m] for m in removed) else "Restart to remove vehicles.") if removed else
                                     "" if self.packages else "No vehicles installed." if not self.library_error else "")
        self.package_summary.setToolTip(self.library_error or "\n".join(
            model+"    "+self.package_states[model] for model in sorted(removed)))
        for row in self.packages:
            model=row["modelId"]
            self.installed.addItem(installed_item(row, self.package_states[model]))
        if self.stack.currentIndex()==1:self.landing.reload()
    def launch_game(self):
        if not self.runner_available():
            return
        if self.proc:
            QMessageBox.warning(self,"Launch Game","Wait for the current job to complete.")
            return
        try:
            # Launch uses installed packages. The editable document stays open.
            self.start_job("launch")
        except (OSError,ValueError,KeyError) as exc:
            QMessageBox.warning(self,"Launch Game",str(exc))

    def stage(self,launch):
        if not self.runner_available():
            return
        if self.proc:raise ValueError("Build already running")
        self.start_job("launch" if launch else "stage")
    def uninstall(self):
        if not self.runner_available():
            return
        if self.proc:raise ValueError("Build already running")
        item=self.installed.currentItem()
        if not item:return
        model = item.data(Qt.UserRole)
        if model and confirm_removal(self, item):
            self.start_job("remove", model)
    def choose(self,title,mask):
        return QFileDialog.getOpenFileName(self,title,str(project_directory()),mask)[0]
    def open_file(self):
        name=self.choose("Open project","Vehicle (*.vehicle *.vadd *.json)")
        if name:self.open(Path(name))
    def import_file(self):
        name=self.choose("Import vehicle","Vehicle geometry (*.glb *.gltf *.obj)")
        if name:
            from import_dialog import open_source
            open_source(self,Path(name))
    def open(self,path,*,confirmed=False,review=False,import_folder=None,fresh_import=False):
        if self.proc or getattr(self,"reading",False):
            self.statusBar().showMessage("Wait for the current task before changing projects.",4000)
            return False
        if self.p and not confirmed and not self.confirm_leave():return False
        self.engine_panel.cancel()
        if path.suffix.lower() == ".obj":
            from obj_geometry import import_obj
            return import_obj(self, path, review)
        from document_loader import read_document
        review=review or self.prefs.value("reviewImport",False,type=bool)
        from activity import read_task, CancelledError
        try:
            path,imported,p,src,doc,data,source_profile=read_task(
                self,"Reading geometry, materials and wheel anchors…",lambda:read_document(path,review=review))
        except CancelledError:
            self.statusBar().showMessage("Import cancelled",4000)
            return False
        except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
            self.activity.failed("Could not open "+path.name,exc,lambda:self.open(path))
            return False
        if source_profile:self.say("Applied local source profile by SHA-256")
        if doc.get("_skipped_guides"):
            self.say(f"Skipped {doc['_skipped_guides']} point/line primitives without surfaces.","warning")
        if imported and review:
            dialog=DonorDialog(self,p,doc,data,importing=True)
            if not dialog.exec():return False
            p=dialog.selection
        if (fresh_import or (imported and not review)) and not source_profile:
            from donor_controls import initial
            if correct_axes(doc,data,p["config"]):
                self.say("Corrected reversed direction from the measured wheel anchors.")
            p=initial(self,p,doc,data)
        cfg=p["config"]
        self.environment_panel.compare.setCurrentIndex(0)
        doc=self.material_editor.open(doc,p,src,data)
        rows=plan(doc,cfg["material_overrides"])
        self.source_profile=source_profile
        self.path=None if imported else path
        self.map_warning.hide()
        self._measured_source=None
        self.seats_panel.clear_document()
        self.wheel_panel.clear_document()
        self.view.set_source(src,doc,data,self.preview_warning)
        self.view.edit_config=cfg
        self.detail_comparison=None
        self.p,self.doc,self.data,self.view.rows=p,doc,data,rows
        self.native_occupant_pose=None
        missing=doc.get("extras",{}).get("missingTextures",[]) if isinstance(doc.get("extras"),dict) else []
        from gta5_surface import unresolved_maps
        missing=unresolved_maps(doc,missing)
        if missing:
            self.view.warn("Missing source maps: "+", ".join(map(str,missing))+". Restore shared dictionaries and reimport.")
        # Legacy projects omitted the default mode. Opening one is not an edit.
        cfg.setdefault("import_mode","auto")
        self.saved=None if imported or fresh_import else json.dumps(p,sort_keys=True)
        if correct_axes(doc,data,cfg):
            self.say("Corrected reversed direction from wheel labels and measured axle positions. Save to keep the correction.")
        self.wheel_panel.remember(cfg)
        self.load_donor()
        choice=p["fit"].get("vehicle_class")
        index=self.vehicleClass.findData(choice) if choice else 0
        if index<0:raise ValueError("Unknown native vehicle class")
        self.vehicleClass.setCurrentIndex(index)
        for k,f in self.fields.items():f.setText(p[k])
        self.begin_identity()
        self.source.setText(src.name)
        self.source.setToolTip(str(src))
        self.name.setText(display_name(p))
        self.name.setToolTip(display_name(p))
        self.material.clear()
        self.material.addItems([str(i)+"   "+row["name"] for i,row in enumerate(rows)])
        self.hierarchy(doc,rows)
        nodes=sorted({n["name"] for n in doc["nodes"] if n.get("name")})
        for key,(combo,pt) in self.wheels.items():
            w=cfg["wheels"].get(key,{})
            combo.clear()
            combo.addItems(["",*nodes])
            combo.setCurrentText(w.get("node",""))
            pt.setText(", ".join(map(str,w.get("point",[0,0,0]))))
        self.orientation.setText(", ".join(map(str,cfg["orientation"])))
        self.import_mode.setCurrentIndex(self.import_mode.findData(cfg.get("import_mode","auto")))
        self.wheel_source.setCurrentIndex(self.wheel_source.findData(wheel_choice(cfg)))
        self.lod.setCurrentIndex(0)
        self.overlay_preference=None
        self.navigate(0)
        self.context_guides(0)
        self.view.focus=None
        self.reset()
        self.preview()
        if rows:self.show_material(self.material_editor.default_material())
        self.remember()
        # Spin boxes represent integer coordinates as floats after the first sync.
        if self.saved and json.loads(self.saved)==self.p:
            self.saved=json.dumps(self.p,sort_keys=True)
        if imported:
            from document_loader import create_document
            try:
                self.path=create_document(self.p, folder=import_folder)
                self.saved=json.dumps(self.p,sort_keys=True)
                self.remember()
                self.activity.report("Created "+display_name(p))
            except (OSError,ValueError) as exc:
                self.activity.failed("Project opened but could not be saved",exc,self.save_file,"Save as…")
        self.say("Loaded "+src.name+"  /  "+str(len(rows))+" materials")
        self.import_snapshot=None
        self.import_health.setStyleSheet("")
        self.import_health.setProperty("diagnosticState",None)
        self.import_health.setText("")
        if imported or import_folder is not None:
            from import_dialog import collect
            self.sync()
            collect(self)
        return True
    def load_donor(self,*,clear=True):
        from donor_controls import caption
        from donor_profiles import FIXED_PROFILES
        p=self.p
        text=caption(p)
        self.donor_profile.setText(text)
        # Keep older panel workflows available without presenting them as
        # the full native inventory or silently selecting a different body.
        while self.template.count()>self.legacy_profiles:
            self.template.removeItem(self.legacy_profiles)
        if self.template.findData(p["template"])<0:
            self.template.addItem(p["template"]+"  (use Compare all donors)",p["template"])
            self.template.model().item(self.template.count()-1).setEnabled(False)
        cfg=p["config"]
        deviant=p["template"]=="deviant"
        self.template.setCurrentIndex(self.template.findData(p["template"]))
        phoenix = p["template"] == "phoenix"
        self.handling_panel.reload()
        self.engine_panel.refresh()
        self.clean_components.setEnabled(phoenix)
        self.apply_seats.setEnabled(p["template"] not in FIXED_PROFILES)
        self.occupant.setEnabled(not deviant)
        for key,box in self.attachments.items():
            box.setEnabled(phoenix)
            box.setChecked(key not in p["fit"].get("omit_visuals",[]))
        if clear:
            self.edits.clear()
            self.redos.clear()
        self.apply_seats.setChecked(cfg.get("apply_seat_anchors",p["template"] not in FIXED_PROFILES))
        from donor_profiles import LAYOUT_OPTIONS
        layout=p["fit"].get("occupant_layout")
        while self.occupant.count()>3:
            self.occupant.removeItem(3)
        for i in range(1,self.occupant.count()):
            value=self.occupant.itemData(i)
            self.occupant.model().item(i).setEnabled(value in LAYOUT_OPTIONS.get(p["template"],()))
        index=self.occupant.findData(layout) if isinstance(layout,str) else 0
        if index<0:
            self.occupant.addItem("Unavailable layout  "+layout,layout)
            index=self.occupant.count()-1
        self.occupant.setCurrentIndex(index)
        self.load_seats()
        self.brakes.setText("Brake scale: "+str(effective_fit(p).get("brake_scale","inherited")))

    def choose_drive(self,*,sound=False):
        if self.proc:
            raise ValueError("Wait for the current build to finish")
        self.sync()
        from drive_selection import DriveDialog
        dialog=DriveDialog(self,self.p,self.doc,self.data,sound=sound)
        try:
            if not dialog.exec() or dialog.selection==self.p:
                return
            selection=dialog.selection
        finally:
            dialog.deleteLater()
        if sound:
            settings,_=self.engine_panel.snapshot()
            self.engine_panel.apply(settings,selection["fit"].get("native_audio"))
            return
        self.handling_panel.apply(selection["fit"],getattr(dialog,"chosen",None))
        if self.handling_panel.recheck.isVisible():self.handling_panel.enter()
        self.say("Profile updated. Save and compile to apply the new selection.")

    def choose_donor(self,*_):
        if not self.p:
            self.template.setCurrentIndex(0)
            return
        initial=self.template.currentData()
        self.template.setCurrentIndex(self.template.findData(self.p["template"]))
        if self.proc:
            raise ValueError("Wait for the current build to finish")
        self.sync()
        dialog=DonorDialog(self,self.p,self.doc,self.data,initial=initial)
        if not dialog.exec() or dialog.selection==self.p:return
        from donor_controls import apply
        apply(self,dialog.selection)

    def sync(self):
        if not self.p:raise ValueError("Open or import a project first")
        if self.p["template"]!="deviant":
            layout=self.occupant.currentData()
            if layout is not None:self.p["fit"]["occupant_layout"]=layout
            else:self.p["fit"].pop("occupant_layout",None)
        # Handling writes explicit edits through the history stack. Leave
        # inherited values and saved precision alone when reading the form.
        choice=self.vehicleClass.currentData()
        if choice:self.p["fit"]["vehicle_class"]=choice
        else:self.p["fit"].pop("vehicle_class",None)
        self.p.update({k:v.text().strip() for k,v in self.fields.items()})
        cfg=self.p["config"]
        def coords(field,count):
            import math
            vals=[float(v) for v in field.text().split(",")]
            if len(vals)!=count or not all(map(math.isfinite,vals)):raise ValueError("Check component coordinates")
            return vals
        if self.p["template"]=="phoenix":
            omit=[k for k,v in self.attachments.items() if not v.isChecked()]
            if omit:self.p["fit"]["omit_visuals"]=omit
            else:self.p["fit"].pop("omit_visuals",None)
        from donor_profiles import FIXED_PROFILES
        # The compiler already defaults to automatic fitting for these profiles.
        # Merely inspecting an older project must not create an override.
        checked=self.apply_seats.isChecked()
        if self.p["template"] not in FIXED_PROFILES and checked!=cfg.get("apply_seat_anchors",True):
            if checked:
                # A legacy, previously disabled guide isn't a manual edit.
                for entry in cfg.get("seat_preview",{}).values():
                    if entry.get("confidence")=="Source seat joint":
                        entry["confidence"]="Automatic source joint"
            cfg["apply_seat_anchors"]=checked
        for side,field in self.seat_fields.items():
            if field.text().strip():
                x,y,z,yaw=coords(field,4)
                seat=cfg.setdefault("seat_preview",{}).setdefault(side,{})
                if seat.get("position") != [x,y,z]:
                    seat["confidence"]="Manual"
                seat.update(position=[x,y,z],yaw=yaw)
            else:cfg.get("seat_preview",{}).pop(side,None)
        if self.steering_field.text().strip():cfg["steering_target"]=coords(self.steering_field,3)
        else:cfg.pop("steering_target",None)
        if self.steering_normal_field.text().strip():cfg["steering_normal"]=coords(self.steering_normal_field,3)
        else:cfg.pop("steering_normal",None)
        cfg["orientation"]=coords(self.orientation,4)
        cfg["import_mode"]=self.import_mode.currentData()
        for k,(combo,pt) in self.wheels.items():
            cfg["wheels"].setdefault(k,{}).update(node=combo.currentText(),point=coords(pt,3))
        self.name.setText(display_name(self.p))
    def camera(self,i):
        if getattr(self.view,'cabin_camera',None):self.seats_panel.external()
        self.view.perspective=i==0
        self.view.pan[:]=0
        self.view.yaw,self.view.pitch=[(147,5),(180,0),(0,0),(90,0),(0,90),(-90,0)][i]
        self.view.request_frame()
        self.view.update()
    def filter_handling(self,query):
        for widget in self.profile_fields:
            widget.setVisible(query.casefold() in widget.text().casefold())

    def handling_preset(self,write):
        self.sync()
        choose=QFileDialog.getSaveFileName if write else QFileDialog.getOpenFileName
        path,_=choose(self,"Handling metadata preset",str(project_directory()),"Handling metadata (*.vhandling)")
        if not path:return
        base=dict(schema=1,template=self.p["template"],build="1.0.2.1")
        if write:
            save(Path(path),dict(base,privateHandlingInfo=self.private_info.isChecked(),handlingOverrides=self.p["fit"].get("handling_overrides",{})))
        else:
            preset=load(Path(path))
            values=preset.pop("handlingOverrides",{}) if isinstance(preset,dict) else {}
            if not isinstance(preset,dict) or type(preset.get("privateHandlingInfo")) is not bool or preset!=dict(base,privateHandlingInfo=preset["privateHandlingInfo"]):
                raise ValueError("Unsupported handling metadata preset")
            from handling_catalog import validate
            validate(values,preset["privateHandlingInfo"])
            changed={}
            if preset["privateHandlingInfo"]:changed["private_handling_info"]=True
            if values:changed["handling_overrides"]=values
            self.handling_panel.apply(changed)
        self.say(("Saved " if write else "Loaded ")+path)

    def inspect_handling(self):
        self.sync()
        from late_vehicle_package import directory,model,u,address,hash32
        from vehicle_runtime.library import check_build
        root=self.package_library()/self.p["model"]
        if not root.is_dir():raise ValueError("Install this project first")
        row=check_build(root)
        from native_preflight import check_handling
        if row["modelId"]!=self.p["model"]:raise ValueError("Installed model identity mismatch")
        check_handling(root,row["modelId"])
        private=row.get("privateHandlingInfo",False)
        mode="Custom profile" if private else "Donor profile"
        mode+="\nDrive    "+row.get("handlingProfile",row["donor"])
        mode+="\nSound    "+row.get("nativeAudio","default")
        from engine_sound.settings import request
        if "engineSound" in row:
            mode+="\nEngine synthesis requested"
        changed=False
        if (private!=self.private_info.isChecked() or row.get("handlingOverrides",{})!=self.p["fit"].get("handling_overrides",{})
                or row.get("nativeAudio")!=self.p["fit"].get("native_audio")
                or row.get("engineSound")!=request(self.p["model"],self.p["config"])
                or row.get("handlingProfile",row["donor"])!=self.p["fit"].get("handling_profile",self.p["template"])):
            changed=True
        data=(root/"startup.body").read_bytes()
        table=directory(data)
        at,_=model(data,table,row["modelId"])
        _,pos=address(u("Q",data,at+72),table,12)
        dep=hash32(row["modelId"]+"_handlinginfo" if row.get("privateHandlingInfo") else row["donor"]+"/handlinginfo")
        if dep not in struct.unpack_from("<3I",data,pos):raise ValueError("Handling dependency missing")
        self.handling.setText("Project changed. Rebuild to apply it." if changed else "Installed settings match this project.")
        self.handling_panel.technical.setText(
            f"{row['modelId']}\n{mode}\nDonor    {row['donor']}\nValues    {row.get('handlingOverrides',{})}"
            f"\nHandling ID    {u('I',data,at+172):08x}\nDependency    {dep:08x}\nClass    {data[at+568]}")

    def change_import_mode(self, *_):
        if self.p and self.import_mode.currentData()=="compatibility":
            self.wheel_source.setCurrentIndex(self.wheel_source.findData("native"))
            self.change_wheel_source()

    def change_wheel_source(self, *_):
        if not self.p:return
        self.sync()
        cfg=self.p["config"]
        before=json.loads(json.dumps((cfg,self.p["fit"])))
        mixed=self.wheel_source.currentData()=="mixed"
        mode="imported" if mixed else self.wheel_source.currentData()
        if mode=="imported":
            from activity import read_task, CancelledError
            from wheel_assembly import plan
            from donor_support import wheel_modes
            trial=dict(cfg,wheel_source=mode,retain_native_tyres=mixed)
            replacement=None
            try:
                if trial.get("anchor_only"):
                    missing=", ".join(k.upper() for k in trial["anchor_only"])
                    raise ValueError("Only hub positions were found at "+missing+
                        ". No complete rolling geometry or verified reusable source was found there.")
                read_task(self,"Checking imported wheels and brake clearance",lambda:plan(self.doc,self.data,trial))
                if wheel_choice(trial) not in wheel_modes(self.p["template"]):
                    if self.p.get("donorSelection",{}).get("mode")!="auto" or cfg.get("import_mode")=="manual":
                        raise ValueError("The selected donor does not support this wheel mode. Choose Compare donors.")
                    from donor_controls import initial
                    replacement=initial(self,dict(self.p,config=trial),self.doc,self.data)
                    if replacement.get("donorPending") or wheel_choice(trial) not in wheel_modes(replacement["template"]):
                        raise ValueError(replacement.get("donorPending") or "No verified alternative donor supports these wheels.")
            except (ValueError, KeyError, OSError, IndexError, CancelledError) as exc:
                self.wheel_source.setCurrentIndex(self.wheel_source.findData(wheel_choice(cfg)))
                message="Wheel selection cancelled." if isinstance(exc,CancelledError) else str(exc)
                self.wheel_note.setText(message)
                self.wheel_note.show()
                self.say(message,"warning")
                return
            if cfg.get("import_mode")=="compatibility":
                self.import_mode.setCurrentIndex(self.import_mode.findData("auto"))
            if replacement is not None:
                from donor_controls import apply
                apply(self,replacement)
                before=json.loads(json.dumps((cfg,self.p["fit"])))
        cfg["wheel_source"]=mode
        if mixed:cfg["retain_native_tyres"]=True
        else:cfg.pop("retain_native_tyres",None)
        self.brakes.setText("Brake scale: "+str(effective_fit(self.p).get("brake_scale","inherited")))
        self.preview()
        after=json.loads(json.dumps((cfg,self.p["fit"])))
        if before!=after:
            self.edits.append(("setup",before,after))
            self.redos.clear()

    def fit_brakes(self):
        if not self.p:return
        from donor_profiles import PINS
        if self.p["config"].get("wheel_source")!="native" or self.p["template"] not in PINS:
            raise ValueError("Use the native wheels of a supported template")
        self.p["fit"].pop("brake_scale",None)
        self.brakes.setText("Brake scale: inherited")
    def clean_donor(self):
        if not self.p or self.p["template"]!="phoenix":return
        for box in self.attachments.values():box.setChecked(False)
        self.say("Excluded optional donor drawables. Primary skeleton, mechanical profile and collision retained.")
    def load_seats(self):
        for k,f in self.seat_fields.items():
            s=self.p["config"].get("seat_preview",{}).get(k)
            f.setText(", ".join(map(str,[*s["position"],s["yaw"]])) if s else "")
        target=self.p["config"].get("steering_target")
        self.steering_field.setText(", ".join(map(str,target)) if target is not None else "")
        normal=self.p["config"].get("steering_normal")
        self.steering_normal_field.setText(", ".join(map(str,normal)) if normal is not None else "")
    def detect_steering_target(self):
        if not self.p:return
        from seat_group import steering_target
        self.sync()
        cfg=self.p["config"]
        candidate=dict(cfg);candidate.pop("steering_target",None)
        point=steering_target(self.doc,self.data,candidate)
        if point is None:
            self.say("No unique steering wheel detected. Enter the target XYZ manually.","warning")
            return
        self.steering_field.setText(", ".join(map(str,point)))
        self.preview()
    def reset_seats(self):
        if not self.p:return
        self.sync()
        before=json.loads(json.dumps((self.p["config"],self.p["fit"])))
        self.apply_seats.setChecked(True)
        self.p["config"].pop("seat_preview",None)
        self.p["config"].pop("steering_target",None)
        self.p["config"].pop("steering_normal",None)
        self.load_seats()
        self.preview()
        after=json.loads(json.dumps((self.p["config"],self.p["fit"])))
        if before!=after:
            self.edits.append(("setup",before,after))
            self.redos.clear()
    def configure_vehicle(self,mode,operations=None):
        if operations is None:operations={"wheels","seats","clean","brakes"}
        if not self.p:return
        from fit_scene import inspect_scene
        self.sync()
        cfg=self.p["config"]
        before=json.loads(json.dumps((cfg,self.p["fit"])))
        result=inspect_scene(self.doc,self.data,cfg)
        lo,hi=result["bounds"]
        self.say("Dimensions XYZ: "+", ".join(f"{h-l:.3f}" for l,h in zip(lo,hi)))
        if len(result["wheels"])==4:
            centers={k:w["center"] for k,w in result["wheels"].items()}
            wheelbase=sum(abs(centers[s+"f"][2]-centers[s+"r"][2]) for s in "lr")/2
            tracks=[abs(centers["l"+s][0]-centers["r"+s][0]) for s in "fr"]
            self.say(f"Wheelbase {wheelbase:.3f} • tracks F {tracks[0]:.3f} / R {tracks[1]:.3f} • source units")
        warnings=[]
        if mode=="wheels" or (mode=="all" and "wheels" in operations):
            wheels=result["wheels"]
            named=all(wheel_corner(v["node"])==k for k,v in wheels.items())
            reverse=reversed_axles(wheels) or (not named and len(wheels)==4 and result["backwards"])
            if reverse:
                candidate=json.loads(json.dumps(cfg))
                candidate["wheels"]=wheels
                turn_vehicle(candidate)
                fitted=inspect_scene(self.doc,self.data,candidate)
                wheels=fitted["wheels"]
                self.say("Wheel positions and labels indicate a reversed vehicle. Proposed rotation: 180 degrees.")
            if len(wheels)==4:
                summary="\n".join(f"{k}: {v['node']}   R {v['radius']:.3f}   W {v['width']:.3f}" for k,v in wheels.items())
                if reverse:summary="Rotate vehicle 180 degrees to match the front axle?\n"+summary
                self.say(summary)
                if self.wheel_panel.confirm_fit(wheels,reverse,summary):
                    if reverse:
                        result=fitted
                        cfg["orientation"]=candidate["orientation"]
                        self.orientation.setText(", ".join(map(str,cfg["orientation"])))
                        if "seat_preview" in candidate:
                            cfg["seat_preview"]=candidate["seat_preview"]
                            self.load_seats()
                    for k,v in wheels.items():
                        combo,pt=self.wheels[k]
                        combo.setCurrentText(v["node"])
                        pt.setText(", ".join(map(str,v["point"])))
                    cfg["wheel_measurements"]=wheels
                    cfg["anchor_only"]=[k for k,w in wheels.items() if w.get("anchor_only")]
                    cfg["ground_planes"]=result["ground_planes"]
                    cfg["recovery_method"]=result["method"]
                    if "wheel_meshes" in cfg or len({w["node"] for w in wheels.values()})<4:
                        cfg["wheel_meshes"]=result["wheel_meshes"]
            else:
                warnings.append((Page.WHEELS,"Check wheel positions. Existing positions kept."))
                self.say("Wheel geometry ambiguous. Existing anchors retained. Check orientation and assign four roots.","warning")
        if mode in ("seats","left","right","detected") or (mode=="all" and "seats" in operations):
            if not result["seats"]:
                warnings.append((Page.INTERIOR,"Check the seat positions."))
                self.say("No reliable seat segmentation. Place preview markers manually.","warning")
            else:
                seats=cfg.setdefault("seat_preview",{})
                for k,s in result["seats"].items():
                    if mode in ("left","right") and k!=mode:continue
                    if k not in seats or mode in ("left","right","detected"):seats[k]=s
                    self.say(k+" seat: low confidence. Review before enabling seat base compilation.")
                self.load_seats()
        if mode=="all":
            if "lights" in operations:
                from vehicle_lighting import summary
                from lamp_preview import editable_lamps
                self.say(summary(editable_lamps(self)))
            if "clean" in operations:self.clean_donor()
            if "brakes" in operations and cfg.get("wheel_source")=="native":self.fit_brakes()
            self.say(self.p["template"].title()+" 1.0.2.1 • inherited skeleton, handling, collision, suspension and selected wheels. Three LODs generated at compile time.")
        self.sync()
        self.lod.setCurrentIndex(0)
        self.guides.setChecked(True)
        self.preview()
        after=json.loads(json.dumps((cfg,self.p["fit"])))
        if before!=after:
            self.edits.append(("setup",before,after))
            self.redos.clear()
        if mode=="all":self.check()
        if warnings:
            target,hint=warnings[0]
            self.activity.report(hint,details="\n".join(note for _,note in warnings),
                    action="Review",recovery=lambda:self.navigate(target))
        return warnings
    def restore_setup(self,state):
        cfg,fit=json.loads(json.dumps(state))
        self.orientation.setText(", ".join(map(str,cfg["orientation"])))
        self.import_mode.setCurrentIndex(self.import_mode.findData(cfg.get("import_mode","auto")))
        self.wheel_source.setCurrentIndex(self.wheel_source.findData(wheel_choice(cfg)))
        for key in ("orientation","wheels","seat_preview","steering_target","steering_normal","wheel_measurements","wheel_meshes","anchor_only","uniform_fit","ground_planes","recovery_method","wheel_source","retain_native_tyres","import_mode","articulation","cabin","apply_seat_anchors"):
            if key in cfg:self.p["config"][key]=cfg[key]
            else:self.p["config"].pop(key,None)
        self.apply_seats.setChecked(cfg.get("apply_seat_anchors",self.apply_seats.isEnabled()))
        for key in ("omit_visuals","brake_scale","orient_right_wheels"):
            if key in fit:self.p["fit"][key]=fit[key]
            else:self.p["fit"].pop(key,None)
        for k,(combo,pt) in self.wheels.items():
            w=cfg["wheels"].get(k,{})
            combo.setCurrentText(w.get("node",""))
            pt.setText(", ".join(map(str,w.get("point",[0,0,0]))))
        for k,box in self.attachments.items():box.setChecked(k not in fit.get("omit_visuals",[]))
        self.brakes.setText("Brake scale: "+str(effective_fit(self.p).get("brake_scale","inherited")))
        self.load_seats()
        self.preview()
    def preview_warning(self,message,level):
        self.say(message,level)
        self.map_warning.setToolTip(message)
        self.map_warning.show()

    def texture_log(self):
        self.console.setCurrentIndex(0)
        self.console.show()

    def selection_controls(self):
        layout=QHBoxLayout()
        from editor_widgets import IconChoice
        self.selection_style=combo=IconChoice("select","Selection Style")
        layout.addWidget(combo)
        for key,name,tip in (
            ("wireframe","Wireframe Overlay (Default)","Show mesh edges over the original materials."),
            ("outline","Outline Only","Trace the visible silhouette without triangle edges."),
            ("solid","Solid Highlight","Tint selected surfaces with the classic highlight."),
        ):
            combo.addItem(name,key)
            combo.setItemData(combo.count()-1,tip,Qt.ToolTipRole)

        def apply_style(index):
            self.view.selection_style=combo.itemData(index)
            combo.setToolTip(combo.itemData(index,Qt.ToolTipRole))
            self.prefs.setValue("selectionStyle",self.view.selection_style)
            self.view.update()

        combo.setCurrentIndex(max(0,combo.findData(self.prefs.value("selectionStyle","wireframe"))))
        self.view.selection_style=combo.currentData()
        combo.setToolTip(combo.currentData(Qt.ToolTipRole))
        combo.currentIndexChanged.connect(apply_style)
        return layout

    def display_mode(self,index):
        self.view.shading_mode=index
        self.view.wire=index==2
        self.wire_box.setChecked(index==2)
        self.emissive.setEnabled(index==0)
        self.view.update()

    def toggle_emission(self,on):
        self.view.emissive=on
        self.view.update()

    def reset(self):
        if getattr(self.view,'cabin_camera',None):self.seats_panel.external()
        self.tree.clearSelection()
        self.view.focus=None
        self.view.pan[:]=0
        self.view.reset()
        from studio_settings import apply_camera
        apply_camera(self)
    def preview(self,*_,sync=True):
        if sync:
            self.sync()
        cfg=self.p["config"]
        donor=cfg.get("wheel_source","native")=="native"
        source=self.lod.currentIndex()==0
        # The source view shows the original model. Fitted views keep native exclusions.
        proxy=donor and source
        self.wheel_note.setText(("Showing imported wheels in the source view." if proxy else
                                 "Donor wheels appear in game.") if donor else
                                "The fitted view uses donor tyre sizes." if cfg.get("retain_native_tyres") else "")
        self.wheel_note.setVisible(bool(self.wheel_note.text()))
        preview_config=view_config(cfg,self.lod.currentIndex())
        try:
            tier=self.lod.currentIndex()
            keys,bounds=[],[]
            comparison=self.current_comparison()
            def prepare():
                return scene(self.doc,self.data,preview_config,tier,keys=keys,frame=bounds,comparison=comparison,
                             source_doc=self.material_editor.original, rows=self.view.rows)
            if tier and not self.proc and not getattr(self,"reading",False):
                from activity import read_task, CancelledError
                try:
                    parts,dims=read_task(self,"Preparing fitted geometry…",prepare)
                except CancelledError:
                    self.lod.setCurrentIndex(0)
                    return self.preview()
            else:
                parts,dims=prepare()
            self.view.part_keys,self.view.source_bounds=keys,bounds
        except (OSError,ValueError) as exc:
            if source:
                raise
            self.lod.setCurrentIndex(0)
            self.preview()
            self.activity.report("Fitted preview unavailable. Showing the source model.",
                                 details=str(exc),error=True,recovery=self.runner_dialog,
                                 action="Runner setup")
            return
        if comparison and parts.fitted!=getattr(self.view.parts,"fitted",False):
            from viewport import matching_orbit
            self.view.yaw,self.view.pitch=matching_orbit(
                self.view.yaw,self.view.pitch,cfg["orientation"],fitted=parts.fitted)
        if self.panel_preview.pose is not None:
            self.panel_preview.clear()
        self.chrome.note.clear_source()
        self.view.clear_cabin()
        self.view.parts=parts
        self.wheel_panel.available()
        if self.lighting.simulator.enabled:self.lighting.simulator.refresh()
        self.view.lines=[]
        self.view.targets={}
        self.view.planes=[]
        if getattr(self.view,"lighting",None):
            self.lighting.refresh()
        elif self.guides.isChecked() and self.lod.currentIndex()==0:
            import anchor_editor
            anchor_editor.update(self,True)
        self.view.update()
        from studio_settings import dimension_text
        size_text=dimension_text(self,dims,fitted=parts.fitted)
        triangles=sum(len(x[-1]) for x in parts)//3
        detail=f"Size    {size_text}\nTriangles    {triangles:,}\nSections    {len(parts):,}"
        if proxy:detail+="\nDonor wheels appear in game."
        elif not source:detail+="\nFitted view"
        if parts.wheel_instances:
            detail+=f"\nReused wheel sections    {len(parts.wheel_instances)}"
        self.stats.setText(f"{triangles:,} triangles")
        self.stats.setToolTip(detail)
        from part_inspectors import wheel_summary
        self.wheel_measurements.set_rows(wheel_summary(cfg,parts))
        self.lod_info.setText(detail)
        self.refresh_comparison(comparison,tier)
        self.resources.setPlainText("\n".join([self.p["source"],detail,
            "Native template: "+self.p["template"],"Preview primitives by source mesh:",
            *[str(i)+"  "+str(m.get("name","unnamed"))+"  /  "+str(len(m["primitives"])) for i,m in enumerate(self.doc["meshes"])]]))
    def inspect(self,item,*_):
        if not item:return
        key=item.data(0,Qt.UserRole)
        if key and key[0]=="anchor":
            self.navigate(4 if len(key[1])>2 else 5)
            self.lod.setCurrentIndex(0)
            self.guides.setChecked(True)
            self.preview()
            self.view.pick(key[1])
            self.view.setFocus()
            if key[1] not in self.view.targets:self.say("No position yet. Detect or enter this anchor first.")
        elif key and key[0]=="material":
            self.navigate(2)
            self.show_material(key[1])
        elif key and key[0]=="optional":self.navigate(Page.DONOR)
        elif key and key[0]=="profile":self.navigate(key[1])
        elif key and key[0]=="lod":
            self.navigate(8)
            self.set_lod(key[1])
        elif key:
            mesh=self.doc["meshes"][key[1]]
            self.say(mesh.get("name","Mesh")+"   /   Material slots "+str([p.get("material") for p in mesh["primitives"]]))
        self.view.update()
    def select_material(self,i):
        # Only an explicit choice highlights geometry. Loading row zero does not.
        from PySide6.QtCore import QItemSelectionModel
        if self.material_items[i].isHidden():self.search.clear()
        self.tree.setCurrentItem(self.material_items[i],0,QItemSelectionModel.ClearAndSelect)
        self.show_material(i)
        self.select_geometry()

    def show_material(self,i):
        self.material.setCurrentIndex(i)
        self.material_editor.show(i)

    def apply_role(self,*_):
        self.material_editor.apply_role()

    def save_file(self,copy=False):
        self.sync()
        from donor_profiles import FIXED_PROFILES, occupant_profile
        occupant_profile(self.p["template"],self.p["fit"].get("occupant_layout"))
        if self.p["template"] in FIXED_PROFILES:
            from handling_catalog import validate
            fit=self.p["fit"]
            validate(fit.get("handling_overrides",{}),fit.get("private_handling_info",False),
                     donor=fit.get("handling_profile",self.p["template"]))
        if not self.path or copy or workspace_paths.inactive_project(HOME, self.path):
            path=QFileDialog.getSaveFileName(self,"Save project",str(project_directory()),"Vehicle (*.vehicle)")[0]
            if not path:return
            if copy and Path(path)==self.path:raise ValueError("Select a different file for the duplicate")
            if workspace_paths.inactive_project(HOME, Path(path)):
                raise ValueError("Choose a path in the current workspace or open the other workspace first.")
            self.path=Path(path)
            if copy:
                self.fields["model"].setText(self.p["model"]+"_copy")
                self.sync()
        save(self.path,self.p)
        self.saved=json.dumps(self.p,sort_keys=True)
        self.remember()
        self.say("Saved "+str(self.path))
        self.statusBar().showMessage("Saved "+self.path.name,3500)
        if self.view.isValid() and self.view.isVisible():
            from studio_library import thumbnail
            image=thumbnail(self.path)
            try:
                workspace_paths.root(HOME)
                image.parent.mkdir(exist_ok=True)
                preview=self.view.grabFramebuffer().scaled(240,150,Qt.KeepAspectRatio,Qt.SmoothTransformation)
                if not preview.save(str(image)):
                    self.say("Could not save local preview.","warning")
            except (ValueError,OSError) as exc:
                self.say("Local preview: "+str(exc),"warning")
    def check(self):
        self.sync()
        checked,rows,notes=preflight(self.p,source_only=True)
        if notes:
            self.restore_setup((checked["config"],checked["fit"]))
            self.sync()
            for note in notes:self.say(note)
        self.clean_state=json.dumps(self.p,sort_keys=True)
        self.validation="Validated"
        self.update_status()
        self.validation_log.setPlainText("Project inputs passed validation. Native checks require prepared resources.")
        self.say("Validated identity, material inputs and wheel roots. "+str(sum(bool(r["notes"]) for r in rows))+" material notices.")
    def export_file(self):
        self.check()
        if QMessageBox.question(self,"Source distribution","Confirm you have permission to share the source geometry and images.")!=QMessageBox.Yes:return
        name=QFileDialog.getSaveFileName(self,"Export source package",str(workspace_paths.location(HOME)/(self.p["model"]+".vadd")),"Add-on (*.vadd)")[0]
        if name:export(self.p,Path(name));self.say("Exported "+name)
    def confirm_leave(self):
        try:
            self.sync()
            if json.dumps(self.p,sort_keys=True)==self.saved:return True
        except ValueError:pass
        return QMessageBox.question(self,"Unsaved project","Discard unsaved changes?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
    def closeEvent(self,event):
        if getattr(self,"maintenance_busy",False):
            event.ignore()
            return
        if self.landing.system and self.landing.system.job:
            event.ignore()
            self.activity.report("Wait for System to finish before closing Studio.")
            return
        self.prefs.setValue("split",self.split.saveState())
        self.prefs.setValue("vertical",self.vertical.saveState())
        self.prefs.setValue("hierarchy",self.project_split.saveState())
        self.prefs.setValue("geometry",self.saveGeometry())
        if self.proc or getattr(self,"reading",False):
            event.ignore()
            self.say("Wait for the current build to finish.")
        elif self.p and not self.confirm_leave():event.ignore()
        else:
            self.engine_panel.cancel()
            if self.environment_panel.save_timer.isActive():self.environment_panel.save()
            self.view.cleanup()
            if self.landing.preview:self.landing.preview.cleanup()
            if getattr(self,"clear_preferences_on_exit",False):
                self.prefs.clear()
                self.prefs.sync()

if __name__=="__main__":
    if not _verify_offline:
        from qt_appdata import migrate_shader_cache
        migrate_shader_cache(HOME)
    ui=Studio()
    if _verify_offline:
        from PySide6.QtCore import Qt
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        ui.show()
        example=Path(getattr(sys,"_MEIPASS",ROOT))/"examples/kiri86/kiri86.vehicle"
        ui.open(example)
        ui.check()
        for page in (0,2,3,7,9,11):
            ui.navigate(page)
            app.processEvents()
        ready=(ui.p["model"]=="kiri_86_low_poly_model" and ui.validation=="Validated"
               and ui.lighting.tree_items and ui.tabs.tabText(ui.tabs.currentIndex())=="Lighting"
               and ui.view.isValid() and not ui.view.grabFramebuffer().isNull())
        ui.hide()
        ui.prefs.sync()
        sys.exit(0 if ready else 2)
    def error(kind,value,tb):
        import traceback
        traceback.print_exception(kind,value,tb)
        ui.validation_log.appendPlainText(str(value))
        ui.activity.failed("Could not complete the operation",value)
        try:
            with (workspace_paths.root(HOME)/"error.log").open("a",encoding="utf8") as f:
                traceback.print_exception(kind,value,tb,file=f)
        except (ValueError, OSError):
            pass  # The console still records errors when storage is disconnected.
    sys.excepthook=error
    from studio_settings import apply_application, restore_startup
    apply_application(ui)
    ui.show()
    from application_panel import startup as app_startup
    import os
    probing = "VF_UPDATE_PROBE" in os.environ
    QTimer.singleShot(0,lambda:app_startup(ui))
    if probing:
        pass  # The new instance waits for activation before taking user input.
    elif sys.argv[1:]==["--launch-active"]:
        QTimer.singleShot(100,ui.launch_game)
    elif len(sys.argv)>1:QTimer.singleShot(100,lambda:ui.open(Path(sys.argv[1])))
    elif getattr(ui,"prefs_invalid",False):
        ui.activity.report("Selected runner unavailable. Choose a saved installation or reconnect the drive.",
                           error=True,recovery=ui.runner_dialog,action="Runner setup")
    elif not ui.prefs.value("setupCompleted",False,type=bool):
        QTimer.singleShot(100, lambda: first_run(ui))
    else:
        QTimer.singleShot(100,lambda:restore_startup(ui))
    sys.exit(app.exec())
