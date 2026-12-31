"""The import banner follows the exact inspected project without changing it."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from concurrent.futures import CancelledError

import import_dialog


class ReviewState(unittest.TestCase):
    def setUp(self):
        self.ui=SimpleNamespace(p={"template":"sample"},doc={},data=b"",
                                import_health=Mock(),activity=Mock(),import_snapshot=None)

    def test_collection_discards_modified_snapshot(self):
        def work(_,label,job):
            self.ui.p["template"]="changed"
            return job()
        with patch("activity.read_task",side_effect=work),patch("import_dialog.analyze",return_value={"issues":[]}):
            self.assertIsNone(import_dialog.collect(self.ui))
        self.assertIsNone(self.ui.import_snapshot)
        self.ui.import_health.setText.assert_not_called()

    def test_collection_indicates_required_action(self):
        with patch("activity.read_task",return_value={"issues":[{"severity":"Blocking"}]}):
            self.assertIsNotNone(import_dialog.collect(self.ui))
        self.assertIn("sample",self.ui.import_snapshot)
        self.ui.import_health.setText.assert_called_with("Action required (1)")

    def test_cancel_does_not_clear_saved_import(self):
        with patch("activity.read_task",side_effect=CancelledError):
            self.assertIsNone(import_dialog.collect(self.ui))
        self.assertEqual(self.ui.p["template"],"sample")
        self.ui.activity.failed.assert_not_called()
