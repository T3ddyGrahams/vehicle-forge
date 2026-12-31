"""Original Studio outlines. QIcon picks the matching physical size on each screen."""
from functools import lru_cache
from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap, QTransform


class _Outline(QPainterPath):
    """Geometry in a common 24-unit square with round strokes and open counters."""

    def line(self, x, y, *points):
        self.moveTo(x, y)
        for i in range(0, len(points), 2):
            self.lineTo(points[i], points[i+1])

    def polygon(self, *points):
        self.line(*points)
        self.closeSubpath()

    def box(self, x, y, w, h, radius=1):
        self.addRoundedRect(QRectF(x, y, w, h), radius, radius)

    def circle(self, x, y, radius):
        self.addEllipse(QPointF(x, y), radius, radius)

    def rays(self, n, start, end, angle=0):
        for i in range(n):
            a = 2*pi*i/n + angle
            x, y = cos(a), sin(a)
            self.line(12+x*start, 12+y*start, 12+x*end, 12+y*end)


def _vehicle(p, name):
    """Workspace and component tools."""
    if name == "overview":
        for x in (3, 14):
            for y in (3, 14):
                p.box(x, y, 7, 7, .8)
    elif name == "hierarchy":
        p.box(3, 2.5, 6, 5)
        p.line(6, 7.5, 6, 19, 12, 19)
        p.line(6, 11, 12, 11)
        for y in (8.5,16.5):
            p.box(12, y, 9, 5)
    elif name == "components":
        for x, y in ((12, 6), (5.5, 17.5), (18.5, 17.5)):
            p.polygon(x, y-4, x+3.5, y-2, x+3.5, y+2, x, y+4, x-3.5, y+2, x-3.5, y-2)
        p.line(7.5, 14.5, 9.5, 11.5, 14.5, 11.5, 16.5, 14.5)
        p.line(12, 10, 12, 11.5)
    elif name == "materials":
        p.polygon(2, 9, 12, 3, 22, 9, 12, 15)
        p.line(5.5, 13, 2, 15, 12, 21, 22, 15, 18.5, 13)
    elif name == "lighting":
        p.moveTo(9, 17)
        p.cubicTo(9, 14, 5, 14, 5, 9)
        p.cubicTo(5, -.2, 19, -.2, 19, 9)
        p.cubicTo(19, 14, 15, 14, 15, 17)
        p.lineTo(15, 18.5)
        p.quadTo(15, 22, 12, 22)
        p.quadTo(9, 22, 9, 18.5)
        p.closeSubpath()
        p.line(9, 17, 15, 17)
    elif name == "wheels":
        p.circle(12, 12, 10)
        p.circle(12, 12, 7)
        p.circle(12, 12, 2.5)
        p.rays(5, 2.5, 7, -pi/2)
    elif name == "suspension":
        p.line(9, 2, 15, 2)
        p.line(12, 2, 12, 6)
        p.line(7, 7, 17, 5, 17, 8, 7, 10, 7, 13, 17, 11, 17, 14, 7, 16)
        p.line(12, 15, 12, 18)
        p.box(9, 18, 6, 4)
    elif name == "interior":
        p.circle(19, 4.5, 2)
        p.line(7, 17, 13, 17, 16, 9)
        p.cubicTo(17, 6.8, 20.5, 7.5, 19.5, 10.5)
        p.lineTo(16.5, 20)
        p.quadTo(16.2, 21, 15, 21)
        p.lineTo(5, 21)
        p.cubicTo(1, 21, 2, 15, 7, 17)
    elif name == "seat":
        p.circle(8.5, 4.5, 2.3)
        p.line(3, 8, 6, 20, 15, 20)
        p.line(8, 10, 9.5, 15.5, 18, 15.5, 21, 21)
        p.line(9, 10, 13, 12, 18, 10)
    elif name == "glass":
        p.moveTo(5, 6)
        p.quadTo(12, 3, 19, 6)
        p.lineTo(22, 18.5)
        p.quadTo(12, 16, 2, 18.5)
        p.closeSubpath()
        p.line(8.5, 13, 12.5, 9)
        p.line(13, 13, 15.5, 10.5)
    elif name == "doors":
        p.line(2.5, 11, 6, 5)
        p.quadTo(6.5, 4, 8, 4)
        p.lineTo(18.5, 4)
        p.quadTo(21.5, 4, 21.5, 7)
        p.lineTo(21.5, 19)
        p.quadTo(21.5, 20, 20.5, 20)
        p.lineTo(3.5, 20)
        p.quadTo(2.5, 20, 2.5, 19)
        p.closeSubpath()
        p.line(2.5, 11, 21.5, 11)
        p.line(17.5, 4, 17.5, 11)
        p.line(15, 14, 17.5, 14)
    elif name == "physics":
        p.line(2, 13, 6, 13, 9.5, 4, 13, 20, 16, 10, 18, 13, 22, 13)
    elif name in ("sound", "muted", "volume"):
        p.polygon(2, 8.5, 6.5, 8.5, 12, 4, 12, 20, 6.5, 15.5, 2, 15.5)
        if name == "muted":
            p.line(16, 9, 22, 15)
            p.line(16, 15, 22, 9)
        else:
            p.moveTo(16, 8)
            p.quadTo(19.5, 12, 16, 16)
            if name == "sound":
                p.moveTo(19, 5)
                p.quadTo(25, 12, 19, 19)
    elif name == "donor":
        p.line(3, 9, 3, 7, 21, 7)
        p.line(17, 3, 21, 7, 17, 11)
        p.line(21, 15, 21, 17, 3, 17)
        p.line(7, 13, 3, 17, 7, 21)
    elif name == "damage":
        p.line(8, 4, 3.5, 5, 3.5, 11)
        p.quadTo(3.5, 18, 12, 22)
        p.quadTo(20.5, 18, 20.5, 11)
        p.lineTo(20.5, 5)
        p.lineTo(13, 2)
        p.lineTo(9, 10)
        p.lineTo(15, 10)
        p.lineTo(11, 16)
    elif name == "diagnostics":
        p.box(4, 4, 16, 18, 2)
        p.box(9, 2, 6, 4)
        p.line(8, 11, 16, 11)
        p.line(8, 15, 13, 15)
    elif name == "collision":
        p.line(7, 7, 2, 7, 2, 17, 7, 17)
        p.line(17, 7, 22, 7, 22, 17, 17, 17)
        p.line(8, 20, 14, 12, 10, 12, 16, 4)
    elif name == "steering":
        p.circle(12, 12, 10)
        p.circle(12, 12, 3)
        p.moveTo(2.5, 10)
        p.quadTo(12, 7.5, 21.5, 10)
        p.moveTo(2.5, 13)
        p.quadTo(9, 12, 10, 21)
        p.moveTo(21.5, 13)
        p.quadTo(15, 12, 14, 21)
    elif name in ("front", "rear"):
        p.line(2.5, 11, 6, 5, 18, 5, 21.5, 11, 21.5, 19, 18, 19, 18, 17, 6, 17,
               6, 19, 2.5, 19, 2.5, 11, 21.5, 11)
        if name == "front":
            p.line(2, 9, 4, 9)
            p.line(20, 9, 22, 9)
            p.line(5, 13.5, 8, 14.5)
            p.line(16, 14.5, 19, 13.5)
        else:
            p.line(3, 14, 21, 14)
            p.line(10, 8, 14, 8)
    elif name in ("left", "right", "hood", "trunk"):
        p.line(2, 18, 2, 14, 8, 12, 11, 8.5, 16, 8.5, 19, 12, 22, 13, 22, 18)
        p.circle(6, 18, 2.4)
        p.circle(18, 18, 2.4)
        p.line(8.5, 18, 15.5, 18)
        if name == "hood":
            p.line(8, 12, 2.5, 4.5)
        elif name == "trunk":
            p.line(18, 11, 22, 4)
        else:
            p.line(17, 4, 6, 4)
            p.line(9, 1.5, 6, 4, 9, 6.5)
    else:
        return False
    return True


