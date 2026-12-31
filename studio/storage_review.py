"""Read-only workspace inventory and explicit, content-checked cache cleanup."""
from collections import Counter, defaultdict
import hashlib
import os
from pathlib import Path
import re
import stat
import zlib

import workspace_paths
from vehicle_runtime import library, package_storage


def _group(parts):
    if (parts[0] == "Installed" or parts[0] == "Builds" and len(parts) > 1
            and parts[1].startswith(".vf-installed-") or
            parts[0] in ("Runners", "RunnerSessions") and "Installed" in parts):
        return "backups" if ".history" in parts else "installed"
    if (parts[0] == "Jobs" or any(part.startswith((".prepare-", ".vf-copy-", ".vf-build-",
            ".incoming-", ".compress-")) for part in parts)):
        return "temporary"
    if parts[0] in ("GameEnvironments", "RunnerBuilds", "Runners", "RunnerSessions"):
        return "runners"
    if parts[0] == "Builds":
        return "generated"
    if parts[0] in ("GameData", "References", "reference-v1.json"):
        return "resources"
    if parts[0] in ("VISE", "Compiler", "RunnerSources", "Studio"):
        return "dependencies"
    if parts[0] == "Projects":
        return "projects"
    return "other"


def _regular(info):
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _cache_file(path):
    """Only self-verifying generated startup streams, never shader or session caches."""
    from metadata_control import PLAIN, STORED
    if not re.fullmatch(r"[a-f0-9]{64}\.deflate", path.name):
        return None
    package_storage.ordinary_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != STORED:
        return None
    packed = path.read_bytes()
    decoder = zlib.decompressobj()
    try:
        body = decoder.decompress(packed, PLAIN*2 + 1)
    except zlib.error:
        return None
    if not decoder.eof or decoder.unused_data or hashlib.sha256(body).hexdigest() != path.stem:
        return None
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size, hashlib.sha256(packed).digest())


def inventory(home, compare=False, *, details=None, structured=False):
    """Measure the workspace only, never descend into a declared original or mods root."""
    from workspace_storage import review_locations

    root = workspace_paths.root(home)
    package_storage.ordinary_path(root)
    locations = review_locations(home, root)
    protected = {row.path for row in locations if row.path and row.kind in ("game", "runner", "native", "mods")}
    if any(root.is_relative_to(path) for path in protected):
        raise ValueError("The workspace overlaps an original installation. No files were scanned.")
    private = {row.path for row in locations if row.kind == "private"}
    tracked = {row.path for row in locations if row.path and row.path.is_relative_to(root)}
    measured = {}
    totals = Counter()
    for item in locations:
        if item.kind in ("native", "private"):
            totals[item.kind] += 1
            if item.path and not item.path.is_relative_to(root):
                totals[item.kind + "_external"] += 1
    candidates = {}
    archives = defaultdict(list)
    pending = [root]
    seen = set()
    while pending:
        for path in pending.pop().iterdir():
            if path in protected:
                continue
            info = path.lstat()
            if not _regular(info):
                totals["links"] += 1
                continue
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                if path in tracked:
                    measured[path] = "Workspace folder"
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_nlink > 1:
                if path in tracked:
                    measured[path] = "Shared file excluded"
                identity = info.st_dev, info.st_ino
                if identity in seen:
                    continue
                seen.add(identity)
                totals["shared"] += info.st_size
                continue
            if path in tracked:
                measured[path] = _measured(info.st_size) + " in workspace"
            parts = path.relative_to(root).parts
            archive = path.name.casefold() == "packs.rpf" and (
                path in private or len(parts) == 3 and parts[0] == "GameEnvironments")
            totals["total"] += info.st_size
            totals["runners" if archive else _group(parts)] += info.st_size
            if len(parts) == 2 and parts[0] == "Compression":
                signature = _cache_file(path)
                if signature:
                    candidates[path.name] = signature
                    totals["removable"] += info.st_size
            if archive:
                archives[info.st_size].append(path)
                totals["archives"] += 1
                totals["archive_bytes"] += info.st_size
                if path not in private:
                    totals["unbound_archives"] += 1
    if compare:
        from project import digest
        for paths in archives.values():
            if len(paths) > 1:
                totals["duplicates"] += len(paths) - len({digest(path) for path in paths})
    if details is not None:
        for row in _location_rows(root, locations, protected, measured):
            details.append(row if structured else "\n".join(filter(None, row)))
    return root, totals, candidates


