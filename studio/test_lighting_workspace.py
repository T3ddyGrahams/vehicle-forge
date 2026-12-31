"""Light workspace gestures, property provenance and simulation-only isolation."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from main import Studio
from test_lamp_simulation import scene, chip, preview
from test_light_simulator import KIRI, PANEL


class LightingWorkspace(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        settings = patch("reference_data.settings")
        self.addCleanup(settings.stop)
        settings.start().return_value.is_file.return_value=False
        with patch("main.runners.detect"):
            self.host = h = Studio()
        h.setAttribute(Qt.WA_DontShowOnScreen)
        h.backup.stop()
        self.panel = h.lighting
        self.sim = self.panel.simulator

    def load(self,source=KIRI,*,enable=True):
        self.host.open(source)
        self.host.navigate(11)
        self.before = deepcopy(self.host.p["config"])
        if enable:
            self.panel.show_simulator()
            self.sim.pause()
            self.sim.seek(0)
        return self.panel,self.sim

    def tearDown(self):
        self.sim.enable(False)
        self.host.hide()
        self.host.deleteLater()
        self.app.processEvents()

    def test_first_visible_scan_keeps_events_live_and_prepares_both_editors_once(self):
        import threading
        import light_simulator, lighting_panel
        from PySide6.QtCore import QTimer
        from unittest.mock import patch
        host = self.host
        host.open(KIRI)
        events = threading.Event()
        seen = []
        pulse = QTimer()
        pulse.timeout.connect(events.set)
        pulse.start(12)
        self.addCleanup(pulse.stop)
        resolve, collect = lighting_panel.resolve_auto, light_simulator.collect
        def scan(*args):
            seen.append((threading.get_ident(), events.wait(1.0)))
            return resolve(*args)
        with patch.object(host, "isVisible", return_value=True), \
                patch("lighting_panel.resolve_auto", side_effect=scan) as detect, \
                patch("light_simulator.collect", wraps=collect) as prepare:
            host.navigate(11)
            host.navigate(0)
            host.navigate(11)
            self.assertTrue(self.sim.available)
            self.assertEqual(len(seen),1)
            self.assertNotEqual(seen[0][0],threading.get_ident())
            self.assertTrue(seen[0][1])
            self.assertEqual(detect.call_count,1)
            self.assertEqual(prepare.call_count,1)
            self.assertFalse(host.reading)
            self.assertFalse(host.dirty_tick.signalsBlocked())
            self.assertFalse(host.backup.signalsBlocked())

    def test_cancelled_scan_allows_reopening_without_losing_edits(self):
        from project_sections import Page
        from concurrent.futures import CancelledError
        host=self.host
        host.open(KIRI)
        before=deepcopy(host.p)
        with patch.object(host, "isVisible", return_value=True), \
                patch("activity.read_task",side_effect=CancelledError):
            host.navigate(Page.LIGHTING)
        self.assertEqual(host.active_section, Page.OVERVIEW)
        self.assertIsNone(self.panel.token)
        self.assertFalse(host.dirty_tick.signalsBlocked())
        host.navigate(Page.LIGHTING)
        self.assertTrue(self.sim.available)
        self.assertEqual(host.p,before)

    def test_tab_changes_keep_switches_and_single_renderer(self):
        p,s = self.load(enable=False)
        self.assertFalse(s.enabled)
        self.assertTrue(s.available)
        self.assertFalse(s.main.isHidden())
        s.buttons["low"].setChecked(True)
        self.assertTrue(s.enabled)
        self.assertTrue(s.lights)
        s.set_states("low","brake")
        for i in (0,1,2,0):
            p.mode.setCurrentIndex(i)
            self.assertFalse(s.isHidden())
            self.assertIs(s,self.host.view.simulator)
            self.assertEqual({b.kind for b in s.lights},{"low","brake"})
        self.assertEqual(self.before,self.host.p["config"])

    def test_all_on_holds_lit_phase_and_restore_recovers_selection(self):
        p,s = self.load()
        s.set_states("low","brake")
        s.seek(.42)
        s.all_button.click()
        self.assertTrue(s.steady)
        self.assertEqual(s.available,s.states)
        self.assertFalse(s.clock.isActive())
        kinds = {b.kind for b in s.lights}
        self.assertTrue({"left","right","high"}<=kinds)
        s.restore_button.click()
        self.assertFalse(s.steady)
        self.assertEqual(s.states,{"low","brake"})
        self.assertAlmostEqual(s.now(),.42)
        self.assertFalse(s.playing)
        s.off_button.click()
        self.assertFalse(s.lights)
        s.restore_button.click()
        self.assertEqual(s.states,{"low","brake"})
        s.cycle.setChecked(True)
        s.pause()
        s.seek(.1)
        self.assertEqual({b.kind for b in s.lights},{s.group.itemData(0)})
        s.cycle.setChecked(False)
        self.assertEqual({b.kind for b in s.lights},{"low","brake"})
        self.assertEqual(self.before,self.host.p["config"])

    def test_true_mirror_and_side_repeaters_share_one_signal_path(self):
        p,s = self.load()
        host,data,records = scene(3)
        for i,socket in enumerate(("indicator_lf","indicator_lm","indicator_lm1")):
            key = chip(data,records,i,socket,"front" if not i else "side")
            if i==2:
                data["switches"][key].update(contact="indicator_lm1",joint="mirror_glass_l",
                                               contactPosition=[-.9,.8,.5])
        records.clear()
        s.records, s.space, s.optics = preview(host,data,records)
        self.assertEqual([o.repeater for o in s.optics],["","side","mirror"])
        s.available = {"left","side","mirror"}
        s.populate()
        lit = lambda:[o.repeater for o in s.optics if any(o.surface.color)]
        s.set_states("left")
        self.assertEqual(lit(),["","side","mirror"])
        s.mode.setCurrentIndex(1)
        self.assertEqual(lit(),[""])
        s.set_states("mirror")
        self.assertEqual(lit(),["mirror"])
        s.set_states("side","mirror")
        self.assertEqual(lit(),["side","mirror"])
        self.assertEqual(len(s.lights),2)
        s.set_states("left","mirror","side")
        self.assertEqual(len(s.lights),3)
        s.seek(.4)
        self.assertEqual(lit(),[])
        self.assertEqual(self.before,self.host.p["config"])

    def test_pick_solo_and_single_projector_do_not_change_pair(self):
        p,s = self.load()
        selected = next(o for o in s.optics if o.kind=="low" and o.surface)
        part = selected.surface
        with patch.object(self.host.view,"hit_surface",return_value=(part.index,int(part.indices[0]))):
            p.pick((10,40),False)
        self.assertEqual(p.mode.currentIndex(),0)
        self.assertEqual(len(p.keys()),1)
        self.assertIn(selected.key,{o.key for o in p.selected_optics()})
        label,pos = p.selection_anchor()
        self.assertIn("Headlight",label)
        self.assertTrue(np.all(np.isfinite(pos)))
        s.set_states("low","tail")
        s.solo_button.click()
        self.assertEqual({b.kind for b in s.lights},{"low"})
        self.assertEqual(len(s.lights),1)
        s.restore_button.click()
        self.assertEqual(s.states,{"low","tail"})
        p.mode.setCurrentIndex(2)
        self.assertTrue(s.link.isChecked())
        self.assertIn("Headlight",p.selection_anchor()[0])
        self.assertTrue(p.overlay)
        selected_parts = [part for part in s.combined(p.overlay) if part.selected]
        self.assertTrue(all(part.index==selected.surface.index for part in selected_parts))
        self.assertEqual(len([part for part in s.combined(p.overlay) if not part.selected]),len(s.surfaces))
        s.link.setChecked(False)
        self.assertFalse(p.overlay)
        s.link.setChecked(True)
        self.assertTrue(p.overlay)
        s.set_states("low")
        old = s.lights
        self.assertEqual(len(old),2)
        s.fields["power"].setValue(0.)
        self.assertEqual(len(s.lights),1)
        self.assertIn(s.lights[0],old)
        self.assertNotEqual(s.lights[0].key,selected.key)
        p.history()
        self.assertEqual(old,s.lights)
        s.left_button.click()
        self.assertEqual(len(s.lights),1)
        one = s.lights
        s.right_button.click()
        self.assertEqual(len(s.lights),1)
        self.assertNotEqual(one,s.lights)
        s.restore_button.click()
        self.assertEqual(old,s.lights)
        self.assertEqual(self.before,self.host.p["config"])

    def test_preview_input_grouped_cancel_reset_and_unbounded_source(self):
        p,s = self.load()
        s.set_states("low")
        s.group.setCurrentIndex(s.group.findData("low"))
        control = s.field_rows["power"]
        original = s.tuning()
        beam = s.lights
        with patch("light_simulator.collect",side_effect=AssertionError("rescan")):
            slider = control.slider
            slider.setSliderDown(True)
            for value in (28,60,39):
                control.field.setValue(value)
            slider.setSliderDown(False)
            self.assertEqual(len(p.undo),1)
            self.assertNotEqual(beam,s.lights)
            p.history()
            self.assertEqual(s.lights,beam)
            self.assertEqual(s.tuning(),original)
            p.history(True)
            self.assertEqual(control.field.value(),39.)
            slider.setSliderDown(True)
            control.field.setValue(70.)
            control._cancel()
            self.assertEqual(control.field.value(),39.)
            self.assertEqual(len(p.undo),1)
            control.reset.click()
            self.assertEqual(s.lights,beam)
            self.assertEqual(s.tuning(),original)
            next(o for o in s.optics if o.kind=="low").photometry={"power":27000.5}
            s.load_values()
            self.assertEqual(control.field.value(),27000.5)
            self.assertTrue(control.slider.isEnabled())
        self.assertEqual(self.before,self.host.p["config"])

    def test_colour_entry_srgb_and_surface_drag_update_only_selected_indices(self):
        p,s = self.load(PANEL)
        p.mode.setCurrentIndex(0)
        p.tree_items["8:0"].setSelected(True)
        p.change(dict(role="low",color=[.1,.4,.7],strength=3,mask="Solid"))
        original = deepcopy(self.host.p["config"])
        s.set_states("low")
        self.assertTrue(p.selected)
        old = p.strength.value()
        overlay = s.combined(p.overlay)
        p.tint.entry.setText("#0080FF")
        p.tint.commit()
        self.assertAlmostEqual(p.color[1],.2158605,places=5)
        p.tint.entry.setText("invalid")
        p.tint.commit()
        self.assertEqual(p.tint.entry.text(),"#0080FF")
        count = len(p.undo)
        with patch("light_simulator.collect",side_effect=AssertionError("full scan")):
            p.power.slider.setSliderDown(True)
            for x in (4.,8.,12.):
                p.strength.setValue(x)
            p.power.slider.setSliderDown(False)
            self.assertEqual(len(p.undo),count+1)
            self.assertIs(overlay,s.combined(p.overlay))
            for o in p.selected:
                if o.kind=="low":
                    np.testing.assert_allclose(o.surface.color,np.array(p.color)*12)
        self.assertEqual(self.host.p["config"],original)
        p.history()
        self.assertEqual(p.strength.value(),old)
        p.history(True)
        p.apply()
        self.assertEqual(p.changes["8:0"]["strength"],12.)
        p.history()
        self.assertEqual(self.host.p["config"],original)

    def test_position_drag_can_be_cancelled_and_undone_from_projection(self):
        p,s = self.load()
        s.set_states("low")
        p.mode.setCurrentIndex(1)
        e = p.emitters
        field = e.controls[0]
        before = e.snapshot()
        target = self.host.view.selected
        old = e.values(target)[0]
        with patch("light_simulator.collect",side_effect=AssertionError("full scan")):
            field.slider.setSliderDown(True)
            for offset in (.01,.02,.03):
                field.field.setValue(old+offset)
            field._cancel()
            self.assertEqual(e.snapshot(),before)
            self.assertFalse(p.undo)
        field.slider.setSliderDown(True)
        field.field.setValue(old+.01)
        field.field.setValue(old+.04)
        field.slider.setSliderDown(False)
        self.assertEqual(len(p.undo),1)
        now = e.snapshot()
        p.mode.setCurrentIndex(2)
        p.history()
        self.assertEqual(e.snapshot(),before)
        p.history(True)
        self.assertEqual(e.snapshot(),now)
        p.mode.setCurrentIndex(1)
        field.reset.click()
        self.assertEqual(e.snapshot(),before)

    def test_occluding_glass_only_yields_to_an_actual_visible_lamp(self):
        p,s = self.load()
        view = self.host.view
        lamp = next(o.surface for o in s.optics if o.kind=="low" and o.surface)
        source = (lamp.index,int(lamp.indices[0]))
        others = [i for i,part in enumerate(view.parts) if
                  0<=part[1]<len(view.rows) and not any(q.index==i for q in s.surfaces)]
        cover = others[0],0
        opaque = next(i for i in others if view.parts[i][1]!=view.parts[cover[0]][1]),0
        mat = lambda pair:view.rows[view.parts[pair[0]][1]]
        with patch.dict(mat(cover),role="glass"),patch.dict(mat(opaque),role="paint"):
            with patch.object(view,"hit_surface",side_effect=[cover,source]) as ray:
                self.assertEqual(p.hit_light((21,41)),source)
                self.assertEqual(ray.call_args.kwargs["skip"],{cover[0]})
            with patch.object(view,"hit_surface",side_effect=[cover,opaque,source]) as ray:
                self.assertEqual(p.hit_light((21,41)),cover)
                self.assertEqual(ray.call_count,2)
            with patch.object(view,"hit_surface",side_effect=[opaque,source]) as ray:
                self.assertEqual(p.hit_light((21,41)),opaque)
                self.assertEqual(ray.call_count,1)
            with patch.object(view,"hit_surface",side_effect=[cover,None]):
                self.assertEqual(p.hit_light((21,41)),cover)

    def test_advanced_guides_group_drag_and_cancel_does_not_save(self):
        from lighting_editor import edit
        from property_controls import NumericField
        from PySide6.QtWidgets import QDialog, QPushButton
        self.load()

        def inspect(dialog):
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            controls = {c.accessibleName():c for c in dialog.findChildren(NumericField)}
            self.assertEqual(set(controls),{"X","Y","Z","Yaw","Pitch"})
            control = controls["X"]
            initial = control.field.value()
            control.slider.setSliderDown(True)
            for x in (.02,.04,.06):
                control.field.setValue(initial+x)
            control.slider.setSliderDown(False)
            self.assertAlmostEqual(control.field.value(),initial+.06,places=6)
            buttons = {b.text():b for b in dialog.findChildren(QPushButton)}
            buttons["Undo"].click()
            self.assertAlmostEqual(control.field.value(),initial,places=6)
            buttons["Redo"].click()
            self.assertAlmostEqual(control.field.value(),initial+.06,places=6)
            control.slider.setSliderDown(True)
            control.field.setValue(initial+.09)
            control._cancel()
            self.assertAlmostEqual(control.field.value(),initial+.06,places=6)
            dialog.reject()
            return 0

        with patch.object(QDialog,"exec",new=inspect):
            edit(self.host)
        self.assertEqual(self.before,self.host.p["config"])

    def test_selection_change_discards_pending_preview_without_stale_glow(self):
        p,s = self.load(PANEL)
        p.mode.setCurrentIndex(0)
        p.tree_items["8:0"].setSelected(True)
        p.change(dict(role="low",color=[.1,.4,.7],strength=3,mask="Solid"))
        original = deepcopy(self.host.p["config"])
        s.set_states("low")
        old = s.lights
        p.mask.setCurrentText("Neutral highlights")
        surfaces = s.combined(None)
        self.assertTrue(any(part.mask=="neutral" for part in surfaces))
        p.strength.setValue(19)
        self.assertIs(s.combined(None),surfaces)
        self.assertNotEqual(s.lights,old)
        p.tree.clearSelection()
        self.assertEqual(s.lights,old)
        self.assertIs(s.combined(None),s.surfaces)
        self.assertFalse(s.draft_optics)
        self.assertFalse(p.pending)
        self.assertEqual(self.host.p["config"],original)

    def test_isolated_panel_relight_clears_opposite_glow_and_projector(self):
        from panel_preview import Pose
        _, s = self.load()
        s.set_states("low")
        original = s.lights
        self.assertEqual(len(original), 2)
        optics = {o.side:o for o in s.optics if o.kind == "low" and o.surface}
        self.assertEqual(set(optics), {"left", "right"})
        # The production pose filter operates on the original mesh and vertex IDs.
        pose = Pose.__new__(Pose)
        pose.base = pose.parts = s.view.parts
        pose.groups = {side:[(o.surface.index, o.surface.indices, None, None)]
                       for side,o in optics.items()}
        s.openings.pose = pose
        for side in ("left", "right"):
            s.view.parts = pose.isolate(side)
            s.relight()
            self.assertEqual(len(s.lights), 1)
            self.assertIn(s.lights[0], original)
            for other, optic in optics.items():
                self.assertEqual(any(optic.surface.color), side == other)
            if side == "left":
                first = s.lights[0]
            else:
                self.assertNotEqual(first, s.lights[0])
        s.view.parts = pose.isolate()
        s.relight()
        self.assertEqual(s.lights, original)
        self.assertTrue(all(any(o.surface.color) for o in optics.values()))
        self.assertEqual(self.before, self.host.p["config"])

    def test_visible_names_keep_source_and_socket_details(self):
        p, s = self.load()
        part = next(o.surface for o in s.optics if o.kind == "low" and o.surface)
        with patch.object(self.host.view, "hit_surface", return_value=(part.index, int(part.indices[0]))):
            p.pick((10, 40), False)
        self.assertIn("headlight", p.quick.currentText().lower())
        self.assertNotIn(p.quick.currentData(), p.quick.currentText())
        self.assertTrue(p.quick.currentData(Qt.ToolTipRole))
        p.mode.setCurrentIndex(1)
        combo = p.emitters.combo
        names = [combo.itemText(i) for i in range(combo.count())]
        self.assertTrue(names)
        self.assertEqual(len(names), len(set(names)))
        for i, name in enumerate(names):
            socket = p.emitters.records[combo.itemData(i)][0]
            self.assertNotIn(socket, name)
            self.assertIn(socket, combo.itemData(i, Qt.ToolTipRole))
        p.mode.setCurrentIndex(2)
        self.assertFalse(s.hint.isHidden())
        self.assertTrue(s.summary.isHidden())
        self.assertIn("Preview only", s.hint.text())
        self.assertIn("Offline estimate", s.header.toolTip())
        self.assertEqual(self.before, self.host.p["config"])