def _action(p, name):
    """Project, transport and panel controls."""
    if name == "home":
        p.line(2, 11, 12, 2.5, 22, 11)
        p.line(5, 9, 5, 21, 10, 21, 10, 14, 14, 14, 14, 21, 19, 21, 19, 9)
    elif name == "import":
        p.line(2, 16, 2, 20, 22, 20, 22, 16)
        p.line(12, 2, 12, 15)
        p.line(7, 10, 12, 15, 17, 10)
    elif name == "save":
        p.polygon(3, 3, 17, 3, 21, 7, 21, 21, 3, 21)
        p.line(7, 3, 7, 9, 16, 9, 16, 3)
        p.line(7, 21, 7, 14, 17, 14, 17, 21)
    elif name in ("open", "folder"):
        p.line(3, 19.5, 2, 4.5, 9, 4.5, 11, 7, 20, 7)
        if name == "open":
            p.line(20, 7, 20, 10)
            p.polygon(3, 19.5, 6, 10, 22, 10, 19, 19.5)
        else:
            p.line(20, 7, 22, 7, 22, 19.5, 3, 19.5)
            p.line(2.5, 9, 11, 9)
    elif name == "new":
        p.polygon(4, 2, 14, 2, 20, 8, 20, 22, 4, 22)
        p.line(14, 2, 14, 8, 20, 8)
        p.line(12, 11, 12, 18)
        p.line(8.5, 14.5, 15.5, 14.5)
    elif name in ("undo", "redo"):
        p.line(7.5, 3, 3, 7.5, 7.5, 12)
        p.line(3, 7.5, 14.5, 7.5)
        p.cubicTo(23.5, 7.5, 23.5, 20, 14.5, 20)
        p.lineTo(10, 20)
    elif name == "settings":
        for i in range(8):
            for a, r in ((-.36, 8), (-.18, 10), (.18, 10), (.36, 8)):
                a += i*pi/4
                x, y = 12+r*cos(a), 12+r*sin(a)
                if p.elementCount():
                    p.lineTo(x, y)
                else:
                    p.moveTo(x, y)
        p.closeSubpath()
        p.circle(12, 12, 3.5)
    elif name == "play":
        p.polygon(5, 3, 21, 12, 5, 21)
    elif name == "pause":
        p.box(5, 4, 4, 16)
        p.box(15, 4, 4, 16)
    elif name == "stop":
        p.box(4.5, 4.5, 15, 15, 1.5)
    elif name == "cycle":
        p.moveTo(20, 13)
        p.cubicTo(18, 25, 2, 23, 3, 11)
        p.cubicTo(3.5, 3, 13, 1, 18, 6)
        p.line(14, 6.5, 19, 6.5, 19, 1.5)
        p.polygon(10, 9, 15.5, 12, 10, 15)
    elif name == "loop":
        p.line(3, 12, 3, 10)
        p.quadTo(3, 6, 7, 6)
        p.lineTo(19, 6)
        p.line(15, 2, 19, 6, 15, 10)
        p.line(21, 12, 21, 14)
        p.quadTo(21, 18, 17, 18)
        p.lineTo(5, 18)
        p.line(9, 14, 5, 18, 9, 22)
    elif name == "search":
        p.circle(10, 10, 7)
        p.line(15, 15, 21, 21)
    elif name == "reset":
        p.line(3, 4, 3, 10, 9, 10)
        p.moveTo(3, 10)
        p.cubicTo(6, -.5, 21, 1, 21, 12)
        p.cubicTo(21, 21, 9, 25, 4, 16)
    elif name == "pin":
        p.polygon(11, 3, 21, 13, 18, 13, 13, 17, 12, 21, 3, 12, 7, 11, 11, 6)
        p.line(3, 21, 7.5, 16.5)
    elif name == "panels":
        p.box(2.5, 4, 19, 16, 1.5)
        p.line(8, 4, 8, 20)
        p.line(16, 4, 16, 20)
    elif name == "maximize":
        p.box(4, 4, 16, 16)
    elif name == "expand":
        p.line(4, 14, 4, 20, 10, 20)
        p.line(14, 4, 20, 4, 20, 10)
        p.line(4, 20, 20, 4)
    elif name == "collapse":
        p.line(4, 14, 10, 14, 10, 20)
        p.line(4, 20, 10, 14)
        p.line(14, 4, 14, 10, 20, 10)
        p.line(14, 10, 20, 4)
    elif name in ("chevron-left", "chevron-right"):
        p.line(9, 6, 15, 12, 9, 18)
    elif name in ("chevron-down", "chevron-up"):
        p.line(6, 9, 12, 15, 18, 9)
    elif name == "close":
        p.line(5, 5, 19, 19)
        p.line(5, 19, 19, 5)
    elif name == "warning":
        p.polygon(2, 20, 12, 3, 22, 20)
        p.line(12, 9, 12, 13)
        p.circle(12, 16.5, .25)
    elif name == "check":
        p.line(3, 12, 9, 18, 21, 6)
    elif name == "info":
        p.circle(12, 12, 9.5)
        p.circle(12, 7.5, .3)
        p.line(10.5, 11.5, 12, 11.5, 12, 17)
    elif name == "output":
        p.box(2, 4, 20, 16, 2)
        p.line(6, 9, 9, 12, 6, 15)
        p.line(12, 15, 17, 15)
    elif name == "trash":
        p.line(3, 6, 21, 6)
        p.line(9, 6, 9, 3, 15, 3, 15, 6)
        p.line(6, 6, 7, 21, 17, 21, 18, 6)
        p.line(10, 10, 10, 17)
        p.line(14, 10, 14, 17)
    elif name in ("add", "remove"):
        p.line(4, 12, 20, 12)
        if name == "add":
            p.line(12, 4, 12, 20)
    else:
        return False
    return True


