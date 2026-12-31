"""Exercise the real welcome page without a configured runner or user workspace."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QScrollArea

import test_desktop_ux as fixtures
from project import save


class WelcomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.importer = self.enterContext(patch("import_dialog.auto_import"))
        fixtures.DesktopTests.setUp(self)
        self.ui.backup.stop()
        self.page = self.ui.landing
        self.ui.resize(1024, 640)
        self.ui.show()
        self.addCleanup(self.ui.hide)
        self.render()

    def render(self):
        for _ in range(4):
            self.app.processEvents()

    def projects(self):
        paths = []
        for i, name in enumerate(("Bravo", "Alpha", "Charlie")):
            path = self.root / (name + ".vehicle")
            save(path, {"model": "same" if i < 2 else "third", "name": name, "source": "car.glb"})
            paths.append(path)
        self.enterContext(patch("studio_library.project_paths", return_value=paths))
        self.enterContext(patch.object(self.ui, "recent", return_value=[str(paths[1])]))
        self.page.reload()
        return paths

    def test_setup_and_import_use_the_existing_routes_only_on_request(self):
        ui, page = self.ui, self.page
        self.assertTrue(ui.testAttribute(Qt.WA_DontShowOnScreen))
        with (patch.object(ui, "runner_dialog") as setup, patch.object(ui, "prepare_references") as game,
              patch.object(ui, "start_job") as worker, patch("vehicle_runtime.runners.inspect") as probe):
            page.reload()
            setup.assert_not_called()
            game.assert_not_called()
            probe.assert_not_called()
            self.assertTrue(page.import_vehicle.isEnabled())
            page.import_vehicle.click()
            self.importer.assert_called_once_with(ui)
            setup.assert_not_called()
            game.assert_not_called()
            page.runner.click()
            page.game.click()
            setup.assert_called_once_with()
            game.assert_called_once_with()
            with patch.object(ui, "proc", object()):
                page.runner.click()
                page.game.click()
            setup.assert_called_once_with()
            game.assert_called_once_with()
            worker.assert_not_called()

    def test_empty_example_missing_and_filtered_states_are_distinct(self):
        page = self.page
        self.assertTrue(page.example.isVisible())
        self.assertFalse(page.search_bar.isVisible())
        with patch.object(self.ui, "open") as opened:
            page.example.click()
            opened.assert_called_once_with(page.example_path)
        with patch.object(page, "example_path", self.root / "unavailable.vehicle"):
            page.reload()
            self.assertTrue(page.empty.isVisible())
            self.assertFalse(page.example.isVisible())
            self.assertFalse(page.clear.isVisible())
            self.assertTrue(page.import_vehicle.isEnabled())
        page.reload()
        page.installed_button.click()
        self.assertTrue(page.empty.isVisible())
        self.assertIn("installed", page.empty_message.text())
        self.assertTrue(page.clear.isVisible())
        self.assertFalse(page.commands.isVisible())
        self.ui.library_error = "Cannot verify the current installation"
        page.reload()
        self.assertTrue(page.issue.isVisible())
        self.assertIn("Check", page.empty_message.text())
        self.assertEqual(page.issue.toolTip(), self.ui.library_error)
        page.clear.click()
        self.assertTrue(page.example.isVisible())
        self.assertTrue(page.all_button.isChecked())

    def test_runner_and_next_step_are_separate_and_keep_error_details(self):
        page = self.page
        self.ui.session_note = "Runner A · Restart to apply changes."
        page.reload()
        self.assertEqual(page.context.text(), "Runner A")
        self.assertEqual(page.intro.text(), "Restart to apply changes.")
        self.assertIn(self.ui.session_note, page.context.toolTip())
        self.ui.library_error = "Library failed at " + str(self.root / "installed")
        page.reload()
        self.assertIn("Check", page.intro.text())
        self.assertNotIn(str(self.root), page.intro.text())
        self.assertEqual(page.issue.toolTip(), self.ui.library_error)

    def test_identity_and_hidden_date_available_without_duplicate_caption(self):
        paths = self.projects()
        page = self.page
        self.ui.resize(760, 410)
        self.render()
        self.assertTrue(page.list.isColumnHidden(3))
        page.query.setText("third")
        self.assertEqual(page.list.topLevelItemCount(), 1)
        item = page.list.currentItem()
        self.assertIn("third", item.toolTip(0))
        self.assertIn(str(paths[2]), item.toolTip(0))
        self.assertIn(item.text(3), item.toolTip(0))
        self.assertFalse(page.detail.isVisible())

    def test_busy_remove_shows_a_status_and_stays_put(self):
        with (patch.object(self.ui, "proc", object()), patch.object(self.ui, "say") as say,
              patch.object(self.ui, "uninstall") as uninstall, patch("studio_library.QMessageBox") as dialogs):
            self.page.uninstall()
            say.assert_called_once()
            uninstall.assert_not_called()
            self.assertFalse(dialogs.mock_calls)

    def test_recent_filter_search_clear_and_restore(self):
        paths = self.projects()
        page = self.page
        page.recent_button.click()
        self.assertEqual(page.filter.currentIndex(), 1)
        self.assertTrue(page.recent_button.isChecked())
        self.assertEqual(page.list.topLevelItemCount(), 1)
        self.assertEqual(page.list.currentItem().data(0, Qt.UserRole)[3], paths[1])
        page.query.setText("absent")
        self.assertFalse(page.commands.isVisible())
        self.assertTrue(page.clear.isVisible())
        page.clear.click()
        self.assertEqual(page.list.topLevelItemCount(), len(paths))
        self.assertEqual(page.query.text(), "")
        self.assertEqual(page.filter.currentIndex(), 0)
        self.assertTrue(page.open.isVisible())
        self.assertFalse(page.remove.isVisible())

    def test_sort_and_reload_keep_specific_project_even_when_ids_match(self):
        paths = self.projects()
        page = self.page
        items = [page.list.topLevelItem(i) for i in range(len(paths))]
        page.list.setCurrentItem(next(i for i in items if i.text(0) == "Bravo"))
        page.order.setCurrentIndex(1)
        self.assertEqual(page.list.topLevelItem(0).text(0), "Alpha")
        page.reload()
        self.assertEqual(page.list.currentItem().data(0, Qt.UserRole)[3], paths[0])
        self.assertIn(str(paths[0]), page.detail.toolTip())
        with patch.object(self.ui, "open", return_value=True) as opened, patch.object(self.ui, "build") as build:
            page.open.click()
            opened.assert_called_once_with(paths[0])
            build.assert_not_called()

    def test_package_without_matching_source_never_becomes_an_editable_project(self):
        self.projects()
        self.ui.packages = [dict(modelId="same", identity={"version":"1", "name":"Installed", "manufacturer":"Test"})]
        self.ui.package_states = {"same": "Installed"}
        page = self.page
        with (patch("studio_library.studio_history.owns", return_value=False),
              patch.object(self.ui, "package_library", return_value=self.root / "installed"),
              patch.object(self.ui, "open") as opened, patch.object(self.ui, "build") as build):
            page.reload()
            page.show_installed()
            self.assertEqual(page.list.topLevelItemCount(), 1)
            self.assertTrue(page.remove.isVisible())
            self.assertFalse(page.open.isVisible())
            self.assertFalse(page.compile.isEnabled())
            page.show_all()
            self.assertIsNone(page.list.currentItem().data(0, Qt.UserRole)[3])
            page.list.itemActivated.emit(page.list.currentItem(), 0)
            opened.assert_not_called()
            build.assert_not_called()

    def test_short_window_keeps_setup_and_editing_commands_on_screen(self):
        ui, page = self.ui, self.page
        ui.resize(760, 410)
        self.render()
        self.assertTrue(page.example.isVisible())
        self.assertLess(page.runner.x(), page.game.x())
        self.assertLess(page.game.x(), page.import_vehicle.x())
        self.projects()
        self.render()
        self.assertTrue(page.list.isColumnHidden(3))
        self.assertEqual(page.list.horizontalScrollBar().maximum(), 0)
        for control in (page.runner, page.game, page.import_vehicle, page.settings, page.launch,
                        page.query, page.folder, page.open, page.compile):
            self.assertTrue(control.isVisible())
            self.assertTrue(ui.rect().contains(control.mapTo(ui, control.rect().bottomRight())), control)
        self.assertTrue(all(not area.horizontalScrollBar().maximum() for area in page.findChildren(QScrollArea)))
        ui.resize(1366, 768)
        self.render()
        self.assertFalse(page.list.isColumnHidden(3))

    def test_drop_receiver_delegates_to_workspace_and_never_activates_host(self):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(fixtures.EXAMPLE))])
        area = self.page.drop_target
        args = (Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        entry = QDragEnterEvent(QPoint(2, 2), *args)
        area.dragEnterEvent(entry)
        self.assertTrue(entry.isAccepted())
        self.assertTrue(area.hover)
        with patch.object(self.ui, "activateWindow") as activate:
            area.dropEvent(QDropEvent(QPointF(2, 2), *args))
            self.render()
            self.assertFalse(area.hover)
            self.importer.assert_called_once_with(self.ui, fixtures.EXAMPLE)
            activate.assert_not_called()
