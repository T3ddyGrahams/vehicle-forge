"""Import review integrated with the Vehicle Forge preview and existing undo stack."""
import json
from pathlib import Path
from copy import deepcopy
from html import escape
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QColor, QShortcut
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QTreeWidget,
    QTreeWidgetItem,QFileDialog,QMessageBox,QHeaderView,QWidget,QSplitter,QTextBrowser,
    QToolButton,QLineEdit,QMenu,QFrame,QCheckBox)
from project import HOME,preflight,workspace_paths
from import_rules import analyze,apply_verified
from import_feedback import (LEVELS, action_text, finding_text, group_text, level,
                             light_areas, part_name, sections, subject, summary)
from design import COLORS, XS, S, M, L, icon
from editor_widgets import Caption


def auto_import(ui, path=None):
    path=path or ui.choose("Import vehicle","Vehicle sources (*.glb *.gltf *.obj *.rar *.zip *.7z *.rpf)")
    if not path:return
    path=Path(path)
    if path.is_dir() or path.suffix.lower() in (".zip",".rar",".7z",".rpf"):
        from gta5_import import import_vehicle
        return import_vehicle(ui,path)
    return open_source(ui,path)


def open_source(ui, path):
    return ui.open(path)


def collect(ui, owner=None):
    from activity import read_task
    from concurrent.futures import CancelledError
    current=deepcopy(ui.p)
    doc,blob=ui.doc,ui.data
    original=getattr(getattr(ui,"material_editor",None),"original",None)
    try:
        report=read_task(owner or ui, "Checking your vehicle…",
                         lambda:analyze(current,doc,blob,source_doc=original))
    except CancelledError:
        return None
    except (ValueError,OSError) as exc:
        ui.activity.failed("Could not check the vehicle",exc)
        return None
    if ui.doc is not doc or ui.data is not blob or ui.p!=current:
        return None
    _badge(ui,report)
    return report


def _badge(ui,report):
    state,caption,colour=summary(report["issues"])
    ui.import_snapshot=json.dumps(ui.p,sort_keys=True)
    ui.import_health.setProperty("diagnosticState",state)
    ui.import_health.setText(caption)
    ui.import_health.setStyleSheet("font-weight:600;color:"+colour)
    return state,caption,colour


def _button(text, slot, tip, symbol=None):
    control=QPushButton(text)
    control.setAutoDefault(False)
    control.setToolTip(tip)
    if symbol:
        control.setIcon(icon(symbol))
    control.clicked.connect(lambda:slot())
    return control


def _menu(title):
    tool=QToolButton()
    tool.setText(title)
    tool.setAccessibleName(title)
    tool.setPopupMode(QToolButton.InstantPopup)
    tool.setStyleSheet("QToolButton {padding: 4px 17px 4px 7px}")
    tool.setFocusPolicy(Qt.StrongFocus)
    tool.setMenu(QMenu(tool))
    return tool


