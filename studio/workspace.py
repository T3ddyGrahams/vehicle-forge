"""Qt workspace layout, view management and project recovery."""
import json, os, time, sys
from pathlib import Path
from PySide6.QtWidgets import *
from PySide6.QtGui import QAction,QColor,QIcon,QPixmap,QPainter,QFont,QKeySequence,QShortcut
from PySide6.QtCore import QPoint,Qt,QSize,QTimer,QSettings,QSignalBlocker
from project import HOME, workspace_paths, package_storage, load, save, model_hash, read_geometry_source
from vehicle_runtime import library, platform_support, runners
from vehicle_runtime.platform_support import open_path
from runner_status import format_status, unavailable_status

from project_sections import BY_PAGE, Page, PARENT, ROW, SECTIONS
from project_rail import CompactRail, InspectorTabs, SceneTree, rail, picker
from editor_widgets import Caption, InfoRows, TaskHint, tool, divider
from editor_help import show_help, tip

from design import COLORS, THEME, icon, disclosure, ICON, S, M, L, XL

GLYPHS = tuple(section.glyph for section in SECTIONS)


class WorkspacePages(QStackedWidget):
    """The hidden library must not reserve space on a compact editing screen."""

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current else super().minimumSizeHint()


def installed_item(package, state):
    identity = package["identity"]
    name = library.display_name(identity)
    item = QListWidgetItem(f"{name}    v{identity['version']}\n{state.split(' / ')[-1]}")
    # Package ownership must never depend on localized text or the displayed name.
    item.setData(Qt.UserRole, package["modelId"])
    item.setData(Qt.UserRole + 1, name)
    item.setToolTip(package["modelId"]+"\n"+state.replace(" / ","\n"))
    return item


def confirm_removal(ui, item):
    dialog = QMessageBox(ui)
    dialog.setWindowTitle("Remove vehicle")
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(f"Remove {item.data(Qt.UserRole + 1)} from installed vehicles?")
    dialog.setInformativeText("Your editable project will stay on this computer.\n\n"
                              f"Model ID   {item.data(Qt.UserRole)}")
    remove = dialog.addButton("Remove vehicle", QMessageBox.DestructiveRole)
    cancel = dialog.addButton(QMessageBox.Cancel)
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    dialog.exec()
    return dialog.clickedButton() is remove


def saved_runner_labels(selected):
    # The offline library always has a reference slot, even on a clean PC.
    return [runners.label(key)+("  ·  Selected" if key==selected else "")
            for key in runners.profiles()
            if key!=runners.REFERENCE or (runners.directory(key)/"multi-host.json").is_file()]


def text(s):
    out=QLabel(s)
    out.setWordWrap(True)
    out.setTextFormat(Qt.PlainText)
    out.setObjectName("muted")
    return out

def button(layout,title,func,primary=False):
    b=QPushButton(title)
    if primary:b.setObjectName("primary")
    b.clicked.connect(lambda:func())
    layout.addWidget(b)
    return b

def workspace_choice(parent, target, existing):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Change workspace")
    dialog.setObjectName("workspaceConfirmation")
    dialog.resize(480, 200)
    layout = QVBoxLayout(dialog)
    layout.setSpacing(12)
    path = text(str(target))
    path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(path)
    options = []
    def option(mode, title, explanation):
        control = button(layout, title, lambda: dialog.done(options.index(mode)+1), not options)
        control.setObjectName("workspace_"+mode)
        control.setAutoDefault(False)
        options.append(mode)
        layout.addWidget(text(explanation))
    if existing:
        option("open", "Open existing workspace",
               "Reuse the files here without copying. Studio backs up any path metadata it updates.")
    else:
        option("move", "Move existing workspace…",
               "Verify and activate the new copy, then review what can be removed. Removal requires confirmation.")
        option("copy", "Copy and keep originals",
               "Verify the copy and switch to it. Leave all previous files in place.")
        option("create", "Use an empty workspace",
               "Start empty here. Your current workspace stays available.")
    cancel = button(layout, "Cancel", dialog.reject)
    cancel.setDefault(True)
    cancel.setFocus()
    result = dialog.exec()
    return options[result-1] if result else None