def _viewport(p, name):
    """View modes, framing, selection and material inspection."""
    if name in ("cube", "wireframe", "build"):
        edge = 3 if name == "cube" else 2.5
        p.polygon(12, 2, 24-edge, 7, 24-edge, 17, 12, 22, edge, 17, edge, 7)
        p.line(edge, 7, 12, 12, 24-edge, 7)
        p.line(12, 12, 12, 22)
        if name == "wireframe":
            p.line(12, 2, 12, 12)
            p.line(edge, 17, 12, 12, 24-edge, 17)
        if name == "build":
            p.line(7.25, 4.5, 16.75, 9.5, 16.75, 13)
    elif name == "camera":
        p.polygon(2, 7, 7, 7, 9, 4, 15, 4, 17, 7, 22, 7, 22, 20, 2, 20)
        p.circle(12, 13, 4)
    elif name == "shading":
        p.circle(12, 12, 9.5)
        p.circle(12, 12, 5.5)
    elif name == "solid":
        p.circle(12, 12, 9)
        p.moveTo(6.5, 12)
        p.quadTo(7, 7.5, 11, 6.5)
    elif name == "mesh":
        p.polygon(3, 5, 18, 3, 21, 17, 7, 21)
        p.line(3, 5, 13, 13, 18, 3)
        p.line(7, 21, 13, 13, 21, 17)
    elif name == "grid":
        for i in (5, 12, 19):
            p.line(2, i, 22, i)
            p.line(i, 2, i, 22)
    elif name == "axes":
        p.line(12, 2, 12, 13, 4, 21)
        p.line(12, 13, 21, 13)
        p.line(9, 5, 12, 2, 15, 5)
        p.line(18, 10, 21, 13, 18, 16)
        p.line(4, 17, 4, 21, 8, 21)
    elif name in ("frame", "focus", "fit"):
        p.line(3, 8, 3, 3, 8, 3)
        p.line(16, 3, 21, 3, 21, 8)
        p.line(3, 16, 3, 21, 8, 21)
        p.line(16, 21, 21, 21, 21, 16)
        if name == "focus":
            p.circle(12, 12, 4)
        if name == "fit":
            p.box(7, 8, 10, 8)
    elif name == "eye":
        p.moveTo(2, 12)
        p.cubicTo(8, 2.5, 16, 2.5, 22, 12)
        p.cubicTo(16, 21.5, 8, 21.5, 2, 12)
        p.closeSubpath()
        p.circle(12, 12, 3)
    elif name == "eye-off":
        p.moveTo(5, 8)
        p.quadTo(3, 10, 2, 12)
        p.quadTo(8, 21, 15, 18)
        p.moveTo(9, 6)
        p.quadTo(16, 3, 22, 12)
        p.quadTo(21, 14, 19, 16)
        p.line(3, 3, 21, 21)
    elif name == "sun":
        p.circle(12, 12, 5)
        p.rays(8, 8, 10.5)
    elif name == "select":
        p.polygon(4, 2.5, 20, 12, 13, 13, 18, 19, 15, 21, 10, 15, 6, 20)
    elif name == "isolate":
        p.circle(12, 12, 5)
        for start in range(0, 360, 60):
            p.arcMoveTo(QRectF(2, 2, 20, 20), start)
            p.arcTo(QRectF(2, 2, 20, 20), start, 31)
    elif name == "palette":
        p.moveTo(12, 2)
        p.cubicTo(-1, 2, -1, 22, 12, 22)
        p.cubicTo(19, 22, 9, 14, 17, 14)
        p.cubicTo(26, 14, 22, 2, 12, 2)
        for x, y in ((7, 15), (7, 9), (12, 6.5), (17, 9)):
            p.circle(x, y, .65)
    elif name == "picker":
        p.line(11, 7, 17, 13)
        p.line(13, 9, 18, 4)
        p.cubicTo(20, 2, 23, 5, 21, 7)
        p.lineTo(16, 12)
        p.line(12, 9, 4, 17, 3, 21, 7, 20, 15, 12)
    elif name == "mirror":
        p.moveTo(4, 18)
        p.lineTo(2, 10)
        p.cubicTo(1, 5, 19, 3, 20, 9)
        p.cubicTo(22, 17, 10, 16, 4, 18)
        p.line(16, 15, 20, 19, 22, 19)
        p.line(6, 13, 11, 8)
    elif name == "texture":
        p.box(3, 3, 18, 18)
        p.circle(8.5, 8.5, 1.5)
        p.line(3, 17, 9.5, 12.5, 13, 15, 17, 10.5, 21, 14)
    elif name == "profile":
        p.circle(12, 7, 4.5)
        p.moveTo(3.5, 21)
        p.cubicTo(3.5, 12, 20.5, 12, 20.5, 21)
    elif name == "compare":
        p.line(9, 5, 3, 5, 3, 19, 9, 19)
        p.line(12, 2, 12, 22)
        p.line(15, 5, 21, 5, 21, 19, 15, 19)
    else:
        return False
    return True


