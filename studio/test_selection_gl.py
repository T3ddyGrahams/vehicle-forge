"""Opt-in pixel tests. Set VF_TEST_SELECTION_GL=1 and run python studio/test_selection_gl.py.

Use the desktop Qt platform (a hidden widget), not Qt's offscreen QPA plugin.
"""
import os
import unittest
from unittest.mock import patch

import numpy as np


def panel(mesh, x=0., z=0., radius=.72, material=0):
    # The only internal edge runs from bottom left to top right.
    vertices = np.array([(x-radius,-radius,z), (x+radius,-radius,z),
                         (x+radius,radius,z), (x-radius,radius,z)], dtype="f")
    normals = np.tile(np.array([0,0,1], dtype="f"), (4,1))
    return mesh, material, vertices, normals, np.array([0,1,2,0,2,3], dtype="u4")


def changed(before, after):
    return np.max(np.abs(before.astype(int)-after), axis=2) > 4


def region(image, x=0., y=0., radius=.4):
    # The orthographic framing at 3:2 spans 3.8 world units horizontally.
    h, w = image.shape[:2]
    u, v, r = round(w/2+x*w/3.8), round(h/2-y*w/3.8), round(radius*w/3.8)
    return image[v-r:v+r, u-r:u+r]


@unittest.skipUnless(os.environ.get("VF_TEST_SELECTION_GL") == "1", "Requires desktop OpenGL")
class SelectionPixels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from preview_backend import configure
        configure()
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtWidgets import QApplication
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(int(os.environ.get("VF_GL_SAMPLES", "4")))
        QSurfaceFormat.setDefaultFormat(fmt)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import Qt
        from main import View
        v = self.view = View()
        v.setAttribute(Qt.WA_DontShowOnScreen)
        v.resize(480, 320)
        v.yaw = v.pitch = 0
        v.hidden = set()
        v.show()
        self.addCleanup(v.close)
        self.addCleanup(v.cleanup)
        self.app.processEvents()
        self.assertTrue(v.isValid(), "A working desktop OpenGL context is required")

    def frame(self):
        from PySide6.QtGui import QImage
        image = self.view.grabFramebuffer().convertToFormat(QImage.Format_RGBX8888)
        self.assertFalse(image.isNull())
        return np.frombuffer(image.constBits(), dtype="u1").reshape(
            image.height(), image.width(), 4)[:, :, :3].copy()

    def test_coincident_backing_never_replaces_exterior_paint(self):
        v = self.view
        v.doc = {"materials": [{}, {}]}
        v.rows = [dict(linear=(.04,.18,.65,1.),metallic=.45,roughness=.28),
                  dict(linear=(.002,.002,.002,1.),metallic=0.,roughness=.8)]
        exterior = panel(0)
        mesh, mat, xyz, normal, indices = panel(1, material=1)
        inside = mesh, mat, xyz, -normal, indices.reshape(-1,3)[:,::-1].ravel()
        center = (v.width()/2, v.height()/2)
        for preset in ("Photo Studio","Night","Outdoor Daylight"):
            v.world.choose(preset)
            v.parts = [exterior]
            target = region(self.frame())
            self.assertGreater(target[:,:,2].mean(),target[:,:,0].mean())
            # Depth tie order must be immaterial. The picker follows rasterization.
            for pair in ([inside,exterior],[exterior,inside]):
                v.parts = pair
                np.testing.assert_allclose(region(self.frame()),target,atol=1)
                self.assertEqual(pair[v.hit_surface(center)[0]][0],0)
            v.parts = [inside]
            self.frame()
            self.assertFalse(v.hit_surface(center))
            v.doc["materials"][1]["doubleSided"] = True
            self.assertEqual(v.hit_surface(center)[0],0)
            v.doc["materials"][1].clear()

    def test_neutral_card_exposure_and_coating_response(self):
        from preview_environment import World
        v=self.view
        v.doc={"materials":[{}]}
        v.rows=[dict(linear=(.18,.18,.18,1.),metallic=0.,roughness=.4)]
        v.parts=[panel(0)]
        v.world.load({"preset":"Photo Studio"})
        self.assertEqual(v.world.exposure,World().exposure)
        # Compare an 18% calibration patch against its own bracket, not an
        # absolute RGB threshold for an unknown vehicle or a night scene.
        def card(ev):
            v.world.exposure=ev
            return float(region(self.frame()).mean())
        low,neutral,high=map(card,(-2.,0.,2.))
        self.assertTrue(low<neutral<high)
        self.assertGreater(neutral-low,(high-neutral)/3)
        v.world.exposure=0.
        v.rows[0].update(metallic=.9,roughness=.15)
        with_probe=region(self.frame())
        v.world.reflections=0.
        self.assertTrue(changed(with_probe,region(self.frame())).any())

    def test_internal_edges_silhouette_and_legacy(self):
        v = self.view
        self.assertEqual(v.selection_style, "wireframe")
        v.parts = [panel(0)]
        base = self.frame()
        v.focus = ("mesh", 0)
        wire = self.frame()
        self.assertTrue(region(changed(base, wire)).any())
        self.assertFalse(region(changed(base, wire), -.35, .35, .12).any())
        from OpenGL import GL
        with patch.object(GL, "glBufferSubData", wraps=GL.glBufferSubData) as upload:
            np.testing.assert_array_equal(self.frame(), wire)
            v.selection_style = "outline"
            edge = changed(base, self.frame())
            self.assertTrue(region(edge, x=.72, radius=.1).any())
            self.assertFalse(region(edge, radius=.58).any())
            v.selection_style = "solid"
            self.assertTrue(region(changed(base, self.frame())).all())
            v.focus = None
            np.testing.assert_array_equal(self.frame(), base)
        upload.assert_not_called()

    def test_occlusion_hidden_and_changed_geometry(self):
        v = self.view
        v.parts = [panel(0), panel(1, z=.25, radius=.94)]
        base = self.frame()
        v.hidden = {1}
        rear = self.frame()
        v.hidden.clear()
        v.focus = ("mesh", 0)
        for style in ("wireframe", "outline"):
            with self.subTest(style=style):
                v.selection_style = style
                np.testing.assert_array_equal(self.frame(), base)
                v.hidden = {1}
                self.assertTrue(changed(rear, self.frame()).any())
                v.hidden.clear()
        v.parts = [panel(1, z=.25, radius=.94)]
        np.testing.assert_array_equal(self.frame(), base)

    def test_multiple_meshes_and_material_alpha(self):
        v = self.view
        v.doc = {"materials": [{"alphaMode":"BLEND"}, {"alphaMode":"MASK"}]}
        v.rows = [{"linear":(.32,.08,.04,.45)}, {"linear":(.5,.2,.1,0.)}]
        v.parts = [panel(0,-1.,radius=.41), panel(1,0.,radius=.41,material=1),
                   panel(2,1.,radius=.41)]
        base = self.frame()
        v.selection = frozenset(("mesh", i) for i in range(3))
        for style in ("wireframe", "outline"):
            with self.subTest(style=style):
                v.selection_style = style
                delta = changed(base, self.frame())
                for x in (-1.,1.):
                    self.assertTrue(region(delta, x, radius=.48).any())
                    self.assertFalse(region(delta, x-.19, .19, .07).any())
                self.assertFalse(region(delta, radius=.48).any())
        v.selection = frozenset()
        np.testing.assert_array_equal(self.frame(), base)
        v.focus = ("material", 0)
        self.assertTrue(region(changed(base, self.frame()), 1., radius=.48).any())

    def test_island_indices_and_emission_are_independent(self):
        from types import SimpleNamespace
        from lighting_panel import Surface
        v = self.view
        # The second draw has nonzero vertex and index offsets.
        v.parts = [panel(0,-1.,radius=.3),panel(1, .3)]
        base = self.frame()
        surface = Surface(1, v.parts[1][-1][:3], [1.,0.,0.], True)
        v.lighting = SimpleNamespace(overlay=[surface], preview=SimpleNamespace(isChecked=lambda:False))
        v.emissive = False
        for style in ("outline", "wireframe", "solid"):
            v.selection_style = style
            image = self.frame()
            delta = changed(base, image)
            self.assertTrue(region(delta, .3, 0., .1).any())
            self.assertFalse(region(delta, -.05, .35, .1).any())
        v.selection_style = "outline"
        v.emissive = True
        v.lighting.preview.isChecked = lambda:True
        self.assertTrue(region(changed(base, self.frame()), .65, -.35, .1).all())
        v.lighting.overlay = []
        np.testing.assert_array_equal(self.frame(), base)

    def test_mask_holes_over_other_selected_surfaces_and_resize(self):
        v = self.view
        v.doc = {"materials": [{},{"alphaMode":"MASK"}]}
        v.rows = [{},{"linear":(.2,.2,.3,0.)}]
        v.parts = [panel(0),panel(1,.25,.25,.28,1)]
        for size in ((480,320),(570,380)):
            v.resize(*size)
            self.app.processEvents()
            v.focus = ("mesh",0)
            first = self.frame()
            v.selection = frozenset({("mesh",0),("mesh",1)})
            np.testing.assert_array_equal(self.frame(), first)
            target = v.renderer.overlay.target
            self.assertEqual((target.width(),target.height()),(first.shape[1],first.shape[0]))

    def test_picker_obeys_visibility_and_selection_restores_gl_state(self):
        from OpenGL import GL
        v = self.view
        v.parts = [panel(0),panel(1,z=.25)]
        point = (v.width()/2,v.height()/2)
        def state():
            v.makeCurrent()
            return {key:np.asarray(GL.glGetIntegerv(key)).tolist() for key in
                    (GL.GL_CURRENT_PROGRAM, GL.GL_FRAMEBUFFER_BINDING, GL.GL_VIEWPORT,
                     GL.GL_POLYGON_MODE, GL.GL_DEPTH_FUNC, GL.GL_DEPTH_WRITEMASK,
                     GL.GL_COLOR_WRITEMASK, GL.GL_BLEND_EQUATION_RGB, GL.GL_ACTIVE_TEXTURE,
                     GL.GL_ARRAY_BUFFER_BINDING, GL.GL_ELEMENT_ARRAY_BUFFER_BINDING,
                     GL.GL_LINE_WIDTH, GL.GL_POLYGON_OFFSET_LINE, GL.GL_DEPTH_TEST)}
        self.frame()
        normal = state()
        self.assertEqual(v.hit_surface(point)[0],1)
        v.hidden={1}
        self.assertEqual(v.hit_surface(point)[0],0)
        v.focus=("mesh",0)
        for style in ("wireframe","outline","solid"):
            v.selection_style = style
            self.frame()
            self.assertEqual(state(), normal)


if __name__ == "__main__":
    unittest.main()