class ImportReview(QDialog):
    """Review one checked project. Filtering never changes its readiness."""
    def __init__(self,ui,report):
        super().__init__(ui)
        self.ui=ui
        self.original=deepcopy((ui.p["config"],ui.p["fit"]))
        self.initial_depth=len(ui.edits)
        self.original_redos=list(ui.redos)
        self.incoming=getattr(ui.view,"selection",None)
        self.report=report
        self.hidden=set()
        from activity import Activity
        self.reading=False
        self.activity=Activity(self)
        self.setWindowTitle("Import diagnostics")
        self.setWindowIcon(icon("diagnostics"))
        area=self.screen().availableGeometry()
        self.resize(min(1120,area.width()-48),min(710,area.height()-70))
        layout=QVBoxLayout(self)
        layout.setContentsMargins(L,M,L,M)
        layout.setSpacing(S)
        header=QHBoxLayout()
        heading=QLabel()
        heading.setPixmap(icon("diagnostics").pixmap(22,22))
        header.addWidget(heading)
        header.addWidget(Caption(ui.p["name"],"head"),1)
        self.badge=QLabel()
        self.badge.setObjectName("importReadiness")
        header.addWidget(self.badge)
        layout.addLayout(header)
        self.badge.setToolTip("Import checks only. Test movement and appearance in game.")

        tools=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search findings")
        self.search.setPlaceholderText("Search by part or finding")
        self.search.addAction(icon("search",COLORS["muted"]),QLineEdit.LeadingPosition)
        self.search.setToolTip("Search findings, suggested actions or check names  (Ctrl+F)")
        QShortcut("Ctrl+F",self,activated=self.search.setFocus)
        tools.addWidget(self.search,1)
        self.repair=_button("Auto Repair All",self.apply,
            "Apply safe fixes and keep manual assignments.","settings")
        tools.addWidget(self.repair)
        more=self.repairs_menu()
        tools.addWidget(more)
        self.undo=_button("Restore original",self.restore,
                          "Undo all corrections made in this review.","undo")
        self.undo.setEnabled(False)
        tools.addWidget(self.undo)
        layout.addLayout(tools)
        self.info=Caption("","muted")
        self.info.hide()
        layout.addWidget(self.info)

        panes=QSplitter(Qt.Horizontal)
        panes.setChildrenCollapsible(False)
        tree=self.tree=QTreeWidget()
        tree.setAccessibleName("Findings grouped by severity")
        tree.setHeaderLabels(["Part","Finding"])
        tree.setIndentation(L)
        tree.setUniformRowHeights(True)
        tree.setAlternatingRowColors(True)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tree.header().setSectionResizeMode(1,QHeaderView.Stretch)
        tree.setColumnWidth(0,170)
        tree.setMinimumWidth(245)
        tree.setExpandsOnDoubleClick(False)
        panes.addWidget(tree)

        inspector=QWidget()
        panel=QVBoxLayout(inspector)
        panel.setContentsMargins(M,0,0,0)
        panel.setSpacing(S)
        info=QHBoxLayout()
        self.kind=QLabel()
        info.addWidget(self.kind,1)
        self.technical=QCheckBox("Details")
        self.technical.setToolTip("Show the full check, original messages and model measurements.")
        self.technical.toggled.connect(self.highlight)
        info.addWidget(self.technical)
        panel.addLayout(info)
        self.part=Caption("","head")
        panel.addWidget(self.part)
        self.detail=QTextBrowser()
        self.detail.setFrameShape(QFrame.NoFrame)
        self.detail.setOpenExternalLinks(False)
        self.detail.setOpenLinks(False)
        self.detail.setAccessibleName("Finding and suggested action")
        self.detail.setStyleSheet("background:transparent")
        panel.addWidget(self.detail,1)
        actions=QHBoxLayout()
        self.review=_button("Open editor",self.edit,
                            "Open the matching editor and highlight the affected part.","open")
        self.ignore=_button("Hide warning",self.hide_warning,
                            "Hide it in this list only. The original report and counts are kept.")
        actions.addWidget(self.review)
        actions.addWidget(self.ignore)
        actions.addStretch()
        panel.addLayout(actions)
        panes.addWidget(inspector)
        panes.setSizes([650,360])
        layout.addWidget(panes,1)
        layout.addWidget(self.activity)
        bottom=QHBoxLayout()
        reports=_menu("Reports")
        reports.setToolTip("Preview a sanitized report or save full details locally.")
        reports.menu().addAction("Preview support report…",self.export_support)
        detailed=reports.menu().addAction("Save detailed diagnostics locally…",self.export_details)
        detailed.setToolTip("May contain project paths, model and material names. Review before sharing.")
        reports.menu().setToolTipsVisible(True)
        bottom.addWidget(reports)
        bottom.addStretch()
        self.compile=_button("Compile package",self.build,"Create a package without installing it.")
        self.install=_button("Compile && Install",lambda:self.build(True),"Compile and install this vehicle.")
        self.install.setObjectName("primary")
        bottom.addWidget(self.compile)
        bottom.addWidget(self.install)
        close=_button("Close",self.accept,"Return to the editor. Applied changes are kept.")
        bottom.addWidget(close)
        self.job_controls=(self.search,self.repair,more,self.undo,panes,reports,
                           self.compile,self.install,close)
        layout.addLayout(bottom)
        self.tree.currentItemChanged.connect(self.highlight)
        self.tree.itemActivated.connect(self.activate)
        self.search.textChanged.connect(self.populate)
        self.refresh()

    @property
    def proc(self):
        return getattr(self.ui,"proc",None) or getattr(self.ui,"reading",False)

    def reject(self):
        if self.reading:
            if callable(self.activity.on_cancel) and self.activity.cancel.isEnabled():
                self.activity.stop()
            return
        super().reject()

    def done(self,result):
        if self.incoming is not None:
            self.ui.view.selection=self.incoming
            self.ui.view.update()
        super().done(result)

    def repairs_menu(self):
        menu=_menu("More")
        menu.setToolTip("Review wheel settings, retry detection or reveal hidden warnings.")
        menu.menu().addAction("Apply compatibility…",lambda:self.apply(compat=True))
        menu.menu().addAction("Retry wheel detection…",lambda:self.apply(retry=True))
        menu.menu().addSeparator()
        self.reveal=menu.menu().addAction("Show hidden warnings",self.show_hidden)
        return menu

    def notify(self,message):
        self.info.setText(message)
        self.info.setVisible(bool(message))

    def refresh(self):
        ui=self.ui
        data=self.report["measurements"]
        fit=data.get("fit",{})
        dimensions=fit.get("estimated_dimensions",[])
        imperial=hasattr(ui,"prefs") and ui.prefs.value("displayUnits","metric")=="imperial"
        estimate=" × ".join("%.2f"%(x/.3048 if imperial else x) for x in dimensions)
        units=" ft" if imperial else " m"
        score=fit.get("score")
        match=f"{score}/100" if score is not None else "not measured"
        self.metrics=[
            ("Donor",ui.p["template"]),
            ("Axle fit",match),
            ("Triangles",f'{data["geometry"]["triangles"]:,}' if "triangles" in data.get("geometry",{}) else "Unknown"),
            ("Materials",str(len(data["materials"])) if "materials" in data else "Unknown"),
            ("Wheel centres",str(len(data["wheels"])) if "wheels" in data else "Unknown")]
        if estimate:
            self.metrics.append(("Estimated W × H × L",estimate+units))
        state,caption,colour=_badge(ui,self.report)
        self.badge.setStyleSheet("font-weight:600;color:"+colour)
        self.badge.setText(caption)
        self.compile.setEnabled(state!="blocked")
        self.install.setEnabled(state!="blocked")
        self.hidden.clear()
        with QSignalBlocker(self.search):
            self.search.clear()
        self.populate()

    def current(self):
        item=self.tree.currentItem()
        return item.data(0,Qt.UserRole) if item else None

    def populate(self):
        counts={key:[] for key in LEVELS}
        words=self.search.text().casefold().split()
        for index,issue in enumerate(self.report["issues"]):
            if index in self.hidden:
                continue
            key=level(issue)
            if words:
                fields=" ".join([subject(issue),part_name(issue,getattr(self.ui,"doc",None)),LEVELS[key][0],
                                 action_text(issue),group_text([issue]),finding_text(issue)] +
                    [issue.get(k,"") for k in ("component","cause","action","rule","severity")]).casefold()
                if not all(word in fields for word in words):
                    continue
            counts[key].append(index)
        current=self.current()
        first=selected=None
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for key,indices in counts.items():
                if not indices:
                    continue
                title,colour,symbol=LEVELS[key]
                group=QTreeWidgetItem(self.tree,[f"{title} ({len(indices)})"])
                group.setFirstColumnSpanned(True)
                group.setFlags(Qt.ItemIsEnabled)
                group.setIcon(0,icon(symbol,COLORS[colour]))
                group.setForeground(0,QColor(COLORS[colour]))
                font=group.font(0)
                font.setBold(True)
                group.setFont(0,font)
                for name,items in sections(self.report["issues"],indices):
                    owner=group
                    if name:
                        hint=group_text([self.report["issues"][i] for i in items])
                        owner=QTreeWidgetItem(group,[f"{name} ({len(items)})",hint])
                        owner.setData(0,Qt.UserRole+1,items)
                        owner.setToolTip(0,name)
                        owner.setToolTip(1,hint)
                        owner.setExpanded(bool(words) or current in items)
                        if first is None and not words:
                            first=owner
                    for index in items:
                        issue=self.report["issues"][index]
                        part=part_name(issue,getattr(self.ui,"doc",None))
                        row=QTreeWidgetItem(owner,[part,finding_text(issue)])
                        row.setData(0,Qt.UserRole,index)
                        row.setToolTip(0,part)
                        row.setToolTip(1,issue["cause"])
                        if index==current:
                            selected=row
                        if first is None and (key!="info" or words):
                            first=row
                group.setExpanded(key!="info" or bool(words) or current in indices)
            self.tree.setCurrentItem(selected or first)
        self.reveal.setEnabled(bool(self.hidden))
        self.reveal.setText(f"Show hidden warnings ({len(self.hidden)})")
        self.highlight()

    def highlight(self):
        index=self.current()
        item=self.tree.currentItem()
        members=item.data(0,Qt.UserRole+1) if item else None
        self.review.setEnabled(index is not None or bool(members))
        self.review.setText("Show findings" if members else "Open editor")
        self.review.setToolTip("Expand the group to select a part." if members else
                               "Open the matching editor and highlight the affected part.")
        self.ignore.setEnabled(False)
        if members:
            rows=[self.report["issues"][i] for i in members]
            title,colour,_=LEVELS[level(rows[0])]
            self.kind.setText(title)
            self.kind.setStyleSheet("font-weight:600;color:"+COLORS[colour])
            self.part.setText(item.text(0))
            areas=[light_areas(row) for row in rows]
            if all(areas):
                count=sum(item[2] for item in areas)
                text=f"{count} light areas on {len(rows)} surfaces."
                affected="<p>"+text+"</p>"
            else:
                parts={}
                for row in rows:
                    name=subject(row)
                    if name=="Texture dictionary" and row["cause"].startswith("Missing map "):
                        name=row["cause"][len("Missing map "):].partition(" · ")[0]
                    parts.setdefault(name,None)
                items="".join("<li>"+escape(name)+"</li>" for name in list(parts)[:4])
                if len(parts)>4:
                    items+=f"<li>… and {len(parts)-4} more</li>"
                affected="<ul>"+items+"</ul>"
            self.detail.setHtml(
                f'<p style="color:{COLORS["accent"]}"><b>Next step</b></p>'
                f'<p>{escape(action_text(rows[0]))}</p>'
                f'<p><b>Affected parts</b></p>{affected}')
            self.ui.view.focus=None
        elif index is None:
            checked=not self.search.text().strip() and not self.hidden and all(
                level(issue)=="info" for issue in self.report["issues"])
            self.kind.setText("Ready" if checked else "No matching findings")
            self.kind.setStyleSheet("")
            self.part.clear()
            self.detail.setPlainText(("Expand Information to see model details." if self.report["issues"] else
                                      "No issues found.") if checked else
                                     "Clear the search or choose Show hidden warnings under More.")
            self.ui.view.focus=None
        else:
            issue=self.report["issues"][index]
            self.review.setEnabled(issue.get("page") is not None)
            title,colour,_=LEVELS[level(issue)]
            self.kind.setText(title)
            self.kind.setStyleSheet("font-weight:600;color:"+COLORS[colour])
            self.part.setText(part_name(issue,getattr(self.ui,"doc",None)))
            hint=escape(action_text(issue))
            self.detail.setHtml(
                f'<p>{escape(finding_text(issue))}</p>'
                f'<p style="color:{COLORS["accent"]}"><b>Next step</b></p><p>{hint}</p>')
            self.ignore.setEnabled(issue["severity"]=="Warning")
            target=issue.get("target")
            self.ui.view.focus=tuple(target) if target else None
        if self.technical.isChecked():
            selected=members or ([index] if index is not None else [])
            self.show_details(selected)
        self.ui.view.update()

    def show_details(self,indices):
        def fields(pairs):
            return "<table cellspacing='4'>"+"".join(
                f"<tr><td><b>{escape(k)}</b></td><td>{escape(str(v))}</td></tr>"
                for k,v in pairs)+"</table>"
        body=["<h4>Model measurements</h4>",fields(self.metrics)]
        for index in indices:
            issue=self.report["issues"][index]
            raw=[("Check",issue["rule"]),("Severity",issue["severity"]),
                 ("Confidence",issue["confidence"]),("In game",issue["native"])]
            body.append("<h4>"+escape(issue["component"])+"</h4><p>"+
                               escape(issue["cause"])+"</p>"+fields(raw))
            if issue.get("action") and action_text(issue)!=issue["action"]:
                body.append("<p>"+escape(issue["action"])+"</p>")
        self.detail.append("".join(body))
        self.detail.verticalScrollBar().setValue(0)

    def hide_warning(self):
        index=self.current()
        if index is not None and self.report["issues"][index]["severity"]=="Warning":
            self.hidden.add(index)
            self.populate()

    def show_hidden(self):
        self.hidden.clear()
        self.populate()

    def activate(self,item,column):
        if item.parent() is None:
            item.setExpanded(not item.isExpanded())
        else:
            self.edit()

    def edit(self):
        item=self.tree.currentItem()
        if item and item.data(0,Qt.UserRole+1):
            item.setExpanded(True)
            self.tree.setCurrentItem(item.child(0))
            self.tree.setFocus()
            return
        index=self.current()
        if index is None:
            return
        i=self.report["issues"][index]
        if i.get("page") is None:
            return
        ui=self.ui
        self.incoming=None
        ui.navigate(i["page"])
        target = i["target"]
        if target and target[0] == "material" and 0 <= target[1] < len(ui.view.rows):
            lighting=getattr(ui,"lighting",None)
            root=i.get("surface")
            if i["page"]==11 and root and root in getattr(lighting,"tree_items",{}):
                lighting.browser.setChecked(True)
                lighting.select_region(root)
            else:
                ui.show_material(target[1])
            if i["page"] == 2 and (i["component"]=="Material fallback" or
                                   "texture" in (i["component"] + i["cause"]).casefold()):
                ui.material_editor.set_category("textures")
        if target and target[0] == "anchor" and target[1] in ui.view.targets:
            ui.view.pick(target[1])
        self.accept()

    def apply(self,retry=False,compat=False):
        if retry or compat:
            title="Retry wheel detection" if retry else "Use compatibility settings"
            detail=("Replace wheel positions and orientation from the source geometry? Other overrides will be kept."
                    if retry else "Change to compatibility mode with donor wheels and uniform fitting? "
                    "This replaces your current wheel source and fitting mode.")
            if QMessageBox.question(self,title,detail,QMessageBox.Yes|QMessageBox.No,
                                    QMessageBox.No)!=QMessageBox.Yes:
                return
        ui=self.ui
        candidate=deepcopy(ui.p)
        if compat:
            candidate["config"]["import_mode"]="compatibility"
            candidate["config"]["wheel_source"]="native"
        try:
            candidate,_,notes=preflight(candidate,retry=retry,source_only=True)
            changes=notes+apply_verified(candidate,ui.doc,ui.data)
        except (ValueError,OSError) as exc:
            self.notify("Review required. "+str(exc))
            return
        if compat:
            changes.append("Compatibility configuration")
        if retry:
            changes.append("Remeasured wheel positions")
        before=deepcopy((ui.p["config"],ui.p["fit"]))
        after=(candidate["config"],candidate["fit"])
        if not changes or before==after:
            self.notify("No safe fixes found. Your settings are unchanged.")
            return
        ui.restore_setup(after)
        ui.sync()
        ui.edits.append(("setup",before,deepcopy(after)))
        ui.redos.clear()
        self.undo.setEnabled(True)
        self.notify("Changes applied. Choose Restore original to undo.")
        self.info.setToolTip("\n".join(changes))
        ui.say("Applied changes\n"+"\n".join(changes))
        self.recheck(changes)

    def restore(self):
        ui=self.ui
        ui.restore_setup(deepcopy(self.original))
        del ui.edits[self.initial_depth:]
        ui.redos[:]=self.original_redos
        ui.sync()
        self.undo.setEnabled(False)
        self.notify("Original settings restored.")
        self.recheck()

    def recheck(self,changes=None):
        # Do not keep a stale, enabled build control after an interrupted check.
        self.compile.setEnabled(False)
        self.install.setEnabled(False)
        # A modal review owns its own progress strip. Otherwise Cancel would
        # be hidden behind the dialog, while edits remained active mid-read.
        report=collect(self.ui,self if self.isVisible() else None)
        if report is None:
            self.report=None
            self.reject()
            return
        self.report=report
        if changes:
            self.report["applied"]=changes
        self.refresh()

    def export_support(self):
        from support_report import preview
        preview(self.ui, self.report.get("issues", []))

    def export_details(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save detailed diagnostics locally",
            str(workspace_paths.location(HOME) / (self.ui.p["model"] + "-diagnostics.json")), "JSON (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        try:
            target = Path(path)
            if target.suffix.lower() != ".json":
                raise ValueError("Choose a new .json filename.")
            detail = json.dumps(self.report, indent=2, ensure_ascii=False)
            with target.open("x", encoding="utf-8") as file:
                file.write(detail + "\n")
            self.notify("Detailed diagnostics saved locally. Review before sharing.")
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Could not save detailed diagnostics", str(exc))

    def build(self,install=False):
        if self.compile.isEnabled():
            self.accept()
            self.ui.build(install)


def diagnostics(ui, fresh=False):
    ui.sync()
    report=collect(ui)
    if report is None:
        return
    window=ImportReview(ui,report)
    try:
        if (fresh and not window.original[1] and window.compile.isEnabled() and not ui.source_profile
                and ui.p["config"].get("import_mode","auto")=="auto"):
            window.apply()
            if window.report is None:
                return
        window.exec()
    finally:
        window.deleteLater()