class Workspace:
    def shell(self,root,col):
        self.prefs=(QSettings(str(HOME/"verify.ini"), QSettings.IniFormat)
                    if getattr(self,"_test_settings",False) else QSettings("VehicleForge","VehicleForge"))
        self.setWindowIcon(QIcon(str(Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))/"assets/branding/app.ico")))
        col.setContentsMargins(0,0,0,0)
        self.stack=WorkspacePages()
        self.stack.currentChanged.connect(lambda _: self.stack.updateGeometry())
        container=QWidget()
        outer=QVBoxLayout(container)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(0)
        # Extremely small work areas can still reach every control, including
        # the optional console and the library, without resizing off-screen.
        scroll=QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.stack)
        outer.addWidget(scroll,1)
        self.setCentralWidget(container)
        self.stack.addWidget(root)
        self.welcome=QWidget()
        self.stack.addWidget(self.welcome)
        self.stack.setCurrentIndex(1)
        self.packages=[]
        self.setAcceptDrops(True)
        self.stack.currentChanged.connect(lambda index:self.tools.setVisible(index==0))
        self.menus={s:self.menuBar().addMenu(s) for s in ("File","Edit","View","Vehicle","Tools","Build","Help")}
        self.masthead=brand=QWidget(self.menuBar())
        brand.setObjectName("masthead")
        row=QHBoxLayout(brand)
        row.setContentsMargins(6,0,16,0)
        self.brand_label=brand_button=QToolButton()
        brand_button.setIcon(self.windowIcon())
        brand_button.setIconSize(QSize(26,26))
        brand_button.setMenu(self.forge_menu)
        brand_button.setText("Vehicle Forge Studio")
        brand_button.setObjectName("brandMenu")
        brand_button.setAccessibleName("Vehicle Forge Studio setup and support")
        brand_button.setToolTip("Setup, support and game resources")
        brand_button.setPopupMode(QToolButton.InstantPopup)
        brand_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        row.addWidget(brand_button)
        self.menuBar().setCornerWidget(brand,Qt.TopLeftCorner)
        self.tools=self.addToolBar("Vehicle tools")
        self.tools.setMovable(False)
        self.tools.setIconSize(QSize(ICON,ICON))
        self.tools.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.requires=[]
        def cmd(menu,name,fn,code=None,key=None,project=True,short=None):
            a=QAction(icon(code) if code else QIcon(),name,self)
            a.triggered.connect(lambda:fn())
            if key:a.setShortcut(QKeySequence(key))
            a.setToolTip(name+("   "+key if key else ""))
            self.menus[menu].addAction(a)
            if code:
                self.tools.addAction(a)
                w=self.tools.widgetForAction(a)
                w.setAccessibleName(name)
                if short:a.setIconText(short)
                else:w.setToolButtonStyle(Qt.ToolButtonIconOnly)
            if project:self.requires.append(a)
            return a
        cmd("File","Welcome",self.home,"home",project=False)
        cmd("File","Installed vehicles",lambda:(self.home(),self.landing.show_installed()),project=False)
        cmd("File","New vehicle",self.wizard,None,"Ctrl+N",False)
        from import_dialog import auto_import, diagnostics
        add_vehicle=cmd("File","Import vehicle",lambda:auto_import(self),"import","Ctrl+Shift+I",False,"Import")
        imp=self.tools.widgetForAction(add_vehicle)
        fmt=QMenu(imp)
        fmt.addAction(cmd("File","Import GLB / glTF",self.import_file,None,"Ctrl+I",False))
        from gta5_import import import_vehicle
        fmt.addAction(cmd("File","Import GTA V Vehicle",lambda:import_vehicle(self),project=False))
        imp.setPopupMode(QToolButton.MenuButtonPopup)
        imp.setMenu(fmt)
        cmd("File","Open project",self.open_file,"open","Ctrl+O",False)
        cmd("File","Save project",self.save_file,"save","Ctrl+S",short="Save")
        cmd("File","Refresh GTA V textures as a copy",lambda:import_vehicle(self,refresh=True))
        cmd("Vehicle","Import diagnostics",lambda:diagnostics(self),None,"Ctrl+Shift+D",True)
        cmd("File","Duplicate project",lambda:self.save_file(True))
        cmd("File","Export source package",self.export_file)
        self.tools.addSeparator()
        self.undo_action=cmd("Edit","Undo edit",lambda:self.edit_history(False),"undo")
        self.redo_action=cmd("Edit","Redo edit",lambda:self.edit_history(True),"redo")
        self.undo_action.setShortcut(QKeySequence.Undo)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"),QKeySequence("Ctrl+Shift+Z")])
        self.name=Caption("New vehicle","head",True)
        self.name.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
        self.name.setMinimumWidth(0)
        self.tools.addWidget(self.name)
        cmd("Edit","Preferences",self.settings_dialog,"settings","Ctrl+,",False)
        self.tools.addSeparator()
        cmd("Vehicle","Auto Configure Vehicle",self.auto_dialog,None)
        cmd("Vehicle","Lighting...",lambda:self.navigate(Page.LIGHTING))
        cmd("Vehicle","Engine sound...",lambda:self.navigate(Page.ENGINE))
        cmd("Vehicle","Inspect handling",lambda:self.navigate(Page.HANDLING))
        cmd("Tools","Validate project",self.validate_async,None,"F7")
        cmd("Tools","Open build directory",self.open_builds,project=False)
        cmd("View","Viewport only",self.full_view,None,"F11")
        cmd("View","Hierarchy",self.show_hierarchy,None,"Ctrl+Alt+H")
        cmd("View","Reset layout",self.restore_layout)
        cmd("View","Output panel",self.toggle_console,None,"Ctrl+J")
        from application_panel import about, updates, QDesktopServices, QUrl, REPO
        from support_report import preview
        cmd("Help","Check for Updates",lambda: updates(self),project=False)
        cmd("Help","Export Diagnostic Report",lambda: preview(self),project=False)
        cmd("Help","Report a Bug",lambda: QDesktopServices.openUrl(QUrl(REPO+"/issues/new/choose")),project=False)
        cmd("Help","About Vehicle Forge",lambda: about(self),project=False)
        cmd("Help","Quick Start Guide",self.guide,project=False)
        cmd("Help","Editor help",lambda:show_help(self),None,"F1",False)
        if platform_support.IS_WINDOWS:
            from runtime_terms import review_terms
            cmd("Help","Microsoft runtime terms",lambda:review_terms(self),project=False)
        cmd("Help","GTA V import guide",self.import_guide,project=False)
        self.profile_button=QToolButton()
        self.profile_button.setIcon(icon("profile"))
        self.profile_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.profile_button.setAccessibleName("Change runner")
        self.profile_button.clicked.connect(lambda:self.runner_dialog())
        self.profile_button.setToolTip("Change runner")
        cmd("Tools","Runner setup…",self.runner_dialog,project=False)
        cmd("Build","Install a saved build…",self.install_build,project=False)
        cmd("Build","Restore previous vehicle…",lambda:self.install_build(history=True),project=False)
        cmd("Build","Check game startup",lambda:self.stage(False),project=False)
        cmd("Build","Compile vehicle",lambda:self.build(False),"build","F8")
        add=cmd("Build","Compile and install",lambda:self.build(True),"cube","Ctrl+F8",short="Compile && Install")
        self.install_action=add
        self.tools.widgetForAction(add).setObjectName("install")
        add.setIcon(icon("cube",COLORS["dark"]))
        launch=cmd("Build","Launch Game",self.launch_game,"play",project=False,short="Launch Game")
        self.tools.widgetForAction(launch).setObjectName("launch")
        for a in self.requires:a.setEnabled(False)
        self.split=QSplitter()
        self.vertical=QSplitter(Qt.Vertical)
        self.vertical.addWidget(self.split)
        self.vertical.setCollapsible(0,False)
        self.editor_row=QHBoxLayout()
        self.editor_row.setSpacing(0)
        self.editor_row.addWidget(self.vertical,1)
        col.addLayout(self.editor_row,1)
        self.left=QWidget()
        self.split.addWidget(self.left)
        l=QVBoxLayout(self.left)
        l.setContentsMargins(5,2,5,4)
        l.setSpacing(2)
        self.workspace_title=QLabel("Workspace")
        self.workspace_title.setObjectName("panelTitle")
        self.workspace_title.setContentsMargins(9,4,0,4)
        l.addWidget(self.workspace_title)
        self.nav=rail()
        self.active_section=None
        self.deep_links={}
        self.project_split=QSplitter(Qt.Vertical)
        self.project_split.setChildrenCollapsible(False)
        l.addWidget(self.project_split)
        self.project_split.addWidget(self.nav)
        self.nav.setMaximumHeight(len(SECTIONS)*34+2)
        hierarchy=QWidget()
        self.project_split.addWidget(hierarchy)
        l=QVBoxLayout(hierarchy)
        l.setContentsMargins(0,5,0,0)
        l.setSpacing(4)
        self.scene_title=section=QLabel("Scene")
        section.setContentsMargins(9,0,0,0)
        section.setObjectName("panelTitle")
        title_row=QHBoxLayout()
        title_row.addWidget(section, 1)
        l.addLayout(title_row)
        self.search=QLineEdit()
        self.search.setPlaceholderText("Search scene…")
        self.search.setAccessibleName("Filter meshes and materials")
        self.search.addAction(icon("search",COLORS["muted"]), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_tree)
        l.addWidget(self.search)
        self.tree=SceneTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setToolTip("Select meshes or materials. Ctrl-click to toggle, Shift-click for a range.")
        self.tree.itemSelectionChanged.connect(self.select_geometry)
        self.tree.currentItemChanged.connect(self.inspect)
        self.tree.itemChanged.connect(self.visibility)
        l.addWidget(self.tree,2)
        from selection_menu import attach
        attach(self, title_row)
        self.project_split.setSizes([440,304])
        self.installed=QListWidget()
        self.installed.setMaximumHeight(180)
        self.installed.currentItemChanged.connect(self.package_details)
        self.panel_map={}
        self.page_widgets={}
        self.clean_state=""
        self.validation="Unchecked"
        self.last_job=""
        return self.split

    def edit_history(self,redo):
        if self.active_section==Page.LIGHTING:
            self.lighting.history(redo)
        elif self.active_section==Page.OVERVIEW and getattr(self,"identity_redo" if redo else "identity_undo",None):
            self.identity_history(redo)
        else:
            self.view.history(redo)

    def init_inspector(self):
        self.inspector=QWidget()
        layout=QVBoxLayout(self.inspector)
        layout.setContentsMargins(1,1,1,0)
        layout.setSpacing(3)
        self.panel_heading=QFrame()
        self.panel_heading.setObjectName("panelHeading")
        title=QHBoxLayout(self.panel_heading)
        title.setContentsMargins(12,7,10,7)
        title.setSpacing(10)
        self.heading_icon=QLabel()
        title.addWidget(self.heading_icon)
        self.heading=Caption("Overview","head")
        title.addWidget(self.heading,1)
        self.help_button=tool("Editor help","info",lambda:show_help(self),size=17)
        title.addWidget(self.help_button)
        layout.addWidget(self.panel_heading)
        self.section_picker=picker()
        self.section_picker.activated.connect(self._open_row)
        self.section_picker.hide()
        self.quick_rail=CompactRail(self.section_picker,self._open_row)
        self.editor_row.insertWidget(0,self.quick_rail)
        layout.addWidget(self.section_picker)
        self.viewport_only=False
        self.narrow=None
        self.tabs=InspectorTabs(self.nav)
        layout.addWidget(self.tabs)
        self.split.addWidget(self.inspector)
        self.split.setCollapsible(1,False)
        self.split.setSizes([254,960,390])
        self.split.setStretchFactor(1,1)
        self.left.setMinimumWidth(max(198,self.nav.fontMetrics().horizontalAdvance("Damage & Collision")+ICON+52))
        self.inspector.setMinimumWidth(344)

    def page(self,tab):
        s=QScrollArea()
        s.setWidgetResizable(True)
        w=QWidget()
        layout=QVBoxLayout(w)
        layout.setContentsMargins(S,S,M,S)
        layout.setSpacing(S)
        s.setWidget(w)
        self.tabs.addTab(s,tab)
        self.panel_map[tab]=layout
        self.page_widgets[tab]=s
        return layout

    def _subsection(self, body, title, route):
        """Keep old diagnostic targets reachable in their new parent categories."""
        position = body.count()
        children = disclosure(body, title)
        self.deep_links[route] = body.itemAt(position).widget()
        return children

    def _installed_tools(self, expanded=True):
        if not expanded or self.proc:
            return
        self.refresh()
        if self.installed.count() and self.installed.currentRow() < 0:
            self.installed.setCurrentRow(0)

    def _import_page(self):
        from import_dialog import auto_import, diagnostics
        from gta5_import import import_vehicle
        box = self.page("Model")
        box.addWidget(self.source)
        self.model_info = InfoRows()
        box.addWidget(self.model_info)
        self.resource_path = QLineEdit()
        self.resource_path.setAccessibleName("Local source file")
        self.resource_path.setReadOnly(True)
        button(box,"Import vehicle…",lambda:auto_import(self),True).setToolTip(
            "Open a new project from an archive, model or existing source package.")
        self.refresh_source = button(box,"Refresh textures in a copy…",
                                     lambda:import_vehicle(self,refresh=True))
        self.refresh_source.setToolTip(
            "Reimport the original archive into a new project. Ambiguous changes require review.")
        button(box,"Review import…",lambda:diagnostics(self)).setToolTip(
            "Check the source geometry and inspect component or texture warnings.")
        detail = self._subsection(box, "Levels of detail", Page.DETAIL)
        self.deep_links[Page.DETAIL].setToolTip(tip("LOD"))
        self.lod_info = text("")
        detail.addWidget(self.lod_info)
        row = QGridLayout()
        detail.addLayout(row)
        for i, caption in enumerate(("Source", "High", "Medium", "Distant")):
            item = QPushButton(caption)
            item.clicked.connect(lambda _checked=False, n=i:self.set_lod(n))
            item.setToolTip("Show this level in the viewport. The game selects its own level.")
            row.addWidget(item,i//2,i%2)
        button(detail,"Compare detail levels",self.compare_detail,True).setToolTip(
            "Count triangles for each level before installing. The total excludes parts added by the donor.")
        self.reduction=text("")
        detail.addWidget(self.reduction)
        self.reduction_meshes=QComboBox()
        self.reduction_meshes.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.reduction_meshes.setAccessibleName("Reduced meshes by triangle count")
        self.reduction_meshes.setToolTip("Select a mesh to highlight it in the current view.")
        self.reduction_meshes.activated.connect(self.show_reduction)
        detail.addWidget(self.reduction_meshes)
        self.refresh_comparison(None,0)
        button(detail,"Rebuild all resources",lambda:self.build(False))
        geometry = disclosure(box, "Geometry and orientation")
        button(geometry,"Isolate selection",self.isolate)
        button(geometry,"Show all geometry",self.show_all)
        button(geometry,"Frame vehicle",self.reset)
        geometry.addWidget(text("Orientation"))
        geometry.addWidget(self.orientation)
        geometry.addWidget(text("Import mode"))
        geometry.addWidget(self.import_mode)
        more = disclosure(box, "Source options")
        more.addWidget(self.resource_path)
        button(more,"Choose a GTA V archive or folder…",lambda:import_vehicle(self))
        button(more,"Choose a GLB, glTF or OBJ…",self.import_file)
        button(more,"Review a GLB or glTF before importing…",self.wizard)
        button(more,"GTA V import guide",self.import_guide)
        box.addStretch()

    def _build_page(self):
        from import_dialog import diagnostics
        box = self.page("Build")
        self.runner_target=Caption()
        self.runner_target.setAccessibleName("Runner")
        self.runner_target.setObjectName("eyebrow")
        box.addWidget(self.runner_target)
        self.runner_notice=TaskHint(style="error")
        box.addWidget(self.runner_notice)
        self.session_action=TaskHint()
        box.addWidget(self.session_action)
        self.choose_target=button(box,"Choose runner…",self.runner_dialog)
        self.build_state=InfoRows()
        box.addWidget(self.build_state)
        self.requirements=TaskHint()
        box.addWidget(self.requirements)
        button(box,"Compile && Install",lambda:self.build(True),True).setToolTip(
            "Check the project, then install or update this vehicle.")
        row = QHBoxLayout()
        box.addLayout(row)
        button(row,"Validate source",self.validate_async)
        button(row,"Compile only",lambda:self.build(False))
        button(box,"Compatibility report…",lambda:diagnostics(self))
        runner_details=disclosure(box,"Runner details")
        self.runner_label=text(self.runner_summary())
        runner_details.addWidget(self.runner_label)
        library_box = self._subsection(box, "Installed vehicles", Page.INSTALLED)
        self.deep_links[Page.INSTALLED].toggled.connect(self._installed_tools)
        self.package_summary=TaskHint()
        library_box.addWidget(self.package_summary)
        button(library_box,"Refresh session status",self._installed_tools)
        self.installed.setAccessibleName("Installed vehicle packages")
        library_box.addWidget(self.installed)
        self.package_facts=InfoRows()
        library_box.addWidget(self.package_facts)
        self.package_info=text("Select an installed vehicle.")
        self.package_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        package=disclosure(library_box,"Installed files")
        package.addWidget(self.package_info)
        button(package,"Recheck files",self.package_details)
        button(library_box,"Open package directory",self.open_package_directory)
        button(library_box,"Open project…",self.open_file)
        button(library_box,"Install a saved build…",self.install_build)
        button(library_box,"Restore previous vehicle…",lambda:self.install_build(history=True))
        button(library_box,"Remove selected…",self.uninstall).setObjectName("remove")
        more=disclosure(box,"More build tools")
        button(more,"Check build prerequisites",lambda:self.start_job("requirements"))
        button(more,"Original game files && resources…",self.prepare_references)
        button(more,"Install existing package…",self.copy_package)
        button(more,"Export source package",self.export_file)
        button(more,"Open build directory",self.open_builds)
        button(more,"Show output",lambda:self.console.setVisible(True))
        if (HOME/"multi-host.json").is_file():
            more.addWidget(text("ISOLATED HOST   /   BETWEEN SESSIONS"))
            button(more,"Build startup",lambda:self.stage(False))
            button(more,"Build startup + launch",lambda:self.stage(True))
        box.addStretch()

    def complete_shell(self,col):
        self.overlay_preference=None
        self._import_page()
        self._build_page()
        from part_inspectors import GlassInspector, DamageInspector
        self.glass_panel=GlassInspector(self, self.page("Glass"))
        self.damage_panel=DamageInspector(self, self.page("Damage"))
        from lighting_panel import LightingPanel
        self.lighting=LightingPanel(self)
        self.page("Lighting").addWidget(self.lighting)
        self.status=Caption()
        self.status.setMaximumWidth(375)
        self.status_mark=QLabel()
        self.status_mark.setObjectName("statusMark")
        self.status_mark.setFixedWidth(23)
        self.statusBar().addWidget(self.status_mark)
        self.statusBar().addWidget(self.status,4)
        self.stats_divider=divider()
        self.statusBar().addWidget(self.stats_divider)
        self.stats.setObjectName("projectStats")
        self.statusBar().addWidget(self.stats,5)
        self.lod_label=QLabel("LOD")
        self.lod_label.setObjectName("lodCaption")
        self.lod_label.setBuddy(self.lod)
        self.lod_label.setToolTip(tip("LOD"))
        self.lod_divider=divider()
        self.statusBar().addPermanentWidget(self.lod_divider)
        self.statusBar().addPermanentWidget(self.lod_label)
        self.statusBar().addPermanentWidget(self.lod)
        self.statusBar().addPermanentWidget(self.profile_button)
        def status_mode(index):
            self._status_layout(index)
            if getattr(self,"term_help",None) and self.term_help.isVisible():
                self.term_help.focus_page(self.active_section if index==0 else None)
        self.stack.currentChanged.connect(status_mode)
        status_mode(self.stack.currentIndex())
        from activity import Activity
        self.activity=Activity(self)
        self.centralWidget().layout().addWidget(self.activity)
        self.progress=QProgressBar()
        self.progress.setFixedSize(105,6)
        self.progress.hide()
        self.progress.setTextVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.console=QTabWidget()
        self.console.setMinimumHeight(116)
        self.log=QPlainTextEdit()
        self.validation_log=QPlainTextEdit()
        self.resources=QPlainTextEdit()
        for title,w in [("Build output",self.log),("Diagnostics",self.validation_log),("Resources",self.resources)]:
            w.setReadOnly(True)
            self.console.addTab(self.output_panel() if w is self.log else w,title)
        self.log.setObjectName("log")
        self.vertical.addWidget(self.console)
        self.vertical.setCollapsible(1,False)
        self.vertical.setStretchFactor(0,1)
        self.vertical.setSizes([740,184])
        hide=QToolButton()
        hide.setIcon(icon(0xe70d))
        hide.setToolTip("Hide output (Ctrl+J)")
        hide.clicked.connect(self.console.hide)
        corner=QWidget()
        actions=QHBoxLayout(corner)
        actions.setContentsMargins(0,0,0,0)
        support=QToolButton()
        support.setIcon(icon("diagnostics"))
        support.setToolTip("Export Diagnostic Report")
        support.setAccessibleName("Export Diagnostic Report")
        support.clicked.connect(lambda: __import__("support_report").preview(self))
        actions.addWidget(support)
        actions.addWidget(hide)
        self.console.setCornerWidget(corner)
        self.console.hide()
        b=QToolButton()
        b.setText("Output")
        b.setIcon(icon("output"))
        b.setToolTip("Build output and diagnostics   Ctrl+J")
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b.clicked.connect(self.toggle_console)
        self.statusBar().addPermanentWidget(b)
        self.stack.currentChanged.connect(lambda index:b.setVisible(index==0))
        b.hide()
        self.guides.clicked.connect(self.pin_guides)
        self.nav.currentRowChanged.connect(self._open_row)
        # Re-selecting the active section must return from compact hierarchy too.
        self.nav.itemClicked.connect(lambda _item:self.arrange_panels() if self.narrow else None)
        self.navigate(Page.OVERVIEW)
        self.dirty_tick=QTimer(self)
        self.dirty_tick.timeout.connect(self.update_status)
        self.dirty_tick.start(900)
        self.backup=QTimer(self)
        self.backup.timeout.connect(self.autosave)
        self.backup.start(int(self.prefs.value("autosave",120))*1000)
        self.welcome_layout=QVBoxLayout(self.welcome)
        self.welcome_layout.setContentsMargins(0,0,0,0)
        from studio_library import StudioLibrary
        self.landing=StudioLibrary(self)
        self.welcome_layout.addWidget(self.landing)
        self.home()
        if self.prefs.contains("split"):self.split.restoreState(self.prefs.value("split"))
        if self.prefs.contains("geometry"):self.restoreGeometry(self.prefs.value("geometry"))

    def filter_tree(self,s):
        def match(node,all_nodes=False):
            keep=all_nodes or s.casefold() in node.text(0).casefold()
            child_hits=[match(node.child(i),keep) for i in range(node.childCount())]
            node.setHidden(not (keep or any(child_hits)))
            if s and any(child_hits):node.setExpanded(True)
            return keep or any(child_hits)
        for i in range(self.tree.topLevelItemCount()):match(self.tree.topLevelItem(i))

    def hierarchy(self,doc,rows):
        block=QSignalBlocker(self.tree)
        self.tree.clear()
        self.chrome.note.clear_source()
        self.view.hidden=set()
        self.view.focus=None
        self.mesh_items=[]
        self.search.clear()
        root=QTreeWidgetItem(self.tree,[self.p["name"]])
        root.setExpanded(True)
        root.setIcon(0,icon("cube"))
        groups={s:QTreeWidgetItem(root,[s]) for s in ("Body","Interior","Lights","Materials","Seats","Wheels","Skeleton","Collision","Optional components","LODs")}
        for title,symbol in zip(groups,("folder","seat","lighting","materials","seat","wheels","donor","damage","components","solid")):
            groups[title].setIcon(0,icon(symbol))
        self.anchor_items={}
        for k in ("left","right","lf","rf","lr","rr"):
            s="Seats" if len(k)>2 else "Wheels"
            node=QTreeWidgetItem(groups[s],[{"left":"Front left","right":"Front right","lf":"Front left","rf":"Front right","lr":"Rear left","rr":"Rear right"}[k]])
            node.setData(0,Qt.UserRole,("anchor",k))
            self.anchor_items[k]=node
        for i,m in enumerate(doc["meshes"]):
            title=m.get("name") or f"Mesh {i}"
            roles={rows[p["material"]]["role"] for p in m["primitives"] if "material" in p}
            key="Interior" if "interior" in roles else "Lights" if "light" in roles else "Wheels" if "rubber" in roles else "Body"
            item=QTreeWidgetItem(groups[key],[title])
            self.mesh_items.append(item)
            item.setData(0,Qt.UserRole,("mesh",i))
            item.setIcon(0,icon("mesh"))
            item.setToolTip(0,title)
            item.setCheckState(0,Qt.Checked)
        self.material_items=[]
        from native_materials import srgb
        for i,m in enumerate(rows):
            item=QTreeWidgetItem(groups["Materials"],[m["name"]])
            self.material_items.append(item)
            item.setData(0,Qt.UserRole,("material",i))
            pix=QPixmap(16,16)
            colour=doc["materials"][i].get("_liveryPaint",m["linear"])
            pix.fill(QColor(*(srgb(x) for x in colour[:3])))
            item.setIcon(0,QIcon(pix))
            self.material.setItemIcon(i,QIcon(pix))
        self.attachment_nodes={}
        for k,box in self.attachments.items():
            item=QTreeWidgetItem(groups["Optional components"],[k])
            item.setData(0,Qt.UserRole,("optional",k))
            item.setToolTip(0,"Checked = included in compiled donor assembly")
            item.setCheckState(0,Qt.Checked if box.isChecked() else Qt.Unchecked)
            self.attachment_nodes[k]=item
        for i,s in enumerate(("Source","High","Medium","Distant")):
            item=QTreeWidgetItem(groups["LODs"],[s])
            item.setData(0,Qt.UserRole,("lod",i))
        for s in ("Skeleton","Collision"):
            QTreeWidgetItem(groups[s],["From "+self.p["template"].replace("_"," ").title()]).setData(0,Qt.UserRole,("profile",Page.DAMAGE if s=="Collision" else Page.DONOR))
        for s,g in groups.items():g.setText(0,f"{s}   {g.childCount()}")
        source=self.p.get("gta5",{})
        self.refresh_source.setVisible(bool(source))
        self.model_info.set_rows((("Edition",source.get("edition")),("Model",source.get("sourceModel")),
                                  ("Meshes",len(doc["meshes"])),("Materials",len(rows))))
        self.resource_path.setText(self.p["source"])
        self.resource_path.setCursorPosition(0)
        self.resource_path.setToolTip(self.p["source"])

    def visibility(self,item,col):
        key=item.data(0,Qt.UserRole)
        if not key:return
        if key[0]=="optional":self.attachments[key[1]].setChecked(item.checkState(0)==Qt.Checked)
        if key[0]=="mesh":
            (self.view.hidden.discard if item.checkState(0)==Qt.Checked else self.view.hidden.add)(key[1])
            self.lighting.simulator.relight()
            self.view.update()

    def _reveal(self, item):
        if item.isHidden():
            self.search.clear()
        if item.parent():
            item.parent().setExpanded(True)
        self.tree.scrollToItem(item)

    def reveal_lamps(self, parts):
        """Show the owning scene nodes without selecting all their triangles."""
        if self.active_section != Page.LIGHTING or self.view.lighting is None:
            return
        meshes = {self.view.parts[p.index][0] for p in parts if p.index < len(self.view.parts)}
        if not meshes and self.view.selection:
            return
        if meshes:
            self.view.focus = None
        with QSignalBlocker(self.tree):
            self.tree.clearSelection()
            for i in sorted(meshes):
                if 0 <= i < len(self.mesh_items):
                    item = self.mesh_items[i]
                    self._reveal(item)
                    item.setSelected(True)

    def select_surface(self, hit, add):
        """Preserve the current editor while routing picks to their exact slot."""
        self.select_mesh(self.view.parts[hit[0]][0] if hit else None, add, hit)

    def select_mesh(self, mesh, add, hit=None):
        with QSignalBlocker(self.tree):
            if not add:
                self.tree.clearSelection()
            if mesh is not None and 0 <= mesh < len(self.mesh_items):
                item = self.mesh_items[mesh]
                self._reveal(item)
                item.setSelected(not item.isSelected())
        self.select_geometry(hit)

    def select_geometry(self, hit=None):
        keys = (item.data(0,Qt.UserRole) for item in self.tree.selectedItems())
        view = self.view
        self.chrome.note.hit = hit
        view.selection = frozenset(key for key in keys if key and key[0] in ("mesh","material","anchor"))
        if self.active_section==Page.WHEELS and len(view.selection)==1:
            kind,key=next(iter(view.selection))
            if kind=="anchor" and key in self.wheels and key in view._active_targets() and key!=view.selected:
                view.pick(key,highlight=False)
        if view.focus and view.focus[0] == "mesh":
            self._inspect_geometry(hit)
        view.update()

    def _inspect_geometry(self, hit=None):
        view = self.view
        if not view.focus or view.focus[0] != "mesh":
            return
        indices = ([hit[0]] if hit else [i for i,p in enumerate(view.parts) if p[0] == view.focus[1]])
        if self.active_section == Page.MATERIALS:
            slots = {view.parts[i][1] for i in indices if 0 <= view.parts[i][1] < self.material.count()}
            if len(slots) == 1:
                self.show_material(next(iter(slots)))
        elif self.active_section == Page.LIGHTING and hasattr(self.lighting, "select_region"):
            panel = self.lighting
            roots = {"%s:%s" % view.part_keys[i] for i in indices
                     if i < len(view.part_keys) and view.part_keys[i]}
            matches = roots.intersection(panel.tree_items)
            if len(matches) == 1:
                panel.mode.setCurrentIndex(0)
                panel.properties.setChecked(True)
                panel.select_region(next(iter(matches)), hit[1] if hit else None)

    def isolate(self):
        visible={part[0] for i,part in enumerate(self.view.parts)
                 if part[0] not in self.view.hidden and self.view.part_selected(i)}
        if not visible:raise ValueError("Select a visible mesh or material in the hierarchy first.")
        self.show_all(visible)

    def show_all(self,only=None):
        with QSignalBlocker(self.tree):
            for i,item in enumerate(self.mesh_items):
                item.setCheckState(0,Qt.Checked if only is None or i in only else Qt.Unchecked)
        self.view.hidden=set() if only is None else set(range(len(self.mesh_items)))-only
        self.lighting.simulator.relight()
        self.view.update()

    def pin_guides(self, checked):
        self.overlay_preference=checked

    def context_guides(self, page):
        show=self.overlay_preference
        if show is None:
            show=page in (Page.INTERIOR,Page.WHEELS) and self.prefs.value("contextGuides", True, type=bool)
        self.guides.setChecked(show)

    def _open_row(self, row):
        if 0 <= row < len(SECTIONS):
            self.navigate(SECTIONS[row].page)
        elif row == len(SECTIONS):
            self.show_hierarchy()

    def navigate(self, page):
        if page < 0:
            return
        target = PARENT.get(page, page)
        section = BY_PAGE[target]
        if self.active_section == Page.ANIMATIONS and target != Page.ANIMATIONS and self.panel_preview.pose:
            self.panel_preview.clear()
        if self.active_section == Page.INTERIOR and target != Page.INTERIOR:
            self.seats_panel.leave()
        if self.active_section == Page.GLASS and target != Page.GLASS:
            self.glass_panel.release()
        if self.active_section==Page.WHEELS and target!=Page.WHEELS:
            self.view.cabin_targets=None
        self.active_section = target
        self.wheel_panel.available()
        from editor_help import TOPICS
        self.help_button.setToolTip(tip(TOPICS[target][0])+"\nOpen editor help   F1")
        if getattr(self,"term_help",None) and self.term_help.isVisible():
            self.term_help.focus_page(target)
        row = ROW[target]
        if self.nav.currentRow() != row:
            with QSignalBlocker(self.nav):
                self.nav.setCurrentRow(row)
        self.section_picker.setCurrentIndex(row)
        self.quick_rail.select(row)
        if self.narrow and not self.viewport_only:
            self.left.hide()
            self.inspector.show()
        self.heading.setText(self.nav.item(row).text().strip())
        self.heading_icon.setPixmap(icon(section.glyph,size=22).pixmap(22,22))
        scroll = self.page_widgets[section.panel]
        self.tabs.setCurrentWidget(scroll)
        if target != Page.LIGHTING:
            self.lighting.emitters.stop()
        self.view.lighting = self.lighting if target == Page.LIGHTING else None
        if self.p:
            if target in (Page.INTERIOR,Page.WHEELS):
                with QSignalBlocker(self.guides):self.context_guides(target)
            else:
                self.context_guides(target)
        if self.p and target == Page.LIGHTING:
            fitted = self.lod.currentIndex() != 0
            self.lod.setCurrentIndex(0)
            self.tree.clearSelection()
            self.view.focus = None
            self.view.targets = {}
            self.view.lines = []
            # Loading source primitives must precede source triangle selections.
            if fitted:
                self.preview()
            else:
                self.lighting.refresh()
        if target in (Page.ANIMATIONS, Page.INTERIOR, Page.WHEELS):
            for widget, sections in self.sections:
                widget.setVisible(target in sections)
            if target in (Page.INTERIOR, Page.WHEELS) and self.p:
                import anchor_editor
                if self.lod.currentIndex()!=0 or not self.view.parts:
                    self.lod.setCurrentIndex(0)
                    self.preview()
                else:
                    anchor_editor.refresh_guides(self)
                if target == Page.INTERIOR:
                    anchor_editor.read_native_pose(self, quiet=True)
                if self.guides.isChecked():
                    key=self.seats_panel.side if target==Page.INTERIOR else self.wheel_panel.preferred()
                    if key in self.view.targets:self.view.pick(key, highlight=False)
            scroll.verticalScrollBar().setValue(0)
        if self.p and target == Page.MATERIALS:
            self._inspect_geometry(self.chrome.note.hit)
        if self.p and target == Page.HANDLING:
            self.handling_panel.enter()
        if self.p and target == Page.GLASS:
            self.glass_panel.refresh()
        if self.p and target == Page.DAMAGE:
            self.damage_panel.refresh()
        if target == Page.BUILD:
            self.runner_label.setText(self.runner_summary())
        if page in (Page.DETAIL, Page.INSTALLED):
            self.deep_links[page].setChecked(True)
            scroll.ensureWidgetVisible(self.deep_links[page])
        self.view.update()

    def current_comparison(self):
        comparison=getattr(self,"detail_comparison",None)
        if comparison is not None:
            from detail_comparison import signature
            if (comparison.original is not self.material_editor.original or
                    comparison.state!=signature(self.p)):
                self.detail_comparison=comparison=None
        return comparison

    def compare_detail(self):
        if not self.p or self.proc or getattr(self,"reading",False):
            return
        from activity import read_task, CancelledError
        from detail_comparison import inspect
        from copy import deepcopy
        try:
            self.sync()
            vehicle=deepcopy(self.p)
            original=self.material_editor.original
            data=self.data
            self.detail_comparison=read_task(self,"Measuring detail…",
                lambda **kw:inspect(vehicle,original,data,**kw),progressive=True)
        except CancelledError:
            return
        except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError) as exc:
            self.activity.failed("Could not compare detail",exc,self.compare_detail)
            return
        self.set_lod(2)

    def refresh_comparison(self,comparison,tier):
        choices=self.reduction_meshes
        choices.clear()
        self.reduction.setToolTip("")
        if comparison is None:
            self.reduction.setText("Fitted views are estimates.")
        else:
            note=comparison.summary()
            if tier:
                level=comparison.levels[tier-1]
                self.reduction.setToolTip(f"Sections    {level.sections:,}\nVertices before glass separation    {level.vertices:,}")
                cfg=self.p["config"]
                if cfg.get("wheel_source")=="native":
                    note+="\nDonor wheels appear in game only. Source shows the original wheels."
                elif cfg.get("retain_native_tyres"):
                    note+="\nNative tyres appear in game only."
            changes=comparison.changes(tier)
            if changes:
                note+="\nSelect a mesh to compare with High."
                choices.addItem("Most reduced meshes")
                for mesh,before,after in changes:
                    name=self.doc["meshes"][mesh].get("name") or f"Mesh {mesh}"
                    choices.addItem(f"−{before-after:,}   {name}",mesh)
                    choices.setItemData(choices.count()-1,f"{name}\n{before:,} to {after:,} triangles",Qt.ToolTipRole)
            elif tier<2:
                note+="\nChoose Medium or Distant to inspect lost detail."
            self.reduction.setText(note)
        choices.setVisible(choices.count()>1)

    def show_reduction(self,i):
        mesh=self.reduction_meshes.itemData(i)
        if mesh is None or self.current_comparison() is None:
            return
        self.select_mesh(mesh,False)

    def set_lod(self,i):
        self.lod.setCurrentIndex(i)
        self.preview()
    def toggle_console(self):
        if self.stack.currentIndex()==1:
            if not self.p:
                return
            self.stack.setCurrentIndex(0)
            self.console.show()
        else:
            self.console.setVisible(self.console.isHidden())
    def fold_view_options(self, compact):
        self.chrome.fold(compact)

    def show_view_options(self):
        area=self.screen().availableGeometry()
        controls=self.view_controls
        controls.resize(min(650, area.width()-16),controls.sizeHint().height())
        pos=self.view_options.mapToGlobal(QPoint(self.view_options.width(),self.view_options.height()))
        controls.move(max(area.left(),min(area.right(),pos.x())-controls.width()),
                      max(area.top(),min(area.bottom()-controls.height(),pos.y())))
        controls.show()

    def arrange_panels(self):
        self.panel_heading.setVisible(not self.narrow)
        self.section_picker.setVisible(bool(self.narrow))
        self.quick_rail.setVisible(bool(self.narrow) and not self.viewport_only)
        self.quick_rail.select(self.nav.currentRow())
        self.section_picker.setCurrentIndex(self.nav.currentRow())
        self.left.setVisible(not self.narrow and not self.viewport_only)
        self.inspector.setVisible(not self.viewport_only)
        self.split.setCollapsible(2,not self.narrow)

    def show_hierarchy(self):
        self.viewport_only=False
        self.arrange_panels()
        if self.narrow:
            self.inspector.hide()
            self.quick_rail.select(len(SECTIONS))
            self.left.show()
        self.search.setFocus()

    def full_view(self):
        self.viewport_only=not self.viewport_only
        self.arrange_panels()
        if self.viewport_only:self.console.hide()

    def restore_layout(self):
        self.viewport_only=False
        self.arrange_panels()
        self.split.setSizes([254,960,390])
        self.project_split.setSizes([440,304])
        self.vertical.setSizes([740,184])
        self.console.hide()
    def package_root(self):
        item=self.installed.currentItem()
        if not item:raise ValueError("Select an installed vehicle")
        return self.package_library()/item.data(Qt.UserRole)
    def package_details(self,*args):
        if not self.installed.currentItem():
            self.package_facts.set_rows([])
            self.package_info.setText("Select an installed vehicle.")
            return
        self.package_facts.set_rows([])
        self.package_info.clear()
        root=self.package_root()
        r=library.check_build(root)
        meta=r["identity"]
        size=sum(p.stat().st_size for p in root.iterdir() if p.is_file())
        self.package_facts.set_rows((("Version",meta["version"]),("Author",meta["author"]),("License",meta["license"]),
                                     ("Installed size",f"{size/1048576:.1f} MiB")))
        self.package_info.setText("\n".join([library.display_name(meta),r["modelId"],"0x"+r["modelHash"],
            "Local files verified","Build    "+r["build"],"Donor    "+r["donor"],
            time.strftime("%Y-%m-%d %H:%M",time.localtime((root/"package.json").stat().st_mtime)),*r["files"].keys()]))

    def _status_layout(self,index):
        for item in (self.stats,self.stats_divider):
            item.setVisible(index==0 and self.width()>=900)
        for item in (self.lod_label,self.lod_divider,self.lod):
            item.setVisible(index==0)
        self.profile_button.setVisible(index==0 and self.width()>=1120)

    def _status_message(self, caption, detail, colour, symbol):
        if self.status.text()!=caption:
            self.status.setText(caption)
        if self.status.toolTip()!=detail:
            self.status.setToolTip(detail)
            self.status_mark.setToolTip(detail)
        key=colour+"-"+symbol
        if key!=getattr(self,"_status_key",None):
            self._status_key=key
            self.status_mark.setPixmap(icon(symbol,COLORS[colour],size=16).pixmap(16,16))

    def update_status(self):
        if not self.p or self.stack.currentIndex()==1:
            message="Drop a vehicle or project here"
            self._status_message(message,message,"accent","import")
            return
        try:
            self.sync()
            state=json.dumps(self.p,sort_keys=True)
        except (ValueError,TypeError):
            state=None
        changed=state is None or state!=self.saved
        from donor_controls import caption
        donor_text=caption(self.p)
        if self.donor_profile.text()!=donor_text:
            self.donor_profile.setText(donor_text)
        if getattr(self,"ready_snapshot",None) and state!=self.ready_snapshot:
            self.ready_snapshot=None
            self.requirements.setText("")
        if getattr(self,"import_snapshot",None) and state!=self.import_snapshot:
            self.import_snapshot=None
            self.import_health.setProperty('diagnosticState',None)
            self.import_health.setText("Fit changed. Check again.")
            self.import_health.setStyleSheet("")
        if state!=self.clean_state:self.validation="Unchecked"
        try:
            status="Installed" if (self.package_library()/self.p["model"]/"package.json").is_file() else "Local project"
        except (OSError,ValueError,KeyError,TypeError):
            status="Storage unavailable"
        from import_feedback import LEVELS
        level=self.import_health.property("diagnosticState")
        saved="Modified" if changed else "Saved"
        if status=="Storage unavailable":
            label,colour,symbol=status,"error","warning"
        elif level in LEVELS:
            label,colour,symbol=LEVELS[level]
            label=self.import_health.text() or label
        else:
            label,colour,symbol=status,("issue" if changed else "success"),("save" if changed else "check")
        important=level in ("blocked","warning") or status=="Storage unavailable"
        brief=label if important else ("Unsaved changes" if changed else "Saved")
        details="\n".join([self.p["model"],saved,self.lod.currentText(),self.validation,status])
        if level in LEVELS:details+="\n"+label
        self._status_message(brief,details,colour,symbol)
        # Keep the validation state visible where it helps the next action.
        fields=(("Installation",status),("Checks",self.validation if self.validation!="Unchecked" else None))
        self.build_state.set_rows(fields)
        self.project_state.setText(status)
        self.project_state.setVisible(status!="Local project")
        self.project_state.setToolTip(details)
        if hasattr(self,"attachment_nodes"):
            with QSignalBlocker(self.tree):
                for k,box in self.attachments.items():
                    self.attachment_nodes[k].setCheckState(0,Qt.Checked if box.isChecked() else Qt.Unchecked)
    def remember(self):
        self.stack.setCurrentIndex(0)
        for a in self.requires:a.setEnabled(True)
        if self.path:
            paths=[str(self.path),*[s for s in self.recent() if s!=str(self.path)]]
            self.prefs.setValue("recent",paths[:10])
        self.update_status()
    def recent(self):
        return [v for v in self.prefs.value("recent",[],type=list) if Path(v).is_file()]
    def autosave(self):
        if not self.p:return
        try:self.sync()
        except ValueError:return
        if json.dumps(self.p,sort_keys=True)==self.saved:return
        try:
            folder=workspace_paths.root(HOME)/"Recovery"
            folder.mkdir(exist_ok=True)
        except (OSError,ValueError) as exc:
            self.say("Autosave unavailable: "+str(exc),"warning")
            return
        dest=folder/(model_hash(self.p["model"]) + ".vehicle")
        temp=dest.with_suffix(".tmp")
        save(temp,self.p)
        temp.replace(dest)
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "install_action"):
            compact=self.width()<1120
            if hasattr(self,"section_picker"):
                self.fold_view_options(compact)
            if hasattr(self,"section_picker") and self.narrow!=compact:
                self.narrow=compact
                self.arrange_panels()
            self.brand_label.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if self.width()>=870 else Qt.ToolButtonIconOnly)
            if hasattr(self,"lod_label"):self._status_layout(self.stack.currentIndex())
            for action in self.tools.actions():
                widget=self.tools.widgetForAction(action)
                if isinstance(widget,QToolButton) and action.iconText() in (
                    "Import","Save","Launch Game"):
                    widget.setToolButtonStyle(Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextBesideIcon)

    def home(self):
        self.landing.show_library()
        self.stack.setCurrentIndex(1)
        self.tools.hide()
        self.landing.reload()
        self.update_status()

    def dragEnterEvent(self, event):
        urls=event.mimeData().urls()
        if len(urls)==1 and urls[0].isLocalFile() and not self.proc and not getattr(self,"reading",False):
            path=Path(urls[0].toLocalFile())
            if path.is_dir() or path.suffix.lower() in (".vehicle",".vadd",".glb",".gltf",".obj",".rar",".zip",".7z",".rpf"):
                event.acceptProposedAction()

    def dropEvent(self, event):
        urls=event.mimeData().urls()
        if self.proc or getattr(self,"reading",False) or len(urls)!=1 or not urls[0].isLocalFile():
            return
        from import_dialog import auto_import
        path=Path(urls[0].toLocalFile())
        event.acceptProposedAction()
        def handle_drop():
            # Explorer may still cover a selection or permission dialog until
            # Windows completes the drop. Activate only for this direct gesture.
            if not self.testAttribute(Qt.WA_DontShowOnScreen):
                self.raise_()
                self.activateWindow()
            if path.suffix.lower() in (".vehicle",".vadd"):
                self.open(path)
            else:
                auto_import(self,path)
        QTimer.singleShot(0, handle_drop)

    def recover(self):
        path=QFileDialog.getOpenFileName(self,"Recover project",str(workspace_paths.root(HOME)/"Recovery"),"Autosaves (*.vehicle)")[0]
        if path:
            self.open(Path(path))
            if self.path==Path(path):self.path=self.saved=None
    def import_guide(self):
        try:
            open_path("https://github.com/zexrox/vehicle-forge/blob/main/docs/GTA-V.md")
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,"GTA V import guide",str(exc))

    def open_package_directory(self):
        try:
            open_path(self.package_root())
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,"Package directory",str(exc))

    def open_builds(self):
        try:
            open_path(package_storage.builds(HOME))
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,"Compiled packages",str(exc))

    def package_library(self):
        return package_storage.installed(runners.directory(self.runner_key),checked=False)

    def runner_summary(self):
        notice=getattr(self,"runner_notice",None)
        def warn(message):
            if notice is not None:
                notice.setText(message)
                notice.setVisible(bool(message))
        if not platform_support.IS_WINDOWS:
            warn("Offline editing and compilation. Game launch requires Windows.")
            return "Offline editing and compilation. Game launch requires Windows."
        try:
            info=runners.inspect(self.runner_key, display=True)
            conflict=runners.target_conflict(self.runner_key,info)
            from vehicle_runtime.runner_adapters import ORIGIN_WARNING
            reason=conflict or info.get("error") or info.get("installation_issue")
            warn("\n".join(str(s) for s in (reason, ORIGIN_WARNING if info.get("origin_unverified") else "") if s))
            return format_status(dict(info,error=conflict) if conflict else info)
        except (OSError,ValueError,KeyError) as exc:
            reason="No local runner configured" if isinstance(exc, FileNotFoundError) else str(exc)
            warn("" if isinstance(exc,FileNotFoundError) else reason)
            return unavailable_status(reason)

    def runner_available(self):
        if platform_support.IS_WINDOWS:
            return True
        QMessageBox.information(self,"Offline mode",
                                "Runner setup, installation, startup builds and game launch require Windows.")
        return False

    def runner_dialog(self,browse=False,*,saved=False):
        if not self.runner_available():
            return False
        if self.proc:
            raise ValueError("Wait for the current job before changing runners")
        from runner_setup import RunnerSetup, SELECT
        d=RunnerSetup(self,HOME,automatic=True)
        if saved or browse:
            d.goto(SELECT)
        if browse:
            QTimer.singleShot(0,d.browse_folder)
        elif not saved:
            QTimer.singleShot(0,d.resume_changed_runner)
        if d.exec() and d.key:
            key=d.key
            import tempfile
            with tempfile.NamedTemporaryFile(dir=HOME,delete=False) as handle:
                draft=Path(handle.name)
            try:
                save(draft,dict(profile=key,target=d.manual))
                draft.replace(HOME/"active-runner.json")
            finally:
                draft.unlink(missing_ok=True)
            self.runner_key=key
            self.ready_snapshot=None
            self.prefs.setValue("setupCompleted",True)
            self.requirements.setText("")
            self.runner_label.setText(self.runner_summary())
            self.landing.reload()
            self.refresh()
            self.update_status()
            return d.result()==2
        return False

    def install_build(self,history=False,model=None):
        if not self.runner_available():
            return False
        from vehicle_runtime.studio_history import saved_packages
        rows=saved_packages(runners.directory(self.runner_key),history,model)
        if not rows:
            self.activity.report("No saved versions available. Compile a vehicle first.",error=True)
            return
        labels=[f"{label}  ·  {i+1}" for i,(label,_) in enumerate(rows)]
        index=0
        if not model or len(rows)>1:
            choice,ok=QInputDialog.getItem(self,"Restore a version" if history else "Install a saved build",
                                           "Choose a vehicle and version",labels,0,False)
            if not ok:return
            index=labels.index(choice)
        self.start_job("restore",rows[index][1])

    def copy_package(self):
        if not self.runner_available():
            return False
        choices={}
        for key in runners.profiles():
            if key==self.runner_key:continue
            for path in package_storage.installed(runners.directory(key)).glob("*"):
                if not path.is_dir() or path.name.startswith("."):continue
                model=path.name
                choices[model+" · "+key[:8]]=dict(model=model, **{"from":key})
        if not choices:raise ValueError("No packages in other profiles")
        label,ok=QInputDialog.getItem(self,"Install existing package","Source package and profile",list(choices),0,False)
        if ok:
            record=choices[label]
            self.start_job("copy",record)

    def refresh_storage(self, mappings=()):
        if mappings:
            from workspace_storage import redirect
            recent=self.prefs.value("recent",[],type=list)
            self.prefs.setValue("recent",[redirect(p,mappings) for p in recent])
            if self.p and self.path:
                moved=Path(redirect(str(self.path),mappings))
                if moved != self.path and moved.is_file():
                    self.path=moved
                    self.p["source"]=redirect(self.p["source"],mappings)
                    self.source.setToolTip(self.p["source"])
                    self.resource_path.setText(self.p["source"])
                    self.resource_path.setCursorPosition(0)
                    self.resource_path.setToolTip(self.p["source"])
                    if self.saved:
                        saved=json.loads(self.saved)
                        saved["source"]=redirect(saved["source"],mappings)
                        self.saved=json.dumps(saved,sort_keys=True)
        self.ready_snapshot=None
        self.requirements.setText("")
        self.runner_label.setText(self.runner_summary())
        self.refresh()
        self.landing.reload()
        self.update_status()

    def recovery_dialog(self, settings):
        from studio_recovery import Recovery
        if self.proc:
            QMessageBox.warning(settings,"Studio busy","Finish the current job before resetting Studio.")
            return
        dialog=Recovery(settings,HOME,self.prefs)
        if not dialog.exec():
            return
        settings.reject()
        if dialog.bindings.isChecked():
            self.runner_key=runners.REFERENCE
        self.backup.start(120000)
        self.restore_layout()
        self.refresh_storage(dialog.mappings)
        self.home()
        from first_launch import setup
        QTimer.singleShot(0,lambda:setup(self))

    def settings_dialog(self,section="general"):
        from studio_settings import show_settings
        return show_settings(self,HOME,section)

    def offer_workspace_cleanup(self,prior,target,mappings):
        from storage_review import review_previous
        review_previous(self, HOME, prior, target, mappings, editing=bool(self.p))

    def guide(self):
        from quick_start import show
        show(self)
    def wizard(self):
        src=self.choose("Choose a model","glTF (*.glb *.gltf)")
        if src and self.open(Path(src),review=True):
            self.auto_dialog()

    def lighting_dialog(self):
        from lighting_editor import edit
        self.sync()
        try:
            edit(self)
        except (ValueError, KeyError, IndexError) as exc:
            QMessageBox.warning(self,"Lighting",str(exc))

    def auto_dialog(self):
        if not self.p:return
        d=QDialog(self)
        d.setWindowTitle("Configure vehicle")
        layout=QVBoxLayout(d)
        layout.setContentsMargins(L,L,L,L)
        layout.setSpacing(S)
        choices={}
        for key,label in [("wheels","Fit wheels"),("seats","Find missing seats"),("lights","Detect lights"),("brakes","Fit donor brakes"),("clean","Hide optional donor parts")]:
            if key=="clean" and self.p["template"]!="phoenix":continue
            box=QCheckBox(label)
            box.setChecked(key in ("seats","wheels","lights"))
            layout.addWidget(box)
            choices[key]=box
        bar=QDialogButtonBox(QDialogButtonBox.Apply|QDialogButtonBox.Cancel)
        apply=bar.button(QDialogButtonBox.Apply)
        apply.setObjectName("primary")
        apply.clicked.connect(d.accept)
        bar.rejected.connect(d.reject)
        for box in choices.values():
            box.toggled.connect(lambda _:apply.setEnabled(any(b.isChecked() for b in choices.values())))
        layout.addWidget(bar)
        if not d.exec():return
        try:
            notes=self.configure_vehicle("all",{k for k,b in choices.items() if b.isChecked()})
        except ValueError as exc:
            self.say(str(exc),"warning")
            self.activity.report("Check your model",details=str(exc),error=True,
                                 recovery=lambda:self.navigate(Page.OVERVIEW),action="Review")
        else:
            self.say("Project inputs passed validation.")
            if not notes:self.statusBar().showMessage("Vehicle settings checked",3500)
