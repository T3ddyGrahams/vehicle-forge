"""Responsive viewport controls. Single instances live in the header or its small-screen popup."""
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QMatrix4x4, QVector3D, QPainter, QPen, QColor, QFont
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QSizePolicy, QVBoxLayout, QWidget)
from design import COLORS, icon
from editor_widgets import Caption, tool, divider
from environment_panel import EnvironmentPanel
from transform_view import TransformView
from selection_callout import SelectionCallout


class Orientation(QWidget):
    """Render the actual projected GL axes without intercepting orbit gestures."""
    def __init__(self,view):
        super().__init__(view)
        self.setFixedSize(94,94)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAccessibleName("View orientation")
        self.last=None
        self.setObjectName("axis")

    def paintEvent(self,event):
        view=self.parentWidget()
        matrix=QMatrix4x4()
        matrix.rotate(view.pitch,1,0,0)
        matrix.rotate(view.yaw,0,1,0)
        if getattr(view,'cabin_camera',None):matrix=view.cabin_camera.view
        tips=[(matrix.mapVector(QVector3D(*direction)),key,hue) for direction,key,hue in (
              ((1,0,0),"X","#ff6863"),((0,1,0),"Y","#74ed9d"),((0,0,1),"Z","#669eff"))]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            font=QFont(self.font())
            font.setBold(True)
            p.setFont(font)
            p.translate(self.width()/2,self.height()/2)
            for vec,key,hue in sorted(tips,key=lambda tip:tip[0].z()):
                v=QPointF(vec.x(),-vec.y())
                if QPointF.dotProduct(v,v)<.05:continue
                tip=v*27
                p.setPen(QPen(QColor("#80101419"),5,Qt.SolidLine,Qt.RoundCap))
                p.drawLine(QPointF(),tip)
                p.setPen(QPen(QColor(hue),2.6,Qt.SolidLine,Qt.RoundCap))
                p.drawLine(QPointF(),tip)
                p.drawEllipse(tip,1.8,1.8)
                text=QRectF(v.x()*37-8,v.y()*37-9,16,18)
                p.setPen(QColor("#101419"))
                p.drawText(text.translated(0,1),Qt.AlignCenter,key)
                p.setPen(QColor(COLORS["ink"]))
                p.drawText(text,Qt.AlignCenter,key)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS["ink"]))
            p.drawEllipse(QPointF(),3,3)


