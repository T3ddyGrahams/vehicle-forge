"""Studio's own local dependencies. This page never discovers game installations."""
from importlib import import_module, metadata
import subprocess
import sys
import traceback

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget, QPlainTextEdit)
from tools import bootstrap, reader_policy, setup_sources
from tools.build_preflight import python_version
from resource_dialog import Work

MODULES = {"pyside6-essentials":"PySide6.QtOpenGLWidgets", "shiboken6":"shiboken6",
           "pyopengl":"OpenGL.GL", "numpy":"numpy", "pillow":"PIL.Image", "mmh3":"mmh3",
           "zstandard":"zstandard", "zopfli":"zopfli.zlib"}
COST = ("Only for a developer build without the verified encoder. Rust 1.95 or newer, Cargo, "
        "the Microsoft x64 linker and a Windows SDK are required for a first build. "
        "Missing tools can take several GB. The previous full setup used about 7 GB. "
        "The exact download depends on your PC. Review Microsoft’s license and Windows approval "
        "prompt if shown. You can keep editing without installing.")
DETAILS = ("Python 3.12.10 from python.org when needed (10.6 MiB). "
           "The eight Python 3.12 downloads from pypi.org total about 102 MiB. "
           "The private runtime, editor and cached archives used about 413 MiB on the test PC. "
           "Other versions can differ. PyPI wheel cache in "
           "the selected workspace under Studio/wheels\n"
           "Compiler inputs are locked in compiler/texture_dictionary/Cargo.lock. "
           "Compiler files use the selected workspace under Compiler.\n"
           + "\n".join(url+"\nSHA-256 "+pin for url,pin in setup_sources.TOOLS.values())
           + "\n" + "\n".join(f"https://pypi.org/project/{name}/{version}/  SHA-256 {pin}"
                              for name,version,pin in bootstrap.pins()))


def checks():
    rows = []
    def check(group, title, note, feature, probe):
        try:
            detected = probe()
            state = "Installed" if detected else "Missing"
            details = ""
        except (ModuleNotFoundError, metadata.PackageNotFoundError):
            detected, state, details = "", "Missing", ""
        except Exception:
            detected, state, details = "", "Check failed", traceback.format_exc()
        rows.append((group, title, note, feature, detected, state, details))
    check(0, "Python", "Editor · CPython 3.12–3.15 x64", "core", python_version)
    for name, pin, _ in bootstrap.pins():
        def probe():
            found = metadata.version(name)
            if found != pin:
                raise ValueError(f"{name} {found} detected, {pin} required")
            import_module(MODULES[name.lower()])
            return found
        check(0, name, "Editor · requires "+pin, "core", probe)
    def encoder():
        if setup_sources.encoder_ready():
            return "x64 · images only" if setup_sources.image_only() else "x64"
        if setup_sources.encoder_path().exists():
            raise ValueError("The cached compiler failed integrity or capability checks.")
        return ""
    check(1, "Vehicle compiler", "Texture encoding for new vehicles. Included in the Windows x64 source ZIP.", "build", encoder)
    check(2, "GTA V reader", "Legacy and Enhanced YFT/YTD · included with Studio.",
          "reader", reader_policy.included)
    return rows


def label(value, *, bold=False, muted=False):
    item = QLabel(value)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    font = item.font()
    font.setBold(bold)
    item.setFont(font)
    if muted:
        item.setStyleSheet("color:#a7bac5")
    return item