@lru_cache(maxsize=128)
def _outline(name):
    path = _Outline()
    if not (_vehicle(path, name) or _action(path, name) or _viewport(path, name)):
        return None
    if name in ("redo", "chevron-left", "right"):
        return QTransform(-1, 0, 0, 1, 24, 0).map(path)
    if name == "chevron-up":
        return QTransform(1, 0, 0, -1, 0, 24).map(path)
    return path


_SIZES = (16, 18, 20, 22, 24, 32)


@lru_cache(maxsize=128)
def _icon(name, rgba, size):
    path = _outline(name)
    normal = QColor.fromRgba(rgba)
    active = normal.lighter(110) if normal.lightness() > 127 else normal.darker(110)
    disabled = QColor(normal)
    disabled.setAlphaF(.46 * normal.alphaF())
    pen = QPen(Qt.white, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    # Store physical sizes. QIcon assigns the requested devicePixelRatio on
    # retrieval. Pre-tagging a shared 20px entry with 125% would make it
    # unsuitable for the same 20px at 100% and induce a second resampling.
    sizes = sorted({int(logical * dpr + .5) for logical in (*_SIZES, size)
                    for dpr in (1., 1.25, 1.5, 2.)})
    result = QIcon()
    # Rasterize all outlines once in a single alpha strip. Tints reuse the
    # antialiased edge mask so state changes never shift the contour.
    minimum = 1.45 if name in ("add", "remove") else 1.04
    mask = QPixmap(sum(sizes) + len(sizes), max(sizes))
    mask.fill(Qt.transparent)
    with QPainter(mask) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        x = 0
        for pixels in sizes:
            scale = pixels / 24
            pen.setWidthF(max(1.5, minimum / scale))
            painter.setPen(pen)
            painter.setTransform(QTransform(scale, 0, 0, scale, x, 0))
            painter.drawPath(path)
            x += pixels + 1

    for mode, tint in ((QIcon.Normal, normal), (QIcon.Active, active), (QIcon.Disabled, disabled)):
        atlas = QPixmap(mask)
        with QPainter(atlas) as painter:
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(mask.rect(), tint)
        x = 0
        for pixels in sizes:
            pix = atlas.copy(x, 0, pixels, pixels)
            result.addPixmap(pix, mode)
            if mode == QIcon.Normal:
                result.addPixmap(pix, QIcon.Selected)
            x += pixels + 1
    return result


def line_icon(name: str, color: str, size: int = 20) -> QIcon | None:
    """Return a reusable outline or defer to the platform fallback in design.icon."""
    if not isinstance(name, str) or _outline(name) is None:
        return None
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        return None
    tint = QColor(color)
    if not tint.isValid() or not 1 <= size <= 256:
        return None
    # Return an implicitly shared copy. Adding a local state must not modify
    # the cache or icons already used elsewhere in the editor.
    return QIcon(_icon(name, tint.rgba(), 20 if size in _SIZES else size))