class ViewportChrome(QObject):
    def __init__(self,host,split):
        super().__init__(host)
        self.host=h=host
        self.center=QWidget()
        split.addWidget(self.center)
        h.center_layout=body=QVBoxLayout(self.center)
        body.setSpacing(0)
        body.setContentsMargins(0,0,0,0)
        h.view=view=TransformView()
        view.select_mesh=h.select_mesh
        view.select_surface=h.select_surface
        def home_camera():
            from studio_settings import apply_camera
            if getattr(view,'cabin_camera',None):h.seats_panel.external()
            apply_camera(h)
        view.home_camera=home_camera
        view.setMinimumSize(216,128)
        view.setToolTip("Drag to orbit. Scroll to zoom. Double-click to frame.\nCtrl-click to toggle selection. Shift + right drag to move the sun.\nF11 hides the panels.")
        self.top=QWidget()
        self.top.setObjectName("viewBar")
        row=QHBoxLayout(self.top)
        row.setSpacing(5)
        row.setContentsMargins(7,4,7,4)
        body.addWidget(self.top)
        body.addWidget(view,1)
        h.view_options=tool("Viewport options","settings",h.show_view_options)
        h.view_options.hide()
        h.view_controls=group=QFrame()
        group.setObjectName("viewControls")
        pile=QVBoxLayout(group)
        pile.setContentsMargins(0,0,0,0)
        pile.setSpacing(5)
        tools=QHBoxLayout()
        pile.addLayout(tools)
        tools.setSpacing(4)
        row.addWidget(group)
        row.addStretch()
        row.addWidget(h.view_options)

        h.lod=lod=QComboBox()
        lod.setObjectName("lod")
        lod.setAccessibleName("Source and fitted levels of detail")
        from editor_help import tip
        lod.setToolTip(tip("LOD"))
        lod.addItems(["Source","High","Medium","Distant"])
        lod.activated.connect(h.preview)
        h.camera_picker=views=QComboBox()
        views.setAccessibleName("Camera view")
        views.setToolTip("Choose a camera angle. This changes only the Studio view.")
        for name,sym in zip(("Perspective","Front","Rear","Left","Top","Right"),
                            ("cube","front","rear","left","solid","right")):
            views.addItem(icon(sym),name)
        views.activated.connect(h.camera)
        row.insertWidget(0,views)
        h.shading=shade=QComboBox()
        shade.setAccessibleName("Viewport shading")
        for name,sym in (("Lit","shading"),("Solid","solid"),("Wireframe","wireframe")):
            shade.addItem(icon(sym),name)
        shade.setToolTip("Lit shows materials, textures and environment light.")
        shade.currentIndexChanged.connect(h.display_mode)
        tools.addWidget(shade)
        tools.addWidget(divider())
        tools.addLayout(h.selection_controls())
        h.emissive=tool("Emission","lighting",h.toggle_emission,checked=True,tip=tip("Emission"))
        tools.addWidget(h.emissive)
        h.map_warning=tool("Texture log","texture",h.texture_log)
        h.map_warning.setIcon(icon("texture",COLORS["issue"]))
        h.map_warning.hide()
        tools.addWidget(h.map_warning)
        self.note=SelectionCallout(h)
        self.axes=Orientation(view)
        self.axes_button=tool("View axes","axes",self.axes.setVisible,checked=True)
        tools.addWidget(self.axes_button)
        tools.addWidget(tool("Show all geometry","eye",h.show_all))
        h.reset_view=tool("Frame vehicle","frame",h.reset)
        row.addWidget(h.reset_view)
        row.addWidget(tool("Viewport only   F11","maximize",h.full_view))
        h.stats=Caption("Import a vehicle to begin","muted")

        self.float=QFrame(view)
        self.float.setObjectName("worldBar")
        floating=QVBoxLayout(self.float)
        floating.setContentsMargins(8,5,8,5)
        h.environment_panel=EnvironmentPanel(h,floating)
        self.compact=False
        self.place()
        self.center.installEventFilter(self)
        view.installEventFilter(self)

    def place(self):
        view=self.host.view
        self.axes.move(view.width()-self.axes.width()-6,4)
        if self.compact:return
        bar=self.float
        bar.resize(min(568,max(1,view.width()-28)),bar.sizeHint().height())
        bar.move((view.width()-bar.width())//2,max(0,view.height()-bar.height()-12))

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Resize:
            if obj is self.center:
                self.fold(self.host.width()<1120)
            self.place()
        elif event.type()==QEvent.Paint and obj is self.host.view:
            self.note.schedule()
            cabin=getattr(obj,'cabin_camera',None)
            angles=(obj.yaw,obj.pitch,cabin.side,cabin.mode,*cabin.orbit) if cabin else (obj.yaw,obj.pitch)
            if angles!=self.axes.last:
                self.axes.last=angles
                self.axes.update()
        return False

    def fold(self,small):
        group=self.host.view_controls
        compact=small or self.center.width()<596
        if compact==self.compact:return
        self.compact=compact
        self.host.view_options.setVisible(compact)
        if compact:
            self.top.layout().removeWidget(group)
            group.setParent(self.host,Qt.Popup)
            group.layout().setContentsMargins(8,8,8,8)
            group.layout().addWidget(self.float)
            self.float.show()
        else:
            group.layout().removeWidget(self.float)
            self.float.setParent(self.host.view)
            self.float.show()
            group.setParent(self.top,Qt.Widget)
            group.layout().setContentsMargins(0,0,0,0)
            self.top.layout().insertWidget(1,group)
            group.show()
        self.place()


def save_render(host):
    """Capture only the OpenGL framebuffer at its actual device resolution."""
    name,_=QFileDialog.getSaveFileName(host,"Save viewport image","","PNG image (*.png)")
    if not name:return
    if not name.lower().endswith(".png"):
        name+=".png"
    image=host.view.grabFramebuffer()
    if image.isNull() or not image.save(name,"PNG"):
        host.activity.failed("Could not save viewport image",OSError(name))
    else:
        host.say("Viewport image saved to "+name)
