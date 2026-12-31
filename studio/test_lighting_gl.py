"""Optional real framebuffer checks. Use VF_TEST_SELECTION_GL=1 on a desktop GL driver."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np


@unittest.skipUnless(os.environ.get("VF_TEST_SELECTION_GL")=="1","Requires desktop OpenGL")
class LightingPixels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from preview_backend import configure
        configure()
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtWidgets import QApplication
        fmt=QSurfaceFormat()
        fmt.setVersion(2,1)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        QSurfaceFormat.setDefaultFormat(fmt)
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        import main
        from PySide6.QtCore import Qt
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for setting in (patch("main._verify_offline",True),
                        patch("workspace.HOME",Path(tmp.name)),
                        patch("studio_library.HOME",Path(tmp.name)),
                        patch("activity.read_task",lambda parent,title,read:read())):
            setting.start()
            self.addCleanup(setting.stop)
        self.h=h=main.Studio()
        h.setAttribute(Qt.WA_DontShowOnScreen)
        h.resize(1440,940)
        h.open(main.ROOT/"examples/kiri86/kiri86.vehicle")
        h.show()
        self.app.processEvents()
        self.v=v=h.view
        self.assertTrue(v.isValid())
        h.guides.setChecked(False)
        v.perspective=True
        v.lines=[]

    def tearDown(self):
        self.v.simulator.enable(False)
        self.h.hide()
        self.v.cleanup()
        self.h.deleteLater()
        self.app.processEvents()

    def frame(self):
        from PySide6.QtGui import QImage
        image=self.v.grabFramebuffer().convertToFormat(QImage.Format_RGBX8888)
        return np.frombuffer(image.constBits(),np.uint8).reshape(image.height(),image.width(),4)[:,:,:3].astype(float)

    def test_reopening_uses_the_same_images_only_for_identical_embedded_bytes(self):
        v,h=self.v,self.h
        h.reset()
        initial=self.frame()
        r=v.renderer
        uploads=r.uploads
        self.assertGreater(uploads,0)
        self.assertTrue(h.open(h.path,confirmed=True))
        h.guides.setChecked(False)
        h.reset()
        again=self.frame()
        self.assertEqual(uploads,r.uploads)
        self.assertLess(float(np.abs(initial-again).mean()),.05)
        changed=bytes(v.blob[:-1])+bytes([v.blob[-1]^1])
        self.assertFalse(r.can_reuse_textures(v,v.source,v.doc,changed))
        different=deepcopy(v.doc)
        different["images"][0]["uri"]="local.png"
        self.assertFalse(r.can_reuse_textures(v,v.source,different,v.blob))
        v.dirty_images.add("changed")
        self.assertFalse(r.can_reuse_textures(v,v.source,v.doc,v.blob))
        v.dirty_images.clear()

    def test_level_orthographic_studio_keeps_the_rig_out_of_the_camera(self):
        v,h=self.v,self.h
        v.world.choose("Photo Studio")
        v.world.quality=1
        v.world.glossy=True
        v.world.backdrop=True
        v.world.exposure=0.
        v.world.ground_reflection=1.
        self.frame()
        env=v.renderer.environment
        count=env.mirror.draws,env.stage.builds,v.renderer.uploads
        for direction in (3,1,5,2):
            h.camera(direction)
            frame=self.frame()
            self.assertEqual((env.mirror.draws,env.stage.builds,v.renderer.uploads),count)
            # A horizontal camera has no forward intersection with the floor.
            # The backdrop stays textured and the softboxes remain reflection-only.
            wall=frame[:frame.shape[0]//10, :frame.shape[1]//2]
            self.assertGreater(wall.std(),.5)
            self.assertLess(float((wall>247).mean()),.01)
            self.assertGreater(frame.std(),2.)
        h.camera(0)
        self.frame()
        self.assertEqual(count[1:],(env.stage.builds,v.renderer.uploads))

    def test_environment_restore_and_reset_do_not_repaint_project(self):
        from preview_environment import World
        h,v=self.h,self.v
        saved=deepcopy(h.p)
        default=World()
        self.assertEqual((default.preset,default.exposure),("Photo Studio",0.))
        v.world.load({"preset":"Night","exposure":-.4})
        night=World()
        night.choose("Night")
        self.assertEqual(v.world.direct,night.direct)
        self.assertEqual(v.world.exposure,-.4)
        h.environment_panel.studio_reset.click()
        self.assertEqual((v.world.preset,v.world.exposure),("Photo Studio",0.))
        self.assertEqual(v.world.ambient,default.ambient)
        self.assertEqual(h.p,saved)

    @unittest.skipUnless(os.environ.get("VF_TEST_COMPILE_PROJECT"),"Needs an isolated authorised local project")
    def test_review_through_native_package(self):
        """Opt in to a real compiler worker. Never install, launch or change project files."""
        from import_dialog import collect,ImportReview
        import time
        h=self.h
        path=Path(os.environ["VF_TEST_COMPILE_PROJECT"]).resolve(strict=True)
        before=path.read_bytes()
        self.assertTrue(h.open(path,confirmed=True))
        report=collect(h)
        self.assertIsNotNone(report)
        self.assertFalse([x for x in report["issues"] if x.get("internal")])
        self.assertIn("lampSwitches",report["measurements"])
        review=ImportReview(h,report)
        self.assertTrue(review.install.isEnabled(),report["issues"])
        self.assertTrue(review.compile.isEnabled())
        review.compile.click()
        self.assertIsNotNone(h.proc)
        until=time.monotonic()+1200
        while h.proc and time.monotonic()<until:
            self.app.processEvents()
            time.sleep(.025)
        if h.proc:
            h.cancel_job()
            self.fail("Compilation timeout")
        self.assertFalse(h.last_error,h.last_error)
        self.assertEqual(before,path.read_bytes())

    def test_studio_probe_mirror_and_selected_surface(self):
        from project_sections import Page
        from PySide6.QtCore import QPointF
        v,h = self.v,self.h
        h.navigate(Page.MATERIALS)
        v.world.choose("Photo Studio")
        v.world.quality=1
        v.world.glossy=True
        v.world.backdrop=True
        v.world.shadows=True
        v.selection_style="outline"
        lit=self.frame()
        env=v.renderer.environment
        self.assertTrue(env.room)
        self.assertIsNotNone(env.irradiance)
        self.assertGreaterEqual(env.width,2048)
        counts=env.stage.builds,env.mirror.draws,v.renderer.uploads
        self.frame()
        self.assertEqual(counts,(env.stage.builds,env.mirror.draws,v.renderer.uploads))
        v.world.backdrop=False
        self.assertGreater(np.mean(abs(self.frame()-lit)),1.)
        v.world.backdrop=True
        v.world.reflections=0.
        self.assertGreater(np.mean(abs(self.frame()-lit)),.25)
        v.world.reflections=1.
        v.yaw+=12
        self.frame()
        self.assertEqual(env.stage.builds,counts[0])
        self.assertGreater(env.mirror.draws,counts[1])
        self.assertEqual(v.renderer.uploads,counts[2])
        self.assertLessEqual(len(env.maps),3)
        at=(v.width()*.5,v.height()*.5)
        hit=v.hit_surface(at)
        self.assertIsNotNone(hit)
        # Compare the accelerated path to the exact triangle-only intersection.
        with patch.object(v.renderer,"pick_bounds",None):
            self.assertEqual(hit,v.hit_surface(at))
        v.click_at(QPointF(*at),False)
        self.assertEqual(v.parts[hit[0]][1],h.material.currentIndex())
        self.assertEqual(h.active_section,Page.MATERIALS)
        self.assertTrue(h.mesh_items[v.parts[hit[0]][0]].isSelected())
        h.chrome.note.sync()
        self.assertTrue(h.chrome.note.isVisible())
        v.hidden={v.parts[hit[0]][0]}
        h.chrome.note.sync()
        self.assertFalse(h.chrome.note.isVisible())
        v.hidden.clear()
        v.world.choose("Soft studio")
        self.frame()
        self.assertEqual(env.room,0)
        self.assertEqual(env.width,768)

    def test_colour_and_surface_edits_reuse_buffers_and_restore_source(self):
        h,v=self.h,self.v
        h.navigate(2)
        h.select_material(0)
        v.selection_style="outline"
        v.world.choose("Photo Studio")
        selection=v.selection
        source=self.frame()
        r=v.renderer
        ids=(r.uploads,r.environment.atlas.redraws,*r.buffers)
        h.material_editor.change("baseColorFactor",[.005,.09,.85,1.])
        edited=self.frame()
        self.assertGreater(np.mean(abs(edited-source)),2.)
        h.material_editor.change("roughnessFactor",.85)
        self.assertGreater(np.mean(abs(self.frame()-edited)),.1)
        self.assertEqual(selection,v.selection)
        self.assertEqual(ids,(r.uploads,r.environment.atlas.redraws,*r.buffers))
        h.material_editor.set_source_preview(True)
        np.testing.assert_allclose(self.frame(),source,atol=2.)
        v.world.choose("Sunset")
        sunset=self.frame()
        v.world.azimuth+=160
        self.assertGreater(np.mean(abs(self.frame()-sunset)),1.)
        self.assertFalse(r.environment.atlas.disabled)

    def test_texture_replacement_mask_culling_and_led_coverage(self):
        import base64
        from io import BytesIO
        from PIL import Image
        def swatch(rgb):
            buf=BytesIO()
            Image.new("RGB",(8,8),rgb).save(buf,"PNG")
            return "data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode("ascii")

        h,v=self.h,self.v
        h.navigate(2)
        h.select_material(0)
        h.tree.clearSelection()
        e=h.material_editor
        e.change("baseColorFactor",[1.,1.,1.,1.])
        e.texture("baseColorTexture",swatch((180,5,0)))
        red=self.frame()
        cost=v.renderer.bytes
        for rgb in [(0,155,0),(0,0,180)]:
            e.texture("baseColorTexture",swatch(rgb))
            result=self.frame()
            self.assertGreater(abs(result-red).mean(),2.)
            self.assertEqual(cost,v.renderer.bytes)
        e.change("alphaMode","MASK")
        e.texture("opacityTexture",swatch((0,0,0)))
        hidden=self.frame()
        self.assertGreater(abs(result-hidden).mean(),2.)
        e.texture("opacityTexture",swatch((255,255,255)))
        np.testing.assert_allclose(self.frame(),result,atol=2.)
        e.change("doubleSided",False)
        self.frame()
        e.restore()
        h.override.setCurrentIndex(h.override.findData("glass"))
        h.apply_role()
        e.change("baseColorFactor",[.1,.4,.7,.14])
        transparent=self.frame()
        e.change("baseColorFactor",[.1,.4,.7,.85])
        self.assertGreater(abs(self.frame()-transparent).mean(),1.)
        e.restore()
        h.lighting.show_simulator()
        sim=v.simulator
        sim.pause()
        sim.set_states("low")
        v.yaw,v.pitch,v.zoom=-65,10,1.05
        v.world.choose("Night")
        self.app.processEvents()
        lamps=[o for o in sim.optics if o.kind=="low" and o.surface]
        self.assertTrue(lamps)
        def masked(rgb):
            for optic in lamps:
                optic.surface=optic.surface._replace(mask=swatch(rgb))
            sim.surfaces=[o.surface for o in sim.optics if o.surface]
            sim.merged=None
            return self.frame()
        on=masked((255,255,255))
        black=masked((0,0,0))
        self.assertGreater(np.count_nonzero(abs(on-black)>50),20)
        self.assertFalse(v.warnings)

    def test_projection_temperature_wetness_and_animation(self):
        h,v=self.h,self.v
        before=deepcopy(h.p["config"])
        h.lighting.show_simulator()
        sim=v.simulator
        sim.pause()
        v.world.choose("Night")
        v.world.surface(1)
        v.yaw,v.pitch,v.zoom=-57,23,.44
        v.pan[:]=(-1.,.51)
        self.app.processEvents()
        off=self.frame()
        def road(pixels):
            return pixels[round(.72*len(pixels)):].mean(axis=(0,1))
        sim.set_states("low")
        sim.set_temperature(3000)
        warm=self.frame()
        self.assertGreater(road(warm)[0],road(off)[0]+3.)
        sim.set_temperature(11000)
        cold=self.frame()
        self.assertGreater(road(warm)[0]-road(warm)[2],road(cold)[0]-road(cold)[2]+5.)
        sim.set_states("high")
        high=self.frame()
        # High beam narrows the footprint. Averages alone cancel opposite changes.
        self.assertGreater(road(abs(high-cold)).max(),5.)
        v.world.surface(2)
        self.assertGreater(abs(self.frame()-high).mean(),1.)
        v.yaw,v.pitch,v.zoom=48,17,.62
        v.pan[:]=(.56,.18)
        sim.all_off()
        dark=self.frame()
        sim.set_states("brake","hazards")
        sim.seek(.1)
        flash=self.frame()
        sim.seek(.44)
        brake=self.frame()
        self.assertGreater(abs(flash-brake).mean(),.1)
        self.assertGreater(road(brake)[0],road(dark)[0]+2.)
        sim.set_states("reverse")
        self.assertGreater(road(self.frame())[2],road(dark)[2]+1.)
        self.assertEqual(h.p["config"],before)
        self.assertFalse(v.warnings)