def clear(home, root, candidates):
    """Only act on the approved preview, rechecking path, identity and content."""
    removed = 0
    with library.locked():
        if workspace_paths.root(home) != root:
            raise ValueError("Workspace changed. Review storage again.")
        for name, signature in candidates.items():
            if not re.fullmatch(r"[a-f0-9]{64}\.deflate", name) or not signature:
                raise ValueError("Check the cache preview and try again.")
            path = root/"Compression"/name
            try:
                if _cache_file(path) != signature:
                    continue
                path.unlink()
                removed += signature[3]
            except FileNotFoundError:
                continue
    return removed


def _size(size):
    return f"{size/1024**2:,.2f} MiB" if size < 1024**3 else f"{size/1024**3:,.2f} GiB"


def _measured(size):
    if size < 1024:
        return f"{size:,} bytes"
    return f"{size/1024:,.2f} KiB" if size < 1024**2 else _size(size)


def _location_rows(root, locations, protected, measured):
    captions = {
        "native": "Direct mod", "private": "Private game copy",
        "session": "Session", "mods": "Mods folder", "runner": "Original runner",
        "game": "Original game", "resource": "Resource file", "projects": "Projects",
        "store": "Installed vehicles", "builds": "Compiled packages",
    }
    descriptions = {"native": "Native mod with no private packs.rpf",
                    "private": "Fallback installation with private archive"}
    for kind, profile, path in sorted(locations, key=lambda row: row.kind not in ("native", "private")):
        if path is None:
            state = "Folder not recorded"
        elif not path.is_relative_to(root):
            state = "Outside workspace, excluded"
        elif any(path.is_relative_to(folder) for folder in protected):
            state = "Protected location, excluded"
        else:
            state = measured.get(path, "Not measured. Check path.")
        yield captions[kind], profile, state, str(path) if path else "", descriptions.get(kind, "")


def _usage_rows(sizes):
    """Only independent categories contribute to the total."""
    groups = (("Projects", "projects"), ("Installed vehicles", "installed"),
              ("Previous versions", "backups"), ("Generated vehicles", "generated"),
              ("Runners and sessions", "runners"), ("Game resources", "resources"),
              ("Studio components", "dependencies"), ("Temporary files", "temporary"),
              ("Other files", "other"))
    for name, key in groups:
        if sizes[key] or key in ("projects", "installed", "runners", "generated", "temporary"):
            yield name, key, sizes[key]


def _runner_rows(sizes, compared):
    """Subtotals and profile counts, kept out of the usage sum."""
    for name, key in (("Direct mod profiles", "native"), ("Mods outside workspace", "native_external"),
                      ("Private copies", "private"), ("Copies outside workspace", "private_external"),
                      ("Workspace archives", "archives"), ("Archives without a saved profile", "unbound_archives")):
        if sizes[key]:
            yield name, str(sizes[key])
    if sizes["archives"]:
        yield "Archive space included above", _measured(sizes["archive_bytes"])
    if compared:
        yield "Identical copies kept separate", str(sizes["duplicates"])


