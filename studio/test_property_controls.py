"""Only private, non-visible Qt controls. These tests need no game or Studio window."""
import math
import unittest

from PySide6.QtCore import QEvent, QLocale, QPoint, QSignalBlocker, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (QApplication, QDoubleSpinBox, QFormLayout, QLabel,
                               QSpinBox, QStyle, QStyleOptionSlider, QWidget)

from property_controls import NumericField


class InspectorNumbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, value=.25, lo=0., hi=1., step=.01, decimals=4):
        field = QSpinBox() if decimals is None else QDoubleSpinBox()
        if decimals is not None:
            field.setDecimals(decimals)
        field.setRange(lo, hi)
        field.setSingleStep(step)
        field.setKeyboardTracking(False)
        field.setValue(value)
        return field

    def control(self, field=None, title="Amount", **options):
        row = NumericField(field or self.spin(), title, **options)
        self.addCleanup(row.deleteLater)
        self.addCleanup(row.close)
        row.setAttribute(Qt.WA_DontShowOnScreen)
        row.resize(260, row.sizeHint().height())
        row.show()
        self.app.processEvents()
        return row

    def handle(self, slider):
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        return slider.style().subControlRect(
            QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider).center()

    def gesture(self, slider):
        start = self.handle(slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, start)
        for dx in (8, 24, 38, 51):
            QTest.mouseMove(slider, start+QPoint(dx,0), 1)
        return start+QPoint(51,0)

    def test_existing_field_connections_and_blocked_refresh(self):
        field = self.spin()
        changes = QSignalSpy(field.valueChanged)
        field.setObjectName("preserved")
        field.setToolTip("Imported surface factor")
        field.setSuffix(" m")
        label = QLabel("Amount")
        row = self.control(field, label)
        self.assertIs(row.field, field)
        self.assertEqual(field.objectName(), "preserved")
        self.assertIs(label.buddy(), field)
        self.assertEqual(field.suffix(), " m")
        self.assertFalse(field.keyboardTracking())
        self.assertEqual(field.toolTip(), "Imported surface factor")
        self.assertTrue(all(w.accessibleName() and w.toolTip() for w in (field,row.slider,row.reset)))
        self.assertFalse(row.reset.icon().isNull())
        self.assertEqual(row.slider.value(),250)
        with QSignalBlocker(field):
            field.setValue(.625)
        self.app.processEvents()
        self.assertEqual(row.slider.value(),625)
        row.set_value(.6251)
        self.assertEqual(changes.count(),0)
        self.assertEqual(field.value(),.6251)
        row.slider.setValue(406)
        self.assertEqual(field.value(),.406)
        self.assertEqual(changes.count(),1)
        field.setValue(.8274)
        self.assertEqual(row.slider.value(),827)
        self.assertEqual(changes.count(),2)

    def test_real_drag_one_undo_unit_and_unchanged_model_reload(self):
        row = self.control()
        field, slider = row.field, row.slider
        edits, undo, start = [], [], []
        row.begin.connect(lambda: start.append(field.value()))
        field.valueChanged.connect(edits.append)
        row.finish.connect(lambda: undo.append((start.pop(), field.value())))
        previews = QSignalSpy(row.preview)
        end = self.gesture(slider)
        self.assertEqual(start,[.25])
        self.assertGreater(len(edits),1)
        self.assertEqual(len(edits),previews.count())
        self.assertFalse(undo)
        QTest.mouseRelease(slider,Qt.LeftButton,Qt.NoModifier,end)
        self.assertEqual(undo,[(.25,edits[-1])])
        self.assertGreater(undo[0][1],.25)
        row.set_value(undo[0][0])
        self.assertEqual(slider.value(),250)
        row.set_value(undo[0][1])
        self.assertEqual(field.value(),edits[-1])
        self.assertEqual(len(undo),1)

    def test_deferred_preview_one_commit_and_escape(self):
        row = self.control(live=False)
        field, slider = row.field, row.slider
        changes = QSignalSpy(field.valueChanged)
        begin, finish = QSignalSpy(row.begin), QSignalSpy(row.finish)
        previews, cancelled = QSignalSpy(row.preview), QSignalSpy(row.cancelled)
        end = self.gesture(slider)
        self.assertGreater(previews.count(),1)
        self.assertEqual(changes.count(),0)
        self.assertGreater(field.value(),.25)
        self.assertEqual(previews.at(previews.count()-1)[0],field.value())
        QTest.mouseRelease(slider,Qt.LeftButton,Qt.NoModifier,end)
        self.assertEqual((begin.count(),finish.count(),changes.count()),(1,1,1))
        active = field.value()
        end = self.gesture(slider)
        QTest.keyClick(slider,Qt.Key_Escape)
        QTest.mouseRelease(slider,Qt.LeftButton,Qt.NoModifier,end)
        self.assertEqual(field.value(),active)
        self.assertEqual((begin.count(),finish.count(),cancelled.count(),changes.count()),(2,2,1,1))
        self.assertFalse(slider.isSliderDown())

    def test_real_track_click_and_repeated_keys_have_balanced_commits(self):
        row = self.control(live=False)
        field, slider = row.field, row.slider
        begin, finish = QSignalSpy(row.begin), QSignalSpy(row.finish)
        changes = QSignalSpy(field.valueChanged)
        point = QPoint(slider.width()-5,slider.height()//2)
        QTest.mouseClick(slider,Qt.LeftButton,Qt.NoModifier,point)
        self.assertEqual((begin.count(),finish.count(),changes.count()),(1,1,1))
        QTest.keyClick(slider,Qt.Key_Home)
        self.assertEqual(field.value(),0)
        QTest.keyPress(slider,Qt.Key_Right)
        for _ in range(4):
            event = QKeyEvent(QEvent.KeyPress,Qt.Key_Right,Qt.NoModifier,"",True,1)
            self.app.sendEvent(slider, event)
        self.assertEqual((begin.count(),finish.count(),changes.count()),(3,2,2))
        self.assertGreater(field.value(),0)
        QTest.keyRelease(slider,Qt.Key_Right)
        self.assertEqual((begin.count(),finish.count(),changes.count()),(3,3,3))

    def test_escaped_live_edit_and_unchanged_click_do_not_record_undo(self):
        row = self.control()
        history = []
        row.finish.connect(lambda: history.append(row.field.value()) if row.field.value()!=.25 else None)
        end = self.gesture(row.slider)
        QTest.keyClick(row.slider,Qt.Key_Escape)
        QTest.mouseRelease(row.slider, Qt.LeftButton, Qt.NoModifier, end)
        QTest.mouseClick(row.slider, Qt.LeftButton, Qt.NoModifier, self.handle(row.slider))
        self.assertEqual(row.field.value(),.25)
        self.assertEqual(history,[])
        self.assertEqual(row.slider.value(),250)

    def test_logarithmic_endpoints_offset_around_zero_and_precision(self):
        row = self.control(self.spin(10.,1.,10000.,.1),logarithmic=True)
        for position,expected in ((0,1.),(250,10.),(500,100.),(750,1000.),(1000,10000.)):
            row.slider.setValue(position)
            self.assertAlmostEqual(row.field.value(),expected)
        row.field.setRange(-10000.,10000.)
        row.sync()
        vals = []
        for pos in (0,250,500,750,1000):
            row.slider.setValue(pos)
            vals.append(row.field.value())
        self.assertEqual(vals[0::2],[-10000.,0.,10000.])
        self.assertAlmostEqual(vals[3],-vals[1])
        row.field.setRange(0.,10000.)
        row.set_value(0.)
        row.slider.setValue(500)
        self.assertTrue(0 < row.field.value() < 100.)
        self.assertTrue(math.isfinite(row.field.value()))

    def test_keyboard_moves_at_low_end_of_a_broad_logarithmic_scale(self):
        row = self.control(self.spin(0,0,1000000,1,None), logarithmic=True)
        QTest.keyClick(row.slider,Qt.Key_Right)
        self.assertEqual(row.field.value(),1)
        QTest.keyClick(row.slider,Qt.Key_Home)
        self.assertEqual(row.field.value(),0)
        row = self.control(self.spin(0.,0.,1.,.1,2))
        QTest.keyClick(row.slider,Qt.Key_Right)
        self.assertEqual(row.field.value(),.01)

    def test_restricted_travel_never_rewrites_the_imported_number(self):
        row = self.control(self.spin(81234.123456, -1.e8, 1.e8, .01, 6),slider_range=(-1.,1.))
        self.assertEqual(row.slider.maximum(),row.slider.value())
        self.assertEqual(row.field.value(),81234.123456)
        row.slider.setValue(500)
        self.assertEqual(row.field.value(),0)
        row.reset.click()
        self.assertEqual(row.field.value(),81234.123456)
        row.set_slider_range()
        self.assertEqual((row.field.minimum(),row.field.maximum()),(-1.e8,1.e8))
        self.assertEqual(row.field.value(),81234.123456)
        for invalid in ((0,0),(1,0),(0,float("inf"))):
            with self.assertRaises(ValueError):
                row.set_slider_range(*invalid)

    def test_keyboard_direct_and_fine_adjustment_preserve_suffix_and_precision(self):
        field = self.spin()
        field.setLocale(QLocale.c())
        field.setSuffix(" m")
        row = self.control(field)
        field.selectAll()
        QTest.keyClicks(field,"0.7123")
        QTest.keyClick(field,Qt.Key_Return)
        self.assertEqual(field.value(),.7123)
        self.assertEqual(row.slider.value(),712)
        QTest.keyClick(field,Qt.Key_Up,Qt.ShiftModifier)
        self.assertEqual(field.value(),.7133)
        QTest.keyClick(row.slider,Qt.Key_Left,Qt.ShiftModifier)
        self.assertEqual(field.value(),.7123)
        self.assertEqual(field.suffix()," m")

    def test_integer_spin_and_zero_span(self):
        row = self.control(self.spin(3,0,9,1,None))
        field, slider = row.field, row.slider
        QTest.keyClick(slider,Qt.Key_Right)
        self.assertEqual(field.value(),4)
        QTest.keyClick(slider,Qt.Key_Down,Qt.ShiftModifier)
        self.assertEqual(field.value(),3)
        field.setRange(3,3)
        row.sync()
        self.assertFalse(slider.isEnabled())
        self.assertEqual(field.value(),3)
        field.setRange(-2147483648,2147483647)
        row.sync()
        slider.setValue(slider.maximum())
        self.assertEqual(field.value(),2147483647)

    def test_reset_per_selection_model_callback_and_disabled_state(self):
        row = self.control(reset=.5)
        row.reset.click()
        self.assertEqual(row.field.value(),.5)
        row.set_reset(lambda:.9)
        row.reset.click()
        self.assertEqual(row.field.value(),.9)
        row.set_reset(.2)
        row.field.setReadOnly(True)
        self.assertFalse(row.slider.isEnabled())
        self.assertFalse(row.reset.isEnabled())
        row.field.setReadOnly(False)
        self.assertTrue(row.slider.isEnabled())
        row.field.setEnabled(False)
        self.assertFalse(row.reset.isEnabled())
        row.field.setEnabled(True)
        self.assertTrue(row.reset.isEnabled())
        row.set_reset(None)
        self.assertFalse(row.reset.isEnabled())
        calls = []
        row = self.control(on_reset=lambda:calls.append("original"))
        row.reset.click()
        self.assertEqual(calls,["original"])
        row.set_reset(None)
        row.set_reset_action(None)
        self.assertFalse(row.reset.isEnabled())
        row.set_reset_action(lambda:calls.append("override"))
        row.reset.click()
        self.assertEqual(calls,["original","override"])

    def test_form_in_narrow_inspector_keeps_all_three_controls_reachable(self):
        form = QWidget()
        form.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(form.deleteLater)
        self.addCleanup(form.close)
        box = QFormLayout(form)
        box.setContentsMargins(0,0,0,0)
        box.setHorizontalSpacing(8)
        text = QLabel("Range")
        text.setFixedWidth(76)
        field = self.spin(-.123456,-1e8,1e8,.01,6)
        field.setSuffix(" m")
        row = NumericField(field, text,slider_range=(-1,1))
        box.addRow(text,row)
        form.show()
        for width in (320,190,126,256):
            form.resize(width+84,120)
            self.app.processEvents()
            box.activate()
            row.layout().activate()
            controls = row.slider, field, row.reset
            for i,control in enumerate(controls):
                self.assertTrue(control.isVisible())
                self.assertTrue(row.rect().contains(control.geometry()))
                for other in controls[i+1:]:
                    self.assertFalse(control.geometry().intersects(other.geometry()))
            editor = field.lineEdit()
            self.assertGreaterEqual(editor.width(),editor.fontMetrics().horizontalAdvance(field.text()))
            if width>=190:
                self.assertLess(row.slider.geometry().right(),field.x())
                self.assertLess(field.geometry().right(),row.reset.x())
            else:
                self.assertLess(row.slider.geometry().bottom(),field.y())
            row.set_value(-10000000.)
            self.app.processEvents()
            box.activate()
            row.layout().activate()
            self.assertEqual(field.value(),-10000000.)
            self.assertGreaterEqual(editor.width(),editor.fontMetrics().horizontalAdvance(field.text()))
            row.set_value(-.123456)
