"""Environment input, ground fitting and persistent preference boundaries."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QScrollArea, QVBoxLayout, QWidget

import main
from environment_library import PHOTOS
from environment_panel import EnvironmentPanel
from preview_environment import PRESETS, SURFACES, World, local_map, panorama, srgb_linear
from preview_world import geometry
from viewport import Parts


class EnvironmentPanelTests(unittest.TestCase):
    """Keep the live desktop, real preferences and optional photo provider out of these checks."""
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        host = self.host = QWidget()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        host.prefs = Mock()
        host.prefs.value.return_value = "{}"
        host.view = SimpleNamespace(world=World(), update=Mock())
        self.panel = EnvironmentPanel(host, QVBoxLayout(host))
        self.panel.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        self.panel.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(host.deleteLater)
        self.addCleanup(self.panel.hide)
        self.addCleanup(self.panel.save_timer.stop)

    def test_long_local_name_keeps_fields_and_reset_on_screen(self):
        panel = self.panel
        path = str(Path("folder") / ("long_panorama_" + "1234567890"*12 + ".exr"))
        panel.world.custom = path
        panel.world.choose("Custom HDRI")
        panel.sync(save=False)
        panel.resize(344,565)
        panel.show()
        for _ in range(3):
            self.app.processEvents()
        area = panel.findChild(QScrollArea)
        self.assertIn(path, panel.info.toolTip())
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        for row in panel.numeric_fields.values():
            if panel.isAncestorOf(row) and row.isVisibleTo(panel):
                right = row.reset.mapTo(area.widget(), row.reset.rect().topRight()).x()
                self.assertLess(right, area.viewport().width())
        self.host.prefs.setValue.assert_not_called()

    def test_units_do_not_change_saved_sun_or_exposure_and_keep_original_key(self):
        panel = self.panel
        original = next(name for name in PRESETS if name.startswith("GTA"))
        panel.choose(list(PRESETS).index(original))
        self.assertEqual(panel.preset.currentData(), original)
        self.assertNotIn(" · ", panel.preset.currentText())
        panel.world.tint = "#765432"
        panel.sync(save=False)
        self.assertIn(panel.world.tint, panel.color.toolTip())
        self.assertEqual(panel.color.icon().pixmap(16).toImage().pixelColor(8,8).name(), panel.world.tint)
        for key, unit, value in (("exposure", "EV", -4.75), ("azimuth", "°", -120),
                                 ("temperature", "K", 11000), ("height", "cm", 3.5)):
            spin = panel.controls[key][0]
            spin.setValue(value)
            self.assertTrue(spin.text().endswith(unit))
            self.assertEqual(getattr(panel.world,key), value)
        panel.save()
        saved = json.loads(self.host.prefs.setValue.call_args.args[1])
        self.assertEqual(saved, asdict(panel.world))
        self.assertEqual(saved["preset"], original)
        panel.numeric_fields["exposure"].reset.click()
        self.assertEqual(panel.world.exposure, PRESETS[original][-1])

    def test_photo_consent_preserves_credit_and_cancellation_does_not_download(self):
        panel = self.panel
        original = asdict(panel.world)
        name, item = next(iter(PHOTOS.items()))
        seen = []
        def decline(box):
            seen.append(box.text())
            self.assertEqual(box.defaultButton(), box.button(QMessageBox.Cancel))
            for value in (item.author, "Poly Haven", "CC0", "dl.polyhaven.org", "offline",
                          f"{item.length/1024**2:.1f} MiB"):
                self.assertIn(value, box.informativeText())
            for value in (item.url, item.sha, "https://polyhaven.com/license"):
                self.assertIn(value, box.detailedText())
            return QMessageBox.Cancel
        with patch("environment_library.cached", return_value=None), patch("environment_library.fetch") as fetch, \
                patch.object(QMessageBox, "exec", decline):
            panel.preset.setCurrentIndex(list(PRESETS).index(name))
            panel.preset.activated.emit(panel.preset.currentIndex())
            fetch.assert_not_called()
        self.assertEqual(len(seen), 1)
        self.assertEqual(asdict(panel.world), original)
        self.assertEqual(panel.preset.currentData(), panel.world.preset)


class WorldTests(unittest.TestCase):
    def test_linear_presets_and_bounded_cache(self):
        for name in list(PRESETS)[:-1]:
            w=World()
            w.choose(name)
            image=panorama(name)
            self.assertIs(image,panorama(name))
            self.assertEqual(image.shape,(384,768,3))
            self.assertTrue(np.isfinite(image).all())
            self.assertGreaterEqual(image.min(),0)
            self.assertAlmostEqual(np.linalg.norm(w.sun()),1.)
            saved=World()
            saved.load(asdict(w))
            self.assertEqual(w,saved)
        self.assertLessEqual(panorama.cache_info().currsize,3)
        self.assertGreater(panorama("Photo Studio").max(),1.)
        self.assertAlmostEqual(float(srgb_linear(.5)),.214041,5)

    def test_cube_axes_and_hdr_rle(self):
        with tempfile.TemporaryDirectory() as work:
            strip=Path(work)/"strip.png"
            colors=np.array([[255,0,0],[0,255,0],[0,0,255],[255,255,0],[255,0,255],[0,255,255]],"u1")
            Image.fromarray(np.tile(colors.repeat(16,0),(16,1,1))).save(strip)
            cube=local_map(strip)
            for x,y,k in ((48,16,0),(16,16,1),(32,0,2),(32,31,3),(32,16,4),(0,16,5)):
                np.testing.assert_array_equal(cube[y,x],colors[k]/255.)
            hdr=Path(work)/"lighting.hdr"
            header=b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 4 +X 8\n"
            scan=bytes((2,2,0,8,136,128,136,64,136,32,136,130))
            hdr.write_bytes(header+scan*4)
            np.testing.assert_allclose(local_map(hdr)[0,0],[2.,1.,.5])
            hdr.write_bytes(header+scan[:-1])
            with self.assertRaises(ValueError):
                local_map(hdr)
            Image.new("RGB",(32,32)).save(strip)
            with self.assertRaises(ValueError):
                local_map(strip)

    def test_road_uses_wheel_plane_and_heading_before_body_extremes(self):
        parts=Parts()
        for key,x,y in (("lf",1.,-.3),("lr",-1.,-.4),(None,0.,-.5)):
            parts.wheels.append(key)
            parts.append((0,0,np.array([[x,y,0.]])))
        bounds=(np.array([-2.,-.5,-1]),np.array([2.,.5,1.]))
        h,u,d,*_=geometry(SimpleNamespace(parts=parts,source_bounds=bounds),bounds)
        self.assertAlmostEqual(h,-.4)
        self.assertAlmostEqual(u,3.1/4)
        np.testing.assert_allclose(d,[1,0])

    def test_gui_sun_drag_scene_persistence_and_project_isolation(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as work, patch("main._verify_offline",True), \
                patch("workspace.HOME",Path(work)), patch("studio_library.HOME",Path(work)), \
                patch("activity.read_task",lambda parent,title,read:read()):
            ui=main.Studio()
            ui.setAttribute(Qt.WA_DontShowOnScreen)
            try:
                self.assertTrue(ui.open(main.ROOT/"examples/kiri86/kiri86.vehicle"))
                panel=ui.environment_panel
                view,w=ui.view,ui.view.world
                camera=(view.yaw,view.pitch,view.zoom,view.pan.tolist())
                config=deepcopy(ui.p["config"])
                panel.choose(list(PRESETS).index("Night"))
                for i in range(len(SURFACES)):
                    panel.surface(i)
                    self.assertEqual(w.ground,i)
                panel.surface(2)
                self.assertGreater(w.wet,0.)
                before=w.sun()
                view.light_drag(QPointF(90,-5))
                self.assertNotEqual(before,w.sun())
                self.assertEqual(camera,(view.yaw,view.pitch,view.zoom,view.pan.tolist()))
                panel.reset_light()
                np.testing.assert_allclose(before,w.sun())
                panel.controls["exposure"][0].setValue(1.75)
                panel.level.activated.emit(2)
                panel.save()
                other=World()
                other.load(json.loads(ui.prefs.value("previewWorld")))
                self.assertEqual(other,w)
                self.assertEqual(ui.p["config"],config)
            finally:
                ui.deleteLater()
                app.processEvents()
