"""Motion-page regressions. Use synthetic joints, no game resources or input events."""
from collections import namedtuple
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtWidgets import QApplication, QListWidget, QVBoxLayout, QWidget

from donor_overlays import GRID
from hinge_preview import Travel, frame_travel, guides
from lamp_simulation import posed_beam
import motion_panel
from panel_preview import PanelPreview, Pose, _parents
from test_motion_panel import DOC
from test_panel_preview import model


def sample():
    doc, scene, rig, bones, fit, orientation = model()
    for bone in bones:
        bone["pivot"] = [.15, .31, -.12]
    rig.targets["door"] = np.array([[-1., -.75, -.25], [-.75, .2, .15]])
    rig.targets["window"] = np.array([[-1., -.5, .15], [-.75, .1, .6]])
    rig.targets["chassis"] = np.array([[-1., -2., -1.], [1., 2., 1.]])
    return doc, scene, rig, bones, fit, orientation


class HingeGeometry(unittest.TestCase):
    def test_positions_rotate_about_each_native_axis_in_both_directions(self):
        pose = Pose(*sample())
        profile = pose.fitted["door_left"]
        basis = np.eye(3)
        for i in range(3):
            for sign in (-1, 1):
                turn, shift = pose.space.motion(replace(profile, axis=i, direction=sign), 90)
                native = pose.axes @ turn @ pose.axes.T
                np.testing.assert_allclose(native @ basis[i], basis[i], atol=1e-8)
                np.testing.assert_allclose(native @ basis[(i+1) % 3], sign*basis[(i+2) % 3], atol=1e-8)
                np.testing.assert_allclose(turn.T @ turn, np.eye(3), atol=1e-8)
                np.testing.assert_array_equal(shift, np.zeros(3))

    def test_slide_moves_assigned_vertices_normals_and_projectors_consistently(self):
        doc, scene, rig, bones, fit, orientation = sample()
        fit[:3,:3] = np.diag([2.,2.,.5])
        orientation[0,0] = orientation[2,2] = -1.
        pose = Pose(doc, scene, rig, bones, fit, orientation)
        role = "trunk"
        profile = pose.fitted[role].example(role, "slide", pose.bounds[role])
        _, _, v, n, ix = scene.parts[2]
        saved = v.copy(), n.copy(), ix.copy()
        pose.set(role, 30, travel=profile)
        # 30 cm backwards in native metres, including the inverse fit and orientation.
        np.testing.assert_allclose(v[3:6], saved[0][3:6] + [0.,0.,-.6], atol=1e-6)
        np.testing.assert_array_equal(v[:3], saved[0][:3])
        np.testing.assert_array_equal(v[6:], saved[0][6:])
        np.testing.assert_array_equal(n, saved[1])
        np.testing.assert_array_equal(ix, saved[2])
        self.assertEqual(pose.angles[role], 0)
        beam = namedtuple("Beam","position direction")(tuple(saved[0][3]), (1.,0.,0.))
        hit = SimpleNamespace(index=2, indices=np.arange(3,6))
        moved = posed_beam(beam, hit, pose)
        np.testing.assert_allclose(moved.position, v[3], atol=1e-6)
        self.assertEqual(moved.direction, beam.direction)
        hit.indices = np.array([2,3])
        self.assertIs(beam, posed_beam(beam, hit, pose))
        pose.set(role, 0)
        np.testing.assert_array_equal(v, saved[0])

    def test_contacts_follow_the_same_hinge_without_colliding_with_other_owners(self):
        pose = Pose(*sample())
        role = "door_left"
        travel = replace(pose.fitted[role], pivot=(.2,.3,.1))
        self.assertEqual(len(pose.contacts[role]), 2)
        closed = guides(pose.space, travel, 0, pose.contacts[role], False)
        moved = guides(pose.space, travel, 67, pose.contacts[role], False)
        pose.set(role, 67, travel=travel)
        pivot = pose.hinges[role]
        _, turn = pose.parts.pose_turns[0][role]
        self.assertEqual(len(closed), 24)
        for (_, a, b), (colour, c, d) in zip(closed, moved):
            self.assertEqual(colour, GRID)
            np.testing.assert_allclose(c, turn @ (a-pivot) + pivot)
            np.testing.assert_allclose(d, turn @ (b-pivot) + pivot)

    def test_mixed_surfaces_and_hidden_tyre_contacts_in_isolation(self):
        doc, scene, rig, bones, fit, orientation = sample()
        scene.parts.wheels.append("lf")
        scene.parts.wheel_instances[3] = "lf"
        scene.parts.append(scene.parts[1])
        scene.keys.append(None)
        pose = Pose(doc, scene, rig, bones, fit, orientation)
        original = scene.parts[2][-1]
        one = pose.isolate("trunk")
        self.assertIsNot(one, scene.parts)
        self.assertFalse(any(one.wheels))
        self.assertFalse(one.wheel_instances)
        self.assertEqual(scene.parts.wheel_instances, {3:"lf"})
        np.testing.assert_array_equal(one[2][-1], original[3:6])
        self.assertTrue(pose.contains(SimpleNamespace(index=2, indices=np.arange(3,6))))
        self.assertFalse(pose.contains(SimpleNamespace(index=2, indices=np.arange(2,5))))
        self.assertFalse(pose.contains(SimpleNamespace(index=1, indices=np.arange(3))))
        self.assertIs(pose.isolate(), scene.parts)
        self.assertIs(scene.parts[2][-1], original)
        np.testing.assert_array_equal(original, np.arange(9))

    def test_descendants_do_not_depend_on_skeleton_order_or_loop_on_cycles(self):
        _, _, rig, bones, *_ = sample()
        bones.extend([dict(name="leaf", parent=9), dict(name="mirror", parent=1),
                      dict(name="orphan", parent=11), dict(name="loop", parent=10)])
        by_name = _parents(rig, bones)
        self.assertEqual(by_name["leaf"], "door_left")
        self.assertNotIn("orphan", by_name)

    def test_missing_source_pivot_and_unsupported_mechanisms(self):
        doc, scene, rig, bones, fit, orientation = sample()
        rig.details["trunk"]["basis"] = "Measured panel edge"
        rig.details["hood"].update(basis="Explicit pivot", previewSource=[.2,.3,.4])
        pose = Pose(doc, scene, rig, bones, fit, orientation)
        self.assertNotIn("trunk", pose.imported)
        self.assertEqual(pose.imported["hood"].pivot, (.2,.3,.4))
        self.assertNotEqual(pose.fitted["hood"], pose.donor["hood"])
        with self.assertRaises(ValueError):
            pose.fitted["hood"].example("hood","gull",pose.bounds["hood"])
        with self.assertRaises(ValueError):
            Travel((.1,.2,float("nan")), 0, 1, 0, 90)
        with self.assertRaises(ValueError):
            replace(pose.fitted["door_left"], minimum=90, maximum=70)

    def test_frame_changes_only_for_automatic_camera(self):
        pose = Pose(*sample())
        view = SimpleNamespace(yaw=35., pitch=10., pan=np.array([.1,.2]), _frame_shape=None)
        self.assertIsNone(frame_travel(view, pose))
        np.testing.assert_array_equal(view.pan, [.1,.2])
        view._frame_shape = (1.,1.)
        fitted = frame_travel(view, pose)
        self.assertIs(view._frame_shape, fitted)
        self.assertTrue(min(fitted) > 0)


class HingeControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        doc, scene, *details = sample()
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        nav = QListWidget(self.parent)
        nav.addItems(["a","b"])
        nav.setCurrentRow(1)
        self.initial = deepcopy(scene.parts)
        view = SimpleNamespace(parts=scene.parts, source_bounds=scene.frame, part_keys=scene.keys,
                               rows=[], lines=[("other",)], update=Mock(), isVisible=lambda: True)
        self.ui = SimpleNamespace(nav=nav, doc=doc, data=b"", view=view, sync=Mock(),
                                  p=dict(template="fixture",config={}))
        self.c = PanelPreview(self.ui, QVBoxLayout(self.parent))
        self.addCleanup(self.c.clear)
        with patch("panel_preview.read_task", side_effect=lambda u,l,f: f()), \
             patch("panel_preview._assignments", return_value=details):
            self.c.check.click()
        self.assertIsNotNone(self.c.pose)

    def test_synchronized_cycle_uses_independent_limits_and_coalesces_updates(self):
        c = self.c
        c.section.setCurrentIndex(1)
        c.minimum.field.setValue(20)
        c.maximum.field.setValue(70)
        c.sliders["hood"].setValue(50)
        c.maximum.field.setValue(100)
        changed = Mock()
        c.changed.connect(changed)
        c._animate(.25)
        self.assertEqual(changed.call_count, 1)
        self.assertEqual(c.pose.angles, dict(door_left=45, hood=50, trunk=50))
        c._animate(.5)
        self.assertEqual(c.pose.angles, dict(door_left=70, hood=100, trunk=100))
        c._animate(0)
        self.assertEqual(c.pose.angles, dict(door_left=20, hood=0, trunk=0))
        c.close.click()
        self.assertFalse(any(c.pose.angles.values()))
        self.assertFalse(c.buttons["door_right"].isEnabled())
        self.assertEqual(self.ui.p["config"], {})

    def test_direction_presets_manual_pivot_and_each_reset(self):
        c = self.c
        role = "door_left"
        c.buttons[role].click()
        c.mechanism.setCurrentIndex(c.mechanism.findData("scissor"))
        self.assertEqual(c.pose.travel[role].axis, 0)
        c.reverse.click()
        self.assertEqual(c.pose.travel[role].direction, 1)
        c.axis.setCurrentIndex(1)
        self.assertEqual(c.pose.travel[role].axis, 1)
        c.xyz[2].field.setValue(.65)
        self.assertEqual(c.pose.travel[role].pivot[2], .65)
        c.origins["donor"].click()
        self.assertEqual(c.pose.travel[role], c.pose.donor[role])
        c.origins["imported"].click()
        self.assertEqual(c.pose.travel[role], c.pose.imported[role])
        c.mechanism.setCurrentIndex(c.mechanism.findData("gull"))
        self.assertEqual(c.pose.travel[role].axis, 1)
        c.part.setCurrentIndex(c.part.findData("trunk"))
        self.assertLess(c.mechanism.findData("gull"), 0)
        c.mechanism.setCurrentIndex(c.mechanism.findData("reverse"))
        self.assertEqual(c.pose.travel["trunk"].direction, 1)
        self.assertEqual(c.pose.travel[role].mechanism, "gull")
        c.reset.click()
        self.assertEqual(c.pose.travel, c.pose.fitted)
        self.assertEqual(self.ui.p["config"], {})

    def test_pause_resume_retains_closing_direction_and_speed(self):
        c = self.c
        c.play.click()
        c._phase = .75
        c._animate(c._phase)
        c.play.click()
        self.assertFalse(c._timer.isActive())
        c.speed.field.setValue(2.)
        c.play.click()
        self.assertEqual(c._phase, .75)
        c._stamp = Mock(restart=lambda: 125)
        c._step()
        self.assertAlmostEqual(c._phase, .8125)
        self.assertLess(c.pose.angles["door_left"], 45)
        c.sliders["door_left"].setValue(12)
        self.assertFalse(c._timer.isActive())
        self.assertIsNone(c._phase)

    def test_isolation_guide_and_state_restoration_when_leaving_page(self):
        c = self.c
        source = self.ui.view.parts
        c.solo.click()
        self.assertIsNot(self.ui.view.parts, source)
        c._animate(.5)
        c.contacts.setChecked(True)
        self.assertTrue(any(line[0] == GRID for line in self.ui.view.lines))
        self.assertEqual(c.pose.angles, dict(door_left=90, hood=0, trunk=0))
        c.speed.field.setValue(2.)
        c.play.click()
        self.assertTrue(c._timer.isActive())
        self.ui.nav.setCurrentRow(0)
        self.assertFalse(c._timer.isActive())
        self.assertFalse(c.solo.isChecked())
        self.assertIsNone(c.pose)
        self.assertIs(self.ui.view.parts, source)
        self.assertEqual(self.ui.view.lines, [("other",)])
        for old, current in zip(self.initial, source):
            for expected, actual in zip(old[2:], current[2:]):
                np.testing.assert_array_equal(expected, actual)

    def test_technical_hinge_data_is_optional_and_preview_is_explicit(self):
        c = self.c
        self.assertEqual(c.summary.text(), "Preview only")
        self.assertTrue(c.status.isHidden())
        c.details.click()
        self.assertFalse(c.status.isHidden())
        self.assertIn(c.pose.messages[c.active_role()],c.status.text())
        self.assertEqual(self.ui.p["config"], {})

    def test_preview_only_slide_and_disabled_optional_actions(self):
        c = self.c
        c.mechanism.setCurrentIndex(c.mechanism.findData("slide"))
        c.maximum.field.setValue(140)
        c.opening.field.setValue(110)
        self.assertEqual(c.angles["door_left"].text(), "110 cm")
        self.assertFalse(c.review.isEnabled())
        c.part.setCurrentIndex(c.part.findData("hood"))
        self.assertFalse(c.contacts.isEnabled())
        c.part.setCurrentIndex(c.part.findData("door_left"))
        self.assertEqual(c.maximum.field.value(), 140)
        c.origins["fitted"].click()
        self.assertTrue(c.review.isEnabled())
        c.bind(c.pose, {"retain_donor_windows":True})
        self.assertFalse(c.review.isEnabled())

    def test_replaced_view_cannot_receive_old_mesh_or_guide_writes(self):
        c = self.c
        c.play.click()
        fresh = model()[1].parts
        self.ui.view.parts = fresh
        self.ui.view.lines = [("new",)]
        c._step()
        self.assertFalse(c._timer.isActive())
        c.clear()
        self.assertIs(self.ui.view.parts, fresh)
        self.assertEqual(self.ui.view.lines, [("new",)])

    def test_review_only_passes_selected_pivot_when_explicitly_requested(self):
        c = self.c
        with patch("motion_panel.edit") as edit:
            c.xyz[1].field.setValue(.34)
            c.minimum.field.setValue(10)
            c.reverse.click()
            edit.assert_not_called()
            c.review.click()
            edit.assert_called_once_with(self.ui, role="door_left", pivot=(0.,.34,0.))


class PivotHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ui = ui = QWidget()
        self.addCleanup(ui.deleteLater)
        ui.p = dict(config={}, fit={}, template="test")
        ui.doc, ui.data, ui.view = DOC, b"", SimpleNamespace(rows=[])
        ui.sync, ui.say, ui.restore_setup = Mock(), Mock(), Mock()
        ui.edits, ui.redos = [], ["existing redo"]

    def invoke(self, planner):
        seen = []
        def accept(dialog):
            seen.append(dialog.error.text())
            if len(seen) > 1:
                return False
            dialog.result_config = dialog.candidate()
            return True
        with patch.object(motion_panel.MotionDialog, "exec", accept), \
             patch("activity.read_task", side_effect=lambda u,l,f: f()), \
             patch("panel_preview._assignments", planner):
            motion_panel.edit(self.ui, role="hood", pivot=(.25, .6, .35))
        return seen

    def test_invalid_export_pivot_does_not_change_project(self):
        seen = self.invoke(Mock(side_effect=ValueError("outside native region")))
        self.assertIn("outside native region", seen[1])
        self.ui.restore_setup.assert_not_called()
        self.assertEqual(self.ui.edits, [])
        self.assertEqual(self.ui.redos, ["existing redo"])

    def test_checked_pivot_uses_existing_undo_and_never_exports_preview_settings(self):
        planner = Mock()
        self.invoke(planner)
        planner.assert_called_once()
        expected = {"articulation":{"pivots":{"hood":[.25,.6,.35]}}}
        self.ui.restore_setup.assert_called_once_with((expected, {}))
        self.assertEqual(self.ui.edits, [("setup", ({},{}), (expected,{}))])
        self.assertEqual(self.ui.redos, [])
