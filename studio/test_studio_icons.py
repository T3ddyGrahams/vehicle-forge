"""Studio line icons at native and fractional desktop display scales."""
import unittest

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from studio_icons import line_icon


NAMES = """
overview import components materials lighting wheels glass interior physics sound donor damage
build diagnostics home open new save undo redo settings play pause stop cycle cube camera shading
wireframe solid grid axes frame focus eye eye-off sun search reset pin select isolate panels
maximize expand collapse chevron-down chevron-right chevron-up close folder mesh warning check
info palette picker mirror texture doors hood trunk volume muted loop fit chevron-left front rear
left right profile compare suspension steering collision seat output trash add remove
""".split()


def raster(icon, size, ratio=1., mode=QIcon.Normal, state=QIcon.Off):
    pix = icon.pixmap(QSize(size, size), ratio, mode, state)
    image = pix.toImage().convertToFormat(QImage.Format_RGBA8888)
    return pix, bytes(image.constBits())


class StudioIcons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_outlines_are_distinct_legible_and_inside_the_viewbox(self):
        for size in (16, 22):
            seen = set()
            for name in NAMES:
                with self.subTest(name=name, size=size):
                    icon = line_icon(name, "#f2f4f6")
                    self.assertIsNotNone(icon)
                    _, pixels = raster(icon, size)
                    alpha = pixels[3::4]
                    self.assertNotIn(alpha, seen)
                    seen.add(alpha)
                    self.assertGreater(sum(alpha), size * 140)
                    border = alpha[:size] + alpha[-size:] + alpha[::size] + alpha[size-1::size]
                    self.assertLess(max(border), 128)

    def test_device_pixels_are_never_scaled_twice(self):
        icon = line_icon("lighting", "#f2f4f6")
        physical = {}
        for size in (16, 18, 20, 22, 24, 32):
            for dpr in (1., 1.25, 1.5, 2.):
                with self.subTest(size=size, dpr=dpr):
                    pix, pixels = raster(icon, size, dpr)
                    target = int(size * dpr + .5)
                    self.assertEqual(pix.size(), QSize(target, target))
                    self.assertAlmostEqual(pix.devicePixelRatio(), dpr)
                    # The same device pixels can represent different logical
                    # sizes on different monitors. Edges should stay identical.
                    self.assertEqual(physical.setdefault(target, pixels), pixels)

    def test_states_respect_contrast_and_do_not_move(self):
        for color in ("#082d29", "#65ead2", "#f2f4f6"):
            icon = line_icon("build", color)
            pix, normal = raster(icon, 20)
            _, selected = raster(icon, 20, mode=QIcon.Selected, state=QIcon.On)
            _, active = raster(icon, 20, mode=QIcon.Active)
            _, disabled = raster(icon, 20, mode=QIcon.Disabled)
            self.assertEqual(normal, selected)
            self.assertNotEqual(normal, active)
            self.assertEqual(normal[3::4], active[3::4])
            self.assertGreater(sum(disabled[3::4]), 0)
            self.assertLess(sum(disabled[3::4]), sum(normal[3::4]) * .55)
            index = normal[3::4].index(max(normal[3::4]))
            self.assertEqual(pix.toImage().pixelColor(index % 20, index // 20).name(), color)

    def test_cached_results_are_independently_editable(self):
        icon = line_icon("open", "#65ead2", 19)
        other = line_icon("open", "#65EAD2", 19)
        self.assertEqual(icon.cacheKey(), other.cacheKey())
        pixmap = QPixmap(19, 19)
        pixmap.fill()
        icon.addPixmap(pixmap)
        self.assertNotEqual(icon.cacheKey(), other.cacheKey())
        self.assertEqual(other.cacheKey(), line_icon("open", "#65ead2", 19).cacheKey())
        self.assertNotEqual(raster(icon, 19)[1], raster(other, 19)[1])

    def test_supported_sizes_share_the_same_contour_and_keep_caller_alpha(self):
        ordinary = line_icon("wheels", "#65ead2", 16)
        faded = line_icon("wheels", "#8065ead2", 22)
        self.assertEqual(ordinary.cacheKey(), line_icon("wheels", "#65ead2", 22).cacheKey())
        self.assertNotEqual(ordinary.cacheKey(), faded.cacheKey())
        for size in (16, 20, 22):
            full = raster(ordinary, size)[1][3::4]
            half = raster(faded, size)[1][3::4]
            self.assertTrue(all(abs(a * 128 / 255 - b) <= 1 for a, b in zip(full, half)))

    def test_unsupported_requests_defer_to_platform_fallback(self):
        self.assertIsNone(line_icon("unknown", "#ffffff"))
        self.assertIsNone(line_icon(0xe80f, "#ffffff"))
        self.assertIsNone(line_icon("open", "invalid-colour"))
        self.assertIsNone(line_icon("open", "#ffffff", 0))
