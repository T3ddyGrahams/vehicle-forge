"""Support exports are positive projections. Raw paths, exception text and files never enter a report."""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from vehicle_runtime import app_release as release

EVENTS = {
    "checksum": "verification mismatch", "signature": "signature check", "winerror 2": "missing file",
    "permission": "access denied", "not enough": "capacity", "disk full": "storage full",
    "project inputs passed": "source validated", "missing texture": "texture missing",
    "unsupported": "unsupported input", "missing": "missing prerequisite", "invalid": "invalid input",
    "failed": "operation failed", "error": "error", "warning": "warning", "cancel": "cancelled",
    "succeeded": "success",
}
AREAS = ("import", "runner", "installation", "install", "compiler", "compil", "shader", "texture",
         "renderer", "material", "lighting", "donor", "runtime", "package", "update", "archive", "startup")
FAMILIES = ("VODKA Continued", "VODKA", "LARP More Better", "LMB", "Darner", "Suspect",
            "PascalVODKA", "Tequila", "LARP City")


def known(value, choices, default="unknown"):
    return next((choice for choice in choices if type(choice) is type(value) and choice == value), default)


def events(value, depth=0):
    if depth > 5:
        return
    if isinstance(value, dict):
        for v in list(value.values())[:40]:
            yield from events(v, depth+1)
    elif isinstance(value, (tuple, list)):
        for v in value[-80:]:
            yield from events(v, depth+1)
    elif isinstance(value, (str, BaseException)):
        line = str(value)[:4000].casefold()
        for token, label in EVENTS.items():
            if token in line:
                # Prefer the operation in the message over category words in a later path.
                area = min((name for name in AREAS if name in line), key=line.index, default="")
                area = {"compil": "compilation"}.get(area, area)
                yield label if label.startswith(area) else (area+" "+label).strip()
                break
        if isinstance(value, BaseException):
            yield from events(value.__cause__ or value.__context__, depth+1)


def numeric(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}", value) else "unknown"


def environment():
    from importlib.metadata import version, PackageNotFoundError
    deps = {}
    for name in ("PySide6-Essentials", "PyOpenGL", "numpy", "pillow", "zstandard"):
        try:
            deps[name] = numeric(version(name))
        except PackageNotFoundError:
            deps[name] = "unknown"
    return dict(python=numeric(platform.python_version()), packages=deps,
                architecture="x64" if sys.maxsize > 2**32 and platform.machine().lower() in
                ("amd64", "x86_64") else "other", windows=numeric(platform.version()) if os.name == "nt" else None)


