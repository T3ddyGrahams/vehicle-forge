"""Lightweight, camera-tracked labels for the real editor selection."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QColor, QPen, QVector3D
from PySide6.QtWidgets import QWidget
from design import COLORS


class SelectionCallout(QWidget):
    """The widget covers only its own leader and text. Orbit/pick passes through."""
    def __init__(self, host):
        super().__init__(host.view)
        self.host = host
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setObjectName("partLabel")
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.sync)
        self.clear_source()

    def clear_source(self):
        self.cached = self.state = self.hit = None
        self.hide()

    def schedule(self):
        # The GL matrix is updated by paintGL, after the parent's paint event.
        if not self.timer.isActive():
            self.timer.start(0)

    def anchor(self):
        h = self.host
        view = h.view
        if not view.parts:
            return
        lighting = getattr(view, "lighting", None)
        if lighting is not None and hasattr(lighting, "selection_anchor"):
            marker = lighting.selection_anchor()
            if marker is not None:
                if lighting.mode.currentIndex() or any(
                        draw.selected and draw.index < len(view.parts) and
                        view.parts[draw.index][0] not in view.hidden for draw in lighting.overlay):
                    return marker
                return
        focus = view.focus
        if focus is None:
            return
        kind, key = focus
        if kind == "anchor" and key in view.targets and key in h.anchor_items:
            return h.anchor_items[key].text(0), view.targets[key]
        cache = (id(view.parts), focus, frozenset(view.hidden), self.hit)
        if self.cached != cache:
            candidates = [i for i, part in enumerate(view.parts)
                          if part[0] not in view.hidden and view.part_selected(i)]
            self.vertex = None
            self.part = None
            if candidates:
                if self.hit and self.hit[0] in candidates and self.hit[1] < len(view.parts[self.hit[0]][2]):
                    self.part, self.vertex = self.hit
                else:
                    self.part = max(candidates, key=lambda i: len(view.parts[i][4]))
            self.cached = cache
        if self.part is None:
            return
        mesh, material, points = view.parts[self.part][:3]
        if kind == "material" and 0 <= material < len(view.rows):
            label = view.rows[material]["name"]
        elif 0 <= mesh < len(h.mesh_items):
            label = h.mesh_items[mesh].text(0)
        else:
            return
        if self.vertex is not None:
            point = points[self.vertex]
        elif view.renderer and self.part < len(view.renderer.draws):
            point = view.renderer.draws[self.part][5]
        else:
            point = (points.min(0) + points.max(0)) * .5
        return label, point

    def sync(self):
        view = self.host.view
        mark = self.anchor() if view.isVisible() and hasattr(view, "matrix") else None
        if mark is not None and view.width() >= 230 and view.height() >= 150:
            name, point = mark
            v = view.matrix.map(QVector3D(*point))
            if -1 <= v.z() <= 1 and abs(v.x()) < .99 and abs(v.y()) < .99:
                x = round((1 + v.x()) * view.width() * .5)
                y = round((1 - v.y()) * view.height() * .5)
                state = (name, x, y, view.width(), view.height(), self.font().key())
                if self.state != state:
                    self.state = state
                    self.place(name, x, y)
                return
        if self.state:
            self.state = None
            self.hide()

    def place(self, name, x, y):
        view = self.host.view
        metrics = self.fontMetrics()
        self.label = metrics.elidedText(name, Qt.ElideMiddle, min(view.width() // 3, 244))
        self.setAccessibleName(name)
        w, h = metrics.horizontalAdvance(self.label) + 22, metrics.height() + 10
        tx = max(10, min(x + (33 if x < view.width() * .6 else -33) - w // 2, view.width() - w - 10))
        below = y < h + 62 or (tx + w > view.width()-100 and y < h+148)
        ty = max(6, min(y + 50, view.height() - h - 68)) if below else y - 50 - h
        rect = QRectF(tx, ty, w, h)
        bounds = rect.united(QRectF(x-5,y-5,10,10)).toAlignedRect().adjusted(-3,-3,3,3)
        self.dot = QPointF(x-bounds.x(), y-bounds.y())
        self.box = rect.translated(-bounds.x(), -bounds.y())
        self.setGeometry(bounds)
        self.show()
        self.update()

    def paintEvent(self, event):
        if not self.state:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            accent = QColor(COLORS["accent"])
            target = self.box.center()
            target.setY(self.box.top() if self.dot.y() < target.y() else self.box.bottom())
            p.setPen(QPen(QColor("#9903090d"), 3))
            p.drawLine(self.dot, target)
            p.setPen(QPen(accent, 1.6))
            p.drawLine(self.dot, target)
            p.setPen(QPen(QColor(COLORS["dark"]), 1))
            p.setBrush(accent)
            p.drawEllipse(self.dot, 3.8, 3.8)
            p.setPen(QPen(accent, 1))
            p.setBrush(QColor("#ed13191d"))
            p.drawRoundedRect(self.box, 4, 4)
            p.setPen(QColor(COLORS["ink"]))
            p.drawText(self.box, Qt.AlignCenter, self.label)