def storage_task(parent, message, task):
    """Modal guard against workspace switches. File enumeration and hashing run off the UI thread."""
    from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout
    from resource_dialog import Work

    class Waiting(QDialog):
        def reject(self):
            if not worker.isRunning():
                super().reject()

    dialog = Waiting(parent)
    dialog.setWindowTitle("Workspace storage")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(message))
    progress = QProgressBar()
    progress.setRange(0, 0)
    progress.setAccessibleName(message)
    layout.addWidget(progress)
    worker = Work(dialog, task)
    worker.finished.connect(dialog.accept)
    worker.start()
    dialog.exec()
    worker.wait()
    dialog.deleteLater()
    if worker.failure:
        raise worker.failure
    return worker.result


def review_previous(parent, home, prior, target, mappings=None, *, editing=False):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    import workspace_storage as storage

    def summary(title, message, preview=None):
        box = QMessageBox(parent)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.PlainText)
        box.setText(message)
        if preview:
            box.setDetailedText(preview)
        return box

    try:
        plan = storage_task(parent, "Verifying the previous workspace…",
            lambda: storage.cleanup_candidates(home, prior, target, mappings, editing=editing))
        info = (f"Previous workspace\n{prior}\n\nCurrent workspace\n{target}\n\n"
                f"Verified copies   {len(plan)}\nSpace to recover   {_measured(plan.size)}\n"
                f"Folders that may become empty   {len(plan.directories)}\nItems kept   {len(plan.retained)}")
        box = summary("Review previous workspace", info, plan.details())
        if not plan and not plan.directories:
            box.setInformativeText("Nothing can be removed safely. See details for retained items.")
            box.exec()
            return
        box.setInformativeText("Check details before removal. Changed files, game data and active resources stay in place.")
        remove = box.addButton("Remove verified copies", QMessageBox.DestructiveRole)
        keep = box.addButton("Keep originals", QMessageBox.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() != remove:
            return
        count, size, skipped = storage_task(parent, "Rechecking and removing verified copies…",
            lambda: storage.remove_verified_copies(home, prior, target, plan))
        pending = bool(skipped or plan.removed_dirs < len(plan.directories) or
                       any("Changed" in reason or "locked" in reason or "open project" in reason
                           for reason in plan.retained.values()))
        details = "\n".join(f"{p} — {why}" for p, why in plan.retained.items())
        result = (f"Removed {count} files and {plan.removed_dirs} empty folders.\n"
                  f"Recovered {_measured(size)} ({size:,} bytes).\n"
                  f"Retained {len(plan.retained)} items. "
                  + ("Cleanup pending. Review details and retry from Workspace storage." if pending
                     else "No further verified copies pending."))
        summary("Workspace cleanup", result, details).exec()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        QMessageBox.warning(parent, "Cleanup pending",
            "The active workspace is unchanged. Check the previous folder and retry.\n" + storage.message(exc))


def show_review(parent, home, *, editing=False):
    from PySide6.QtCore import QThread, QTimer, Qt
    from PySide6.QtWidgets import (QDialog, QVBoxLayout, QDialogButtonBox, QMessageBox,
                                   QHeaderView, QHBoxLayout, QLabel, QLineEdit, QTabWidget,
                                   QTreeWidget, QTreeWidgetItem, QWidget)
    import design

    class Task(QThread):
        def run(self):
            try:
                self.result = self.work()
            except Exception as exc:
                self.error = str(exc) or type(exc).__name__

    class Review(QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle("Workspace storage")
            area = self.screen().availableGeometry()
            self.resize(min(732, int(area.width() * .92)), min(620, int(area.height() * .88)))
            layout = QVBoxLayout(self)
            layout.setContentsMargins(design.L, design.M, design.L, design.M)
            layout.setSpacing(design.S)
            header = QHBoxLayout()
            self.heading = QLabel("Workspace total")
            self.total = QLabel()
            for item in (self.heading, self.total):
                item.setObjectName("head")
            header.addWidget(self.heading, 1)
            header.addWidget(self.total)
            layout.addLayout(header)

            def table(columns, title):
                widget = QTreeWidget()
                widget.setHeaderLabels(columns)
                widget.setAccessibleName(title)
                widget.setUniformRowHeights(True)
                widget.header().setStretchLastSection(False)
                for col in range(len(columns)):
                    widget.header().setSectionResizeMode(col, QHeaderView.Stretch)
                widget.header().setSectionResizeMode(len(columns) - 1, QHeaderView.ResizeToContents)
                return widget

            self.tabs = QTabWidget()
            self.details = table(["Files", "Count", "Size"], "Workspace usage")
            # Only the runner breakdown mixes profile counts with file sizes.
            self.details.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            for column in (1, 2):
                self.details.headerItem().setTextAlignment(column, Qt.AlignVCenter | Qt.AlignRight)
            self.details.itemExpanded.connect(lambda _: self.details.setColumnHidden(1, False))
            self.details.itemCollapsed.connect(lambda _: self.details.setColumnHidden(1, True))
            self.details.setIndentation(design.L)
            self.tabs.addTab(self.details, design.icon("overview"), "Usage")
            saved = QWidget()
            box = QVBoxLayout(saved)
            box.setContentsMargins(0, 0, 0, 0)
            self.locations = table(["Location", "Profile", "Usage"], "Saved locations and ownership")
            self.locations.setRootIsDecorated(False)
            box.addWidget(self.locations)
            self.path = QLineEdit(readOnly=True)
            self.path.setAccessibleName("Full path of selected location")
            self.path.setPlaceholderText("Folder not recorded")
            self.locations.currentItemChanged.connect(self.show_path)
            box.addWidget(self.path)
            self.tabs.addTab(saved, design.icon("folder"), "Saved locations")
            layout.addWidget(self.tabs)
            self.notice = QLabel()
            self.notice.setWordWrap(True)
            self.notice.setObjectName("muted")
            self.notice.setTextFormat(Qt.PlainText)
            self.notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(self.notice)
            self.cache = QLabel()
            self.cache.setAccessibleName("Space you can recover by clearing the startup cache")
            layout.addWidget(self.cache)
            self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
            self.buttons.rejected.connect(self.reject)
            layout.addWidget(self.buttons)
            self.compare = self.buttons.addButton("Compare archives", QDialogButtonBox.ActionRole)
            self.compare.setToolTip("Compare archive copies in this workspace. The files are kept separate.")
            self.compare.clicked.connect(lambda: self.scan(compare=True))
            self.clean = self.buttons.addButton("Clear cache…", QDialogButtonBox.ActionRole)
            self.clean.setToolTip("Only verified startup files can be cleared. Projects, previous versions, "
                                  "game files, saves and shader caches are kept.")
            self.clean.clicked.connect(self.confirm)
            self.previous = self.buttons.addButton("Previous workspace…", QDialogButtonBox.ActionRole)
            self.previous.clicked.connect(self.review_previous)
            self.task = Task(self)
            self.task.finished.connect(self.finished_scan)
            self.scan()

        def reject(self):
            if not self.task.isRunning():
                super().reject()

        def show_path(self, item, _previous):
            value = item.data(0, Qt.UserRole) if item else ""
            self.path.setText(value)
            self.path.setCursorPosition(0)
            self.path.setToolTip(value)

        def scan(self, compare=False, remove=False):
            self.buttons.setEnabled(False)
            self.tabs.setCurrentIndex(0)
            self.tabs.setTabEnabled(1, False)
            self.locations.clear()
            self.path.clear()
            self.details.clear()
            self.details.setColumnHidden(1, True)
            self.total.clear()
            self.notice.setText("Checking workspace files…")
            self.cache.hide()

            def work():
                removed = clear(home, self.root, self.candidates) if remove else None
                locations = []
                return (*inventory(home, compare, details=locations, structured=True), locations, compare, removed)
            self.task.error = None
            self.task.work = work
            self.task.start()

        def finished_scan(self):
            self.buttons.setEnabled(True)
            self.previous.setEnabled(False)
            self.clean.setEnabled(False)
            self.compare.setEnabled(False)
            if self.task.error:
                self.notice.setText(self.task.error)
                return
            self.root, sizes, self.candidates, locations, compared, removed = self.task.result
            self.total.setText(_measured(sizes["total"]))
            self.total.setToolTip(f"{sizes['total']:,} bytes")
            comparison = None
            for name, key, size in _usage_rows(sizes):
                item = QTreeWidgetItem(self.details, [name, "", _measured(size)])
                item.setTextAlignment(2, Qt.AlignVCenter | Qt.AlignRight)
                item.setToolTip(2, f"{size:,} bytes")
                if key == "runners":
                    for label, amount in _runner_rows(sizes, compared):
                        child = QTreeWidgetItem(item, [label, "", ""])
                        column = 1 if amount.isdecimal() else 2
                        child.setText(column, amount)
                        child.setTextAlignment(column, Qt.AlignVCenter | Qt.AlignRight)
                        child.setToolTip(0, "Original installations and files outside the workspace are excluded.")
                    item.setExpanded(compared)
                    if compared and item.childCount():
                        comparison = item.child(item.childCount()-1)
            locations.insert(0, ("Current workspace", "", "Measured", str(self.root), ""))
            for name, profile, state, path, description in locations:
                # Profile IDs stay available in details, separate from user labels.
                label = "" if re.fullmatch(r"[a-f0-9]{8}", profile) else profile
                item = QTreeWidgetItem(self.locations, [name, label, state])
                item.setData(0, Qt.UserRole, path)
                for col in range(3):
                    item.setToolTip(col, "\n".join(filter(None, (description, profile, path))))
            self.locations.setCurrentItem(self.locations.topLevelItem(0))
            self.tabs.setTabEnabled(1, True)
            self.notice.setText("Original installations, external files and links are excluded.")
            self.notice.setToolTip("Shared files excluded   " + _measured(sizes["shared"]))
            self.cache.setVisible(bool(self.candidates) or removed is not None)
            self.cache.setText(("Cleared   " + _measured(removed) + "\n" if removed is not None else "") +
                               "Removable startup cache   " + _measured(sizes["removable"]))
            self.previous.setEnabled(self.root != home)
            self.previous.setVisible(self.root != home)
            self.clean.setEnabled(bool(self.candidates))
            self.compare.setEnabled(sizes["archives"] > 1 and not compared)
            self.compare.setVisible(sizes["archives"] > 1 and not compared)
            if comparison is not None:
                # The cache notice can resize the viewport after this scan.
                index = self.details.indexFromItem(comparison)
                QTimer.singleShot(0, self, lambda: self.details.scrollTo(index, QTreeWidget.PositionAtCenter))

        def review_previous(self):
            from PySide6.QtWidgets import QInputDialog
            from workspace_cleanup import previous
            choices = list(map(str, previous(home)))
            if not choices:
                return
            choice, ok = (choices[0], True) if len(choices) == 1 else QInputDialog.getItem(
                self, "Previous workspace", "Review copies in", choices, editable=False)
            if ok:
                review_previous(self, home, Path(choice), self.root, editing=editing)
                self.scan()

        def confirm(self):
            answer = QMessageBox(self)
            answer.setWindowTitle("Clear startup cache")
            answer.setTextFormat(Qt.PlainText)
            amount = sum(value[3] for value in self.candidates.values())
            answer.setText(f"Clear {_measured(amount)} of startup cache?")
            answer.setInformativeText("Only verified cache files will be removed. The next launch may take longer.")
            answer.setDetailedText("\n".join(str(self.root/"Compression"/n) for n in self.candidates))
            answer.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            answer.setDefaultButton(QMessageBox.Cancel)
            if answer.exec() == QMessageBox.Yes:
                self.scan(remove=True)

    Review().exec()
