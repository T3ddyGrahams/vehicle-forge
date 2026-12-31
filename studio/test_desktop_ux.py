"""GUI boundary tests. No host configuration or original files required."""
import io
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

# Discovery imports main as a module, bypassing Studio's normal driver setup.
# Keep the real viewport on the same renderer as the Windows CI launch check.
if os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true":
    from preview_backend import configure
    os.environ.setdefault("QT_OPENGL", "software")
    configure()

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox
import main
from activity import shareable, read_task, CancelledError
from project import save
from first_launch import first_run

EXAMPLE = main.ROOT / "examples/kiri86/kiri86.glb"


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for obj in [patch("main._verify_offline", True), patch("workspace.HOME", self.root),
                    patch("studio_library.HOME", self.root),
                    patch("document_loader.HOME", self.root),
                    patch("document_loader.project_directory", return_value=self.root)]:
            obj.start()
            self.addCleanup(obj.stop)
        self.ui = main.Studio()
        self.ui.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.ui.deleteLater)

    def test_duplicate_project_id_is_not_presented_as_two_installations(self):
        from vehicle_runtime.studio_history import key_for
        ui = self.ui
        paths = [self.root / (str(i)+".vehicle") for i in range(2)]
        for path in paths:
            save(path, {"model":"test_id", "name":"Test", "source":"test.glb"})
        ui.packages = [{"modelId":"test_id","identity":{"version":"1"}}]
        ui.package_states = {"test_id":"Installed"}
        with patch("studio_library.project_paths", return_value=paths), \
             patch("studio_library.studio_history.owns",
                   side_effect=lambda base,m,p,r:p==key_for(paths[0])):
            ui.landing.reload()
            ui.landing.show_installed()
            self.assertEqual(ui.landing.list.topLevelItemCount(),1)
            item = ui.landing.list.topLevelItem(0)
            self.assertEqual(item.data(0,Qt.UserRole)[3],paths[0])
            ui.landing.filter.setCurrentIndex(0)
            self.assertEqual(ui.landing.list.topLevelItemCount(),2)
            self.assertTrue(any("unlinked" in ui.landing.list.topLevelItem(i).text(2) for i in range(2)))

    def test_older_glass_hint_requires_a_linked_project(self):
        from glass_attributes import STREAM_REVISION
        from vehicle_runtime.studio_history import key_for
        ui = self.ui
        linked,other = self.root/"linked.vehicle",self.root/"other.vehicle"
        for path in (linked,other):
            save(path,dict(model="test_id",name="Test",source="test.glb"))
        installed = self.root/"Installed"
        manifest = installed/"test_id"/"package.json"
        manifest.parent.mkdir(parents=True)
        package = dict(modelId="test_id",identity=dict(version="1",name="Test",manufacturer="Forge"),
                       nativeArticulation=dict(glassStreams=1))
        save(manifest,package)
        ui.packages = [package]
        ui.package_states = {"test_id":"Installed"}
        library = ui.landing
        def select(path):
            tree = library.list
            items = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
            item, = (i for i in items if i.data(0,Qt.UserRole)[3]==path)
            tree.setCurrentItem(item)
            return library.detail.text()

        with (patch("studio_library.project_paths",return_value=[linked,other]) as projects,
              patch("studio_library.studio_history.owns",side_effect=lambda base,m,p,r:p==key_for(linked)),
              patch.object(ui,"package_library",return_value=installed),
              patch.object(ui,"open",return_value=True) as opened,
              patch.object(ui,"build") as build):
            library.reload()
            ui.resize(760,410)
            ui.show()
            self.addCleanup(ui.hide)
            self.app.processEvents()
            self.assertNotIn("older glass",select(other))
            self.assertIn("older glass",select(linked))
            self.assertTrue(library.detail.isVisible())
            self.assertIn("Update vehicle",library.detail.toolTip())
            self.assertEqual(library.compile.text(),"Update vehicle")
            opened.assert_not_called()
            build.assert_not_called()
            library.open.click()
            opened.assert_called_once_with(linked)
            build.assert_not_called()
            library.compile.click()
            build.assert_called_once_with(True)
            for stream in (2,3):
                package["nativeArticulation"] = dict(glassStreams=stream)
                library.reload()
                self.assertIn("older glass or lamp",select(linked))
            for value in (None,True,0,"1",STREAM_REVISION,STREAM_REVISION+1):
                with self.subTest(streams=value):
                    package["nativeArticulation"] = {} if value is None else dict(glassStreams=value)
                    library.reload()
                    self.assertNotIn("older glass",select(linked))
            package["nativeArticulation"] = dict(glassStreams=1)
            projects.return_value = []
            library.reload()
            self.assertNotIn("older glass",select(None))
            self.assertFalse(library.compile.isEnabled())

    def test_runner_exit_clears_session_and_reports_graphics_failure(self):
        from vehicle_runtime import package_status, runners, reference_host
        save(self.root/"studio-active.json",dict(pid=123,stamp=9))
        save(self.root/"multi-host.json",dict(root=str(self.root)))
        log=self.root/"studio-session.log"
        log.write_bytes(b"Error: VODKA could not initialize Direct3D 12 (0x887A0004).")
        ui=self.ui
        ui.work=self.root
        with (patch.object(runners,"directory",return_value=self.root),
              patch.object(reference_host,"session_log_path",return_value=log),
              patch.object(package_status,"process_stamp",side_effect=[9,10]),
              patch.object(ui,"refresh") as refresh):
            self.assertIsNone(ui.watch_session(124))
            timer=ui.watch_session(123)
            timer.timeout.emit()
            refresh.assert_not_called()
            timer.timeout.emit()
            self.assertFalse(timer.isActive())
            refresh.assert_called_once()
            self.assertIn("Direct3D 12",ui.activity.label.text())
            self.assertIn("studio-session.log",ui.activity.details)

    def test_virtual_display_backend_respects_manual_selection(self):
        from preview_backend import needs_software
        virtual = "VirtualBox Graphics Adapter (WDDM)"
        self.assertTrue(needs_software(None, virtual))
        self.assertFalse(needs_software("desktop", virtual))
        self.assertFalse(needs_software(None, "Discrete GPU"))
        self.assertTrue(needs_software("software", "Discrete GPU"))

    def test_missing_donor_recovers_to_source_and_offers_setup(self):
        ui = self.ui
        self.assertTrue(ui.open(EXAMPLE.with_suffix(".vehicle")))
        real = main.scene
        def fitted(*args, **kwargs):
            if args[3]:
                raise ValueError("Missing game files")
            return real(*args, **kwargs)
        with patch("main.scene", fitted):
            for level in (1, 2, 3):
                ui.set_lod(level)
                self.assertEqual(ui.lod.currentIndex(), 0)
                self.assertTrue(ui.view.parts)
                self.assertIn("Missing game files", ui.activity.details)
                self.assertEqual(ui.activity.retry.text(), "Runner setup")

    def test_small_desktop_keeps_all_sections_and_viewport_toggle(self):
        ui = self.ui
        ui.resize(760, 410)
        ui.show()
        self.addCleanup(ui.hide)
        self.app.processEvents()
        self.assertTrue(ui.open(EXAMPLE.with_suffix(".vehicle")))
        self.assertTrue(ui.section_picker.isVisible())
        self.assertTrue(ui.left.isHidden())
        ui.section_picker.activated.emit(5)
        self.assertEqual(ui.nav.currentRow(), 5)
        ui.show_hierarchy()
        self.assertTrue(ui.left.isVisible())
        ui.nav.setCurrentRow(2)
        self.assertTrue(ui.inspector.isVisible())
        ui.full_view()
        self.assertTrue(ui.inspector.isHidden())
        ui.full_view()
        self.assertTrue(ui.inspector.isVisible())
        ui.resize(1280, 680)
        self.app.processEvents()
        self.assertTrue(ui.left.isVisible())
        self.assertTrue(ui.section_picker.isHidden())

    def test_obj_import_preserves_seams_indices_and_editable_glb(self):
        from import_dialog import auto_import
        from glb_geometry import rows, read_geometry_source
        from vehicle_scene import collect
        path = self.root / "sample.OBJ"
        obj = """o panel
v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
vt 0 0
vt 1 0
vt 1 1
vt 0 1
vt 0.25 0.5
vn 0 0 2
f 1/1/1 2/2/1 3/3/1
f -4/-1/-1 -2/3/1 -1/4/1
"""
        path.write_text(obj)
        self.assertTrue(auto_import(self.ui, path))
        project = self.ui.path
        generated = Path(self.ui.p["source"])
        self.assertEqual(generated, project.parent / "sample.glb")
        self.assertEqual(path.read_text(), obj)
        doc, blob = read_geometry_source(generated)
        self.assertEqual(doc["nodes"][0]["name"], "panel")
        prim = doc["meshes"][0]["primitives"][0]
        self.assertEqual(rows(doc, blob, prim["indices"], "SCALAR", (5125,)),
                         [(0,), (1,), (2,), (3,), (2,), (4,)])
        doc["nodes"].extend({"name":"wheel_"+corner} for corner in ("lf","rf","lr","rr"))
        doc["scenes"][0]["nodes"].extend([1, 2, 3, 4])
        _, bodies = collect(doc, blob, {})
        positions, normals, uv, indices, _, _ = bodies[0]
        self.assertEqual(positions[0], positions[3])
        self.assertEqual(normals, [(0, 0, 1)]*5)
        self.assertEqual(uv[0], (0, 1))
        self.assertEqual(uv[3], (.25, .5))
        self.assertEqual(indices, [0, 1, 2, 3, 2, 4])
        path.unlink()
        self.assertTrue(self.ui.open(project, confirmed=True))

    def test_invalid_obj_does_not_create_project_or_follow_material_paths(self):
        from import_dialog import auto_import
        path = self.root / "bad.obj"
        for text, problem in (("mtllib ../external.mtl", "materials"), ("usemtl body", "materials"),
                              ("f 0/1/1 1/1/1 2/2/2", "index"), ("f 1 2 3", "position/UV"),
                              ("vn 0 0 0", "zero normal"), ("v nan 2 3", "finite")):
            path.write_text(text)
            before = list(self.root.iterdir())
            with patch.object(self.ui.activity, "failed") as failed:
                self.assertFalse(auto_import(self.ui, path))
                self.assertIn(problem, str(failed.call_args.args[1]))
                self.assertEqual(before, list(self.root.iterdir()))

    def test_drop_glb_has_no_review_and_creates_distinct_saved_documents(self):
        from import_dialog import auto_import
        with patch("main.DonorDialog", side_effect=AssertionError), patch("import_dialog.diagnostics", side_effect=AssertionError):
            self.assertTrue(auto_import(self.ui, EXAMPLE))
            first = self.ui.path
            self.assertTrue(first.is_file())
            data = first.read_bytes()
            self.assertTrue(self.ui.confirm_leave())
            self.assertTrue(auto_import(self.ui, EXAMPLE))
            self.assertNotEqual(first, self.ui.path)
            self.assertEqual(first.read_bytes(), data)
            self.assertTrue(self.ui.open(first))
            self.assertFalse(self.ui.guides.isChecked())
            self.ui.navigate(5)
            self.assertTrue(self.ui.guides.isChecked())
            self.ui.navigate(0)
            self.assertFalse(self.ui.guides.isChecked())
            self.ui.navigate(5)
            self.ui.guides.click()
            self.ui.navigate(4)
            self.assertFalse(self.ui.guides.isChecked())

    def test_new_archive_keeps_local_geometry_and_synchronized_defaults(self):
        import json
        from gta5_import import save_import_defaults
        target=self.root/"import.vehicle"
        ui=Mock(path=target, saved="{}", p={"source":str(self.root/"vehicle.glb"), "config":{}})
        ui.sync.side_effect=lambda:ui.p["config"].update(apply_seat_anchors=True)
        save_import_defaults(ui,target)
        self.assertEqual(json.loads(ui.saved),ui.p)
        self.assertEqual(json.loads(target.read_text())["source"],"vehicle.glb")
        self.assertTrue(json.loads(target.read_text())["config"]["apply_seat_anchors"])
        ui.path=self.root/"other.vehicle"
        ui.p["model"]="other"
        save_import_defaults(ui,target)
        self.assertNotIn("model",json.loads(target.read_text()))

    def test_failed_or_cancelled_read_keeps_document(self):
        self.ui.open(EXAMPLE.with_suffix(".vehicle"))
        original = self.ui.p
        self.assertFalse(self.ui.open(self.root/"missing.glb"))
        self.assertIs(self.ui.p, original)
        QTimer.singleShot(0,self.ui.activity.cancel.click)
        with self.assertRaises(CancelledError):
            read_task(self.ui,"Reading",lambda:time.sleep(.07))
        self.assertTrue(self.ui.stack.isEnabled())
        self.assertFalse(self.ui.reading)
        self.assertIs(self.ui.p, original)

    def test_existing_ready_profile_does_not_open_setup(self):
        with patch("vehicle_runtime.runners.require"), patch("vehicle_runtime.runners.inspect"), \
                patch("vehicle_runtime.runners.target_conflict",return_value=""), \
                patch("runner_setup.resources",return_value=("data","")), patch.object(self.ui,"runner_dialog") as setup:
            first_run(self.ui)
            setup.assert_not_called()
            self.assertTrue(self.ui.prefs.value("setupCompleted",type=bool))

    def test_restore_menu_keeps_interrupted_selection_and_requires_review(self):
        ui = self.ui
        label = "Interrupted installation · Example"
        record = dict(folder=".previous-example", history=True, model="example",
                      interrupted=True, revision="a"*64)
        action = next(a for a in ui.menus["Build"].actions() if a.text().startswith("Restore previous vehicle"))
        # Check the offline guard without leaving a modal dialog waiting in CI.
        with patch("vehicle_runtime.platform_support.IS_WINDOWS", False), \
                patch.object(QMessageBox, "information") as offline, \
                patch.object(ui, "start_job") as worker:
            action.trigger()
            offline.assert_called_once()
            self.assertIn("require Windows", offline.call_args.args[2])
            worker.assert_not_called()
        with patch("vehicle_runtime.platform_support.IS_WINDOWS", True), \
                patch("vehicle_runtime.studio_history.saved_packages",return_value=[(label,record)]), \
                patch("workspace.QInputDialog.getItem",return_value=("",False)) as choose, \
                patch.object(ui,"start_job") as worker:
            action.trigger()
            worker.assert_not_called()
            self.assertIn(label, choose.call_args.args[3][0])
            choose.return_value = (choose.call_args.args[3][0],True)
            action.trigger()
            worker.assert_called_once_with("restore",record)

    def test_safe_installs_approved_but_conflicts_and_links_need_review(self):
        ui = self.ui
        class Input(io.BytesIO):
            def close(self):
                pass
        for changes,ask,expected in [({},False,b"install\n"), ({"differentProject":True},True,b"cancel\n"),
                                     ({"launcherLink":True},True,b"cancel\n"),
                                     ({"warnings":["review"]},True,b"cancel\n"),
                                     ({"errors":["invalid"]},False,b"cancel\n")]:
            report = dict(notes=[],operation="Update",errors=[],warnings=[])
            report.update(changes)
            save(self.root/"preflight.json",report)
            ui.proc = Mock(stdin=Input())
            with patch.object(QMessageBox,"exec",return_value=QMessageBox.Cancel) as message:
                ui.review_install(self.root/"preflight.json")
                ui.timer.stop()
                self.assertEqual(message.called,ask)
                self.assertEqual(ui.proc.stdin.getvalue(),expected)
        ui.proc = None

    def test_missing_native_files_offer_setup_and_preserve_build_details(self):
        self.ui.action="compile"
        self.ui.log.setPlainText("Missing local files")
        with patch.object(self.ui,"runner_dialog") as setup:
            self.ui.report_build_error("Native build prerequisites: missing files")
            self.assertIn("original game files",self.ui.activity.label.text())
            self.assertIn("Missing local files",self.ui.activity.details)
            self.ui.activity.retry.click()
            setup.assert_called_once()
            self.ui.report_build_error("Library saved. Game startup needs attention.")
            self.assertEqual(self.ui.activity.retry.text(),"Retry startup")

    def test_copied_details_hide_local_paths_and_secrets(self):
        result = shareable("warning\nC:\\Users\\Private\\game\\test\nTOKEN=secret-value\nfailed")
        self.assertNotIn("Private",result)
        self.assertNotIn("secret-value",result)
        self.assertIn("failed",result)
