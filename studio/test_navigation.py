"""Camera gestures run in widget coordinates on every Qt scale factor."""
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMatrix4x4
from PySide6.QtWidgets import QApplication
from transform_view import TransformView


class Navigation(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        v = self.v = TransformView()
        self.addCleanup(v.deleteLater)
        v.matrix = QMatrix4x4()
        v.select_mesh = Mock()
        v.parts = [(4, 1)]
        v.hit_surface = Mock(return_value=(0, 0))
        v.selection = frozenset({("mesh", 2), ("mesh", 3)})
        self.initial = v.selection

    def e(self, x, button=Qt.LeftButton, modifiers=Qt.NoModifier):
        e=Mock()
        e.position.return_value=QPointF(x, 100)
        e.button.return_value=e.buttons.return_value=button
        e.modifiers.return_value=modifiers
        return e

    def test_jitter_modifiers_and_empty_click(self):
        v = self.v
        yaw = v.yaw
        with patch.object(QApplication, "startDragDistance", return_value=16):
            v.mousePressEvent(self.e(100))
            v.mouseMoveEvent(self.e(109))
            self.assertEqual(yaw, v.yaw)
            v.select_mesh.assert_not_called()
            v.mouseReleaseEvent(self.e(109, modifiers=Qt.ControlModifier))
            v.select_mesh.assert_called_once_with(4, True)
        v.hit_surface.return_value=None
        v.mousePressEvent(self.e(100))
        v.mouseReleaseEvent(self.e(100))
        v.select_mesh.assert_called_with(None, False)

    def test_returning_drag_wheel_and_lost_motion(self):
        v = self.v
        for button in (Qt.LeftButton,Qt.MiddleButton,Qt.RightButton):
            v.mousePressEvent(self.e(100,button))
            v.mouseMoveEvent(self.e(175,button))
            v.mouseMoveEvent(self.e(100,button))
            v.mouseReleaseEvent(self.e(100,button))
        v.mousePressEvent(self.e(100))
        v.mouseReleaseEvent(self.e(171))
        v.mousePressEvent(self.e(100))
        wheel=self.e(100)
        wheel.angleDelta.return_value=QPointF(0,120)
        v.wheelEvent(wheel)
        v.mouseReleaseEvent(self.e(100))
        v.hit_surface.assert_not_called()
        self.assertEqual(v.selection, self.initial)

    def test_interruption_and_double_click(self):
        v = self.v
        for kind in (QEvent.FocusOut,QEvent.WindowDeactivate,QEvent.UngrabMouse,QEvent.Hide):
            v.mousePressEvent(self.e(100))
            v.event(QEvent(kind))
            v.mouseReleaseEvent(self.e(100))
        v.mousePressEvent(self.e(100))
        v.yaw=43
        v.mouseDoubleClickEvent(self.e(100))
        v.mouseReleaseEvent(self.e(100))
        self.assertEqual(v.yaw,-32)
        v.hit_surface.assert_not_called()

    def test_lighting_surface_picks_are_deferred(self):
        v = self.v
        v.lighting = Mock()
        v.mousePressEvent(self.e(100))
        v.mouseMoveEvent(self.e(160))
        v.mouseReleaseEvent(self.e(160))
        v.lighting.pick.assert_not_called()
        v.mousePressEvent(self.e(100))
        v.lighting.pick.assert_not_called()
        v.mouseReleaseEvent(self.e(101))
        v.lighting.pick.assert_called_once()