def hardware():
    if os.name != "nt":
        return {}
    # Local WMI only. Reconstruct known model tokens instead of copying vendor strings.
    ps = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    code = ("$c=Get-CimInstance Win32_Processor|Select-Object -First 1;"
            "$g=Get-CimInstance Win32_VideoController|Select-Object -First 1;"
            "$m=Get-CimInstance Win32_OperatingSystem;"
            "@($c.Name,$g.Name,$g.DriverVersion,$m.TotalVisibleMemorySize,$m.FreePhysicalMemory)|ConvertTo-Json -Compress")
    try:
        raw = subprocess.check_output([str(ps), "-NoProfile", "-NonInteractive", "-Command", code],
                                      timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
                                      stderr=subprocess.DEVNULL)
        cpu, gpu, driver, ram, free = json.loads(raw.decode("ascii", "ignore"))
        def token(value, pattern):
            m = re.search(pattern, str(value), re.I)
            return m[0] if m else "unknown"
        return dict(cpu=token(cpu, r"\b(?:Ryzen [3579] \d{4,5}(?:X3D|[HXUGS]{1,2})?|"
                              r"i[3579][ -]\d{4,5}(?:KF|[KHFXU]{1,2})?|Ultra [579] \d{3}[A-Z]?)\b"),
                    graphicsAdapter=token(gpu, r"\b(?:(?:RTX|GTX|RX) \d{3,5}(?: Ti| XT| XTX| SUPER)?|"
                                          r"Arc [AB]\d{3}|UHD Graphics \d{3}|Radeon \d{3}M)\b"),
                    driver=numeric(driver), memoryMiB=int(ram)//1024, freeMiB=int(free)//1024)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return {}


def version_facts(ui):
    from vehicle_runtime import player
    facts = dict(editor=release.VERSION, channel=known(ui.prefs.value("updates/channel", release.default_channel()),
                 release.CHANNELS), runtimeRequired=player.FORGE_VERSION,
                 distribution=getattr(ui, "distribution_label", "Development / unverified"),
                 compiler=release.VERSION, renderer="OpenGL", **environment())
    view = getattr(ui, "view", None)
    if view and view.isValid() and view.context():
        fmt = view.context().format()
        facts.update(openGL=f"{fmt.majorVersion()}.{fmt.minorVersion()}", samples=max(0, fmt.samples()),
                     depthBits=fmt.depthBufferSize(), renderer="OpenGL ES" if view.context().isOpenGLES() else "OpenGL")
    return facts


def project_facts(ui):
    p, doc = getattr(ui, "p", None) or {}, getattr(ui, "doc", None) or {}
    if not p:
        return {}
    gta = p.get("gta5") or {}
    kind = "GTA V" if gta else known(Path(str(p.get("source", ""))).suffix.lower(), (".glb", ".gltf"))
    donor = p.get("donorSelection") or {}
    lods = gta.get("sourceLODs") or []
    lights = getattr(getattr(ui, "lighting", None), "tree_items", {}) or {}
    assignments = p.get("config", {}).get("lighting", {}).get("changes") or {}
    panel = getattr(ui, "lighting", None)
    from collections import Counter
    coverage = Counter(fn for key in getattr(panel, "prims", {}) for fn in panel.functions_for(key))
    from lighting_panel import FUNCTIONS
    supported = {k: coverage[k] for k in FUNCTIONS if coverage[k]}
    source_lights = gta.get("sourceLights") or []
    return dict(format=kind, meshes=len(doc.get("meshes", [])), materials=len(doc.get("materials", [])),
                textures=len(doc.get("textures", [])), missingTextures=len(gta.get("missingTextures", [])),
                buffersBytes=sum(b["byteLength"] for b in doc.get("buffers", []) if type(b.get("byteLength")) is int
                                 and 0 <= b["byteLength"] < 2**40),
                sourceLights=len(source_lights) if isinstance(source_lights, (list, dict)) else None,
                assignedLighting=supported, lightingRows=len(lights), manualAssignments=len(assignments) if isinstance(assignments, (list, dict)) else None,
                lodCount=len(lods) if isinstance(lods, (list, dict)) else None,
                donorFit=known(donor.get("confidence"), ("High", "Medium", "Low", "high", "medium", "low")),
                validation=known(getattr(ui, "validation", None), ("Validated", "Modified", "Failed")))


def summarize(host, lines, issues=()):
    label = str(host.get("name", "")).lower()
    family = next((name for name in FAMILIES if label.startswith(name.lower())), "unknown")
    reported = numeric(host.get("version"))
    if family == "unknown" or (reported.count(".") == 3 and all(int(part) <= 255 for part in reported.split("."))):
        reported = "unknown"
    method = ("native mods" if host.get("native_bound") else "private player" if host.get("original_vfs")
              else "startup adapter" if host.get("abi") == 1 else "unknown")
    from vehicle_runtime import player
    runtime = ("Vise Forge "+player.FORGE_VERSION if host.get("layered_vfs") and host.get("pairing_status") == "verified"
               else "VISE 0.9.7" if host.get("original_vfs") and host.get("pairing_status") == "verified" else "unknown")
    return json.dumps({
        "runtimeChecked": runtime, "schema": 2, "editor": release.VERSION, "runner": family, "version": reported,
        "integration": method, "compatibility": known(host.get("compatibility"), ("Experimental", "Verified", "Compatible")),
        "dependencies": known(host.get("dependency_status"), ("missing", "no-profile", "available", "unavailable")),
        "pairing": known(host.get("pairing_status"), ("verified", "approved", "missing", "mismatch", "not-authorized")),
        "setupReady": bool(host) and host.get("error") == "" and not host.get("installation_issue"),
        "issues": [known(i.get("severity"), ("Blocking", "Error", "Warning", "Info")) for i in issues[:100]
                   if isinstance(i, dict)],
        "recentEvents": list(events(lines))[-30:],
        "validationEvents": list(events(issues))[-20:],
    }, indent=2)


def text_report(report):
    labels = {"editor": "Studio", "runtimeRequired": "Vise Forge required", "runtimeChecked": "Checked runtime",
              "version": "Runner version", "architecture": "Architecture", "setupReady": "Setup ready",
              "windows": "Windows", "python": "Python", "openGL": "OpenGL", "cpu": "CPU", "graphicsAdapter": "GPU",
              "depthBits": "Depth bits", "recentEvents": "Recent events", "validationEvents": "Validation",
              "buffersBytes": "Geometry bytes", "manualAssignments": "Manual light edits", "sourceLights": "Source lights",
              "donorFit": "Donor fit", "lightingRows": "Light surfaces", "assignedLighting": "Lights", "lodCount": "LODs",
              "memoryMiB": "Memory (MiB)", "freeMiB": "Available (MiB)", "missingTextures": "Missing textures"}
    def lines(row, prefix=""):
        for key, value in row.items():
            key = labels.get(key, key[:1].upper()+key[1:])
            if isinstance(value, dict):
                yield from lines(value, prefix + key + " · ")
            elif value is not None:
                shown = ", ".join(value) if isinstance(value, list) else str(value)
                yield prefix + key + "    " + (shown or "None")
    return "Vehicle Forge Studio\n\n" + "\n".join(lines(report))


def save_report(path, data):
    if path.suffix.lower() not in (".json", ".txt"):
        raise ValueError("Choose .json or .txt")
    text = json.dumps(data, indent=2) if path.suffix.lower() == ".json" else text_report(data)
    with path.open("x", encoding="utf8") as file:
        file.write(text)


def preview(ui, issues=(), *, details=None, parent=None):
    from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QVBoxLayout, QHBoxLayout,
                                   QPlainTextEdit, QPushButton, QMessageBox, QLabel)
    from application_panel import run_task, fit
    from vehicle_runtime import runners
    logs = []
    for log in (ui.log, ui.validation_log):
        logs.extend(log.toPlainText()[-32000:].splitlines()[-36:])
    logs.extend([getattr(ui, "last_error", ""), details])
    base = dict(version_facts(ui), project=project_facts(ui))
    key = ui.runner_key
    dialog = QDialog(parent or ui)
    dialog.setWindowTitle("Export Diagnostic Report")
    layout = QVBoxLayout(dialog)
    note = QLabel("Review your system, runner and vehicle counts plus categorized recent events. "
                  "No file paths, model files, raw logs or screenshots. Nothing is uploaded.")
    note.setWordWrap(True)
    layout.addWidget(note)
    view = QPlainTextEdit("Checking local components…")
    view.setAccessibleName("Diagnostic summary")
    view.setReadOnly(True)
    layout.addWidget(view)
    row = QHBoxLayout()
    layout.addLayout(row)
    copy = QPushButton("Copy Diagnostic Summary")
    save = QPushButton("Export Diagnostic Report")
    save.setObjectName("primary")
    close = QPushButton("Close")
    for button in (copy, save, close):
        row.addWidget(button)
    copy.setEnabled(False)
    save.setEnabled(False)
    close.clicked.connect(dialog.reject)
    copy.clicked.connect(lambda: QApplication.clipboard().setText(view.toPlainText()))
    report = {}

    def write():
        name, _ = QFileDialog.getSaveFileName(dialog, "Save locally", "Vehicle-Forge-diagnostics.json",
                                                  "JSON (*.json);;Plain text (*.txt)")
        if not name:
            return
        try:
            save_report(Path(name), report)
        except (ValueError, OSError):
            QMessageBox.warning(dialog, "Could not save", "Choose a new writable .json or .txt file.")
            return
        dialog.accept()

    def collect(_):
        try:
            host = runners.inspect(key, display=True)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError):
            host = {}
        return dict(json.loads(summarize(host, logs, issues)), **base, hardware=hardware())

    def ready(data):
        report.update(data)
        view.setPlainText(text_report(report))
        save.setEnabled(True)
        copy.setEnabled(True)

    save.clicked.connect(write)
    fit(dialog, 700, 540)
    run_task(dialog, collect, ready, lambda _: view.setPlainText("Could not inspect local components."))
    dialog.exec()
    dialog.deleteLater()