class SystemPage(QWidget):
    status = Signal(str)
    complete = Signal()

    def __init__(self, parent, feature=None):
        super().__init__(parent)
        self.feature = feature
        self.job = None
        self.build = QCheckBox("Include vehicle compiler")
        self.build.setChecked(feature == "build")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20,16,20,16)
        head = QHBoxLayout()
        outer.addLayout(head)
        self.summary = label("Components", bold=True)
        head.addWidget(self.summary, 1)
        self.retry = QPushButton("Check again")
        self.retry.clicked.connect(self.refresh)
        head.addWidget(self.retry)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll, 1)
        self.progress = label("")
        self.status.connect(self.progress.setText)
        outer.addWidget(self.progress)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(120)
        self.detail.hide()
        outer.addWidget(self.detail)
        foot = QHBoxLayout()
        outer.addLayout(foot)
        show = QPushButton("Details")
        show.setCheckable(True)
        show.toggled.connect(self.detail.setVisible)
        show.setToolTip("View versions, download sources and file checks.")
        foot.addWidget(show)
        foot.addStretch()
        foot.addWidget(self.build)
        self.bulk = QPushButton("Install missing components")
        foot.addWidget(self.bulk)
        self.bulk.hide()
        self.bulk.clicked.connect(self.install_selected)
        self.build.toggled.connect(self.count)
        self.rows = []
        self.failure = ""
        self.refresh()

    def refresh(self):
        if self.job:
            return
        self.start("Checking Studio requirements…", checks, self.checked)

    def start(self, message, task, callback):
        if self.job:
            return
        self.progress.setText(message)
        for obj in (self.retry, self.scroll, self.bulk, self.build):
            obj.setEnabled(False)
        self.job = Work(self, task)
        self.job.finished.connect(callback)
        self.job.start()

    def finished(self):
        work,self.job = self.job,None
        work.deleteLater()
        for obj in (self.retry, self.scroll, self.bulk, self.build):
            obj.setEnabled(True)
        if work.error:
            self.failure = work.diagnostics
            self.detail.setPlainText(DETAILS+"\n"+self.failure)
            reason = str(work.error).splitlines()[0] if str(work.error).splitlines() else "Check your files and retry."
            self.progress.setText("Setup stopped. " + reason[:165] + " See Details.")
        return work

    def checked(self):
        work = self.finished()
        if work.error:
            return
        self.rows = work.result
        pane = QWidget()
        lay = QVBoxLayout(pane)
        lay.setSpacing(10)
        details = []
        for group, title in enumerate(("Studio", "Vehicle compiler", "GTA V import")):
            if self.feature and group != (1 if self.feature=="build" else 2):
                continue
            items = [r for r in self.rows if r[0]==group]
            if not items:
                continue
            missing = [r for r in items if r[5] != "Installed"]
            details.append(title)
            for _,name,note,feature,version,state,info in items:
                details.append(f"{name}  {version or state}  {note}\n{info}")
            row = QHBoxLayout()
            lay.addLayout(row)
            row.addWidget(label(title, bold=True), 1)
            state = ("Check failed" if any(r[5]=="Check failed" for r in missing) else
                     "Missing" if missing else "Installed")
            status = label(state)
            status.setObjectName("error" if missing else "success")
            row.addWidget(status)
            if group==1 and any("images only" in r[4] for r in items):
                lay.addWidget(label("This compiler supports images only.", muted=True))
            if group==2:
                reader = reader_policy.BUILTIN+" "+reader_policy.archive_status()
                details.append(reader)
                if missing:
                    lay.addWidget(label("Extract the complete Studio ZIP again.", muted=True))
                elif self.feature:
                    lay.addWidget(label("Supports unencrypted Legacy and Enhanced vehicles.", muted=True))
            if group==1 and missing:
                details.append(COST)
                lay.addWidget(label("Developer tools may need about 7 GB. Review any Microsoft license and "
                                    "Windows approval prompts. You can keep editing.", muted=True))
                if setup_sources.build_id() in setup_sources.LOCAL_BUILDS:
                    reuse = QPushButton("Use verified local compiler…")
                    reuse.clicked.connect(self.select_compiler)
                    lay.addWidget(reuse)
            for _,name,note,feature,version,state,info in missing:
                if feature=="reader":
                    continue
                line = QHBoxLayout()
                lay.addLayout(line)
                if feature=="core":
                    line.addWidget(label(name), 1)
                action = QPushButton({"build":"Set up vehicle compiler"}
                                     .get(feature,"Retry" if info else "Download && install"))
                action.setToolTip(note)
                action.clicked.connect(lambda _,f=feature:self.install([f]))
                line.addWidget(action)
        details.extend((DETAILS, self.failure))
        lay.addStretch()
        self.scroll.setWidget(pane)
        self.detail.setPlainText("\n".join(details))
        self.count()
        self.progress.setText(getattr(self,"notice",""))

    def count(self):
        features = ["core"] + (["build"] if self.build.isChecked() else [])
        required = [r for r in self.rows if r[3] in features]
        passed = sum(r[5]=="Installed" for r in required)
        shown = [r for r in self.rows if not self.feature or r[3]==self.feature]
        self.summary.setToolTip(f"{sum(r[5]=='Installed' for r in shown)} of {len(shown)} checks passed")
        self.build.setVisible(not self.feature and any(r[3]=="build" and r[5]!="Installed" for r in self.rows))
        self.bulk.setVisible(not self.feature and passed < len(required))

    def select_compiler(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose your previously built vehicle compiler",
                                              "", "Vehicle compiler (*.exe)")
        if path:
            def recover():
                setup_sources.reuse_encoder(path)
                return ["build"]
            self.start("Verifying local compiler…", recover, self.installed)

    def install_selected(self):
        wanted = {"core"} | ({"build"} if self.build.isChecked() else set())
        self.install(sorted({r[3] for r in self.rows if r[3] in wanted and r[5]!="Installed"}))

    def install(self, features):
        def execute():
            if "core" in features:
                self.status.emit("Checking the editor cache and repairing missing requirements…")
                result = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(bootstrap.ROOT/"tools/bootstrap.py"),
                                         "--repair"], capture_output=True, creationflags=setup_sources.HIDDEN)
                if result.returncode:
                    raise ValueError(result.stdout.decode("utf8","replace")[-1500:])
            if "build" in features:
                setup_sources.prepare_encoder(install=True, progress=self.status.emit)
            return features
        self.start("Checking installed tools…",execute,self.installed)

    def installed(self):
        work = self.finished()
        if work.error:
            return
        self.failure = ""
        self.notice = ("Close Studio and reopen the launcher to use repaired files." if "core" in work.result
                       else "Setup complete.")
        if self.feature:
            self.complete.emit()
        else:
            self.refresh()


class FeatureSetup(QDialog):
    def __init__(self, parent, feature):
        super().__init__(parent)
        self.setWindowTitle("Set up vehicle compiler" if feature=="build" else "GTA V Import")
        self.resize(760,470)
        layout = QVBoxLayout(self)
        self.page = SystemPage(self, feature)
        layout.addWidget(self.page)
        self.page.complete.connect(self.accept)
        close = QPushButton("Continue editing")
        close.clicked.connect(self.reject)
        layout.addWidget(close)

    def reject(self):
        if not self.page.job:
            super().reject()


def offer_compiler(parent):
    return setup_sources.encoder_ready() or bool(FeatureSetup(parent,"build").exec() and setup_sources.encoder_ready())
