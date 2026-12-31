"""Environment settings belong to Studio preferences, never to a vehicle."""
import json
from dataclasses import asdict
from pathlib import Path
from PySide6.QtCore import Qt, QPoint, QSignalBlocker, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)
from design import XS, disclosure
from editor_widgets import Caption, tool, divider
from property_controls import NumericField
from preview_environment import PRESETS, SURFACES, World, panorama
from environment_library import PHOTOS


_LIGHT_TIPS = {
    "azimuth": "Move the sun around the vehicle.",
    "elevation": "Raise or lower the sun above the horizon.",
    "direct": "Adjust direct sunlight.",
    "temperature": "Lower values look warmer. Higher values look cooler.",
    "rotation": "Rotate the sky without moving the sun.",
    "ambient": "Lighten or darken shaded areas.",
    "intensity": "Adjust the light from the surroundings.",
    "background": "Adjust the brightness of the visible sky.",
    "reflections": "Adjust how strongly surfaces reflect the surroundings.",
    "exposure": "Each +1 EV doubles the light in the preview.",
    "shadow": "Adjust the darkness of shadows.",
    "softness": "Soften the edges of shadows.",
    "rough": "Higher values soften reflections on the ground.",
    "wet": "Adjust how wet the ground looks.",
    "ground_reflection": "Adjust the strength of reflections on the ground.",
    "ground_light": "Lighten or darken the ground.",
    "height": "Move the ground up or down relative to the tires.",
}
_UNITS = {"azimuth": "°", "elevation": "°", "rotation": "°", "temperature": " K",
          "height": " cm", "exposure": " EV"}
_DRAG = "Hold Shift and drag with the right mouse button to turn the sun and sky."


def _credit(item):
    return f"{item.author} on Poly Haven (CC0)"


class EnvironmentPanel(QFrame):
    def __init__(self, host, layout):
        super().__init__(host, Qt.Popup)
        self.host=host
        self.world=w=host.view.world
        try:
            values=json.loads(host.prefs.value("previewWorld","{}"))
            if isinstance(values,dict):w.load(values)
        except (TypeError,ValueError,OverflowError):
            w.choose("Photo Studio")
        self.save_timer=QTimer(host)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save)
        host.view.light_drag=self.drag
        strip=QHBoxLayout()
        strip.setSpacing(7)
        self.adjust=tool("Preview lighting, ground and quality","sun",self.popup,size=22)
        self.adjust.setToolTip(self.adjust.toolTip() + "\n" + _DRAG)
        strip.addWidget(self.adjust)
        def combo(name,items):
            c=QComboBox()
            c.addItems(items)
            c.setAccessibleName(name)
            c.setToolTip(name+" for the Studio preview")
            c.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            c.setMinimumContentsLength(4)
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            return c
        self.preset=combo("Environment",[])
        for key in PRESETS:
            # Keep the original keys of existing Studio preferences.
            label = "GTA VI estimate" if key == "GTA VI · approximation" else key
            self.preset.addItem(label, key)
        for name,item in PHOTOS.items():
            n=self.preset.findData(name)
            self.preset.setItemData(n, f"{item.title}\n{_credit(item)}\n"
                                    f"Optional 2K download ({item.length/1024**2:.1f} MiB)",
                                    Qt.ToolTipRole)
            from design import icon
            self.preset.setItemIcon(n,icon("texture"))
        self.preset.setMinimumWidth(132)
        self.preset.view().setMinimumWidth(225)
        strip.addWidget(self.preset,4)
        strip.addWidget(divider())
        self.floor=combo("Ground surface",list(SURFACES))
        self.compare=combo("Material preview",["Edited","Original"])
        self.compare.setToolTip("Compare your material edits with the original import in Studio.")
        self.compare.activated.connect(lambda i:host.material_editor.set_source_preview(bool(i)) if host.p else None)
        self.preset.activated.connect(self.choose)
        self.floor.activated.connect(self.surface)
        self.sim=tool("Edit and simulate lights","lighting",lambda:host.lighting.show_simulator() if host.p else None)
        layout.addLayout(strip)
        self.setFrameShape(QFrame.StyledPanel)
        outer=QVBoxLayout(self)
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        canvas=QWidget()
        scroll.setWidget(canvas)
        outer.addWidget(scroll)
        body=QVBoxLayout(canvas)
        body.setSpacing(XS)
        self.info=Caption(style="muted")
        body.addWidget(self.info)
        self.credit=QLabel()
        self.credit.setWordWrap(True)
        self.credit.setObjectName("muted")
        self.credit.setTextFormat(Qt.PlainText)
        body.addWidget(self.credit)
        compare_line=QHBoxLayout()
        compare_label=QLabel("Materials")
        compare_label.setMinimumWidth(96)
        compare_label.setBuddy(self.compare)
        compare_line.addWidget(compare_label)
        compare_line.addWidget(self.compare)
        compare_line.addWidget(self.sim)
        body.addLayout(compare_line)
        self.controls={}
        self.switches={}
        self.numeric_fields={}
        sun=disclosure(body,"Sunlight",True)
        for key,label,low,high,step in (
                ("azimuth","Sun angle",-180,180,1),("elevation","Sun height",0,90,1),
                ("direct","Brightness",0,8,.01),("temperature","Temperature",1500,12000,50),
                ("shadow","Shadows",0,1,.01),("softness","Softness",0,1,.01)):
            self.numeric(sun,key,label,low,high,step)
        self.numeric(strip,"exposure","Exposure",-5,5,.05)
        self.studio_reset=tool("Reset to Photo Studio and 0 EV","reset",self.reset_studio,size=22)
        strip.addWidget(self.studio_reset)
        from editor_chrome import save_render
        strip.addWidget(divider())
        self.capture=tool("Save viewport image…","camera",lambda:save_render(host))
        strip.addWidget(self.capture)
        self.color=QPushButton("Sun tint")
        self.color.clicked.connect(self.pick_color)
        sun.addWidget(self.color)
        self.toggle(sun,"indicator","Show sun direction")
        sky=disclosure(body,"Sky and reflections")
        for key,label,low,high,step in (
                ("rotation","Sky angle",-180,180,1),("ambient","Ambient light",0,3,.01),
                ("intensity","Sky light",0,4,.01),("background","Background",0,3,.01),
                ("reflections","Reflections",0,3,.01)):
            self.numeric(sky,key,label,low,high,step)
        self.toggle(sky,"backdrop","Show background")
        load=QPushButton("Load local panorama…")
        load.clicked.connect(self.load_map)
        load.setToolTip("Choose a 2:1 panorama or 6:1 cube strip (+X −X +Y −Y +Z −Z).\n"
                        "Radiance RGBE, linear RGB EXR (raw, ZIP or ZIPS), PNG or JPEG.")
        sky.addWidget(load)
        floor=disclosure(body,"Ground")
        floor.addWidget(self.floor)
        for key,label,low,high,step in (
                ("rough","Roughness",.04,1,.01),("wet","Wetness",0,1,.01),
                ("ground_reflection","Reflection",0,3,.01),("ground_light","Brightness",0,3,.01),
                ("height","Height",-50,50,.5)):
            self.numeric(floor,key,label,low,high,step)
        self.toggle(floor,"markings","Lane markings")
        quality=disclosure(body,"Rendering quality")
        self.level=QComboBox()
        self.level.addItems(["Low","Medium","High"])
        self.level.setAccessibleName("Preview quality")
        self.level.activated.connect(lambda i:self.change("quality",i))
        quality.addWidget(self.level)
        for key,label in (("shadows","Dynamic shadows"),("glossy","Detailed reflections"),
                          ("filtering","Smooth sky reflections"),("ao","Ambient occlusion"),
                          ("bloom","Lamp glow"),("extra","More projected lights")):
            self.toggle(quality,key,label)
        self.switches["ao"].setToolTip("Shade gaps and corners where less light reaches the surface.")
        self.switches["extra"].setToolTip("Preview more light beams at once. This can slow the preview.")
        body.addStretch()
        buttons=QHBoxLayout()
        for label,fn,hint in [("Reset lighting",self.reset_light,"Restore lighting and keep the ground settings."),
                              ("Reset scene",self.defaults,"Restore lighting and ground for this environment.")]:
            b=QPushButton(label)
            b.setToolTip(hint)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        outer.addLayout(buttons)
        self.sync(save=False)

    def popup(self):
        area=self.host.screen().availableGeometry()
        self.resize(min(440,area.width()),min(area.height()-40,600))
        p=self.adjust.mapToGlobal(QPoint(self.adjust.width(),0))
        self.move(max(area.left(),min(area.right(),p.x())-self.width()),
                  max(area.top(),min(area.bottom()-self.height(),p.y()-self.height())))
        self.show()

    def numeric(self,box,key,label,low,high,step):
        line=QHBoxLayout() if key!="exposure" else box
        name=QLabel(label)
        if key!="exposure":name.setMinimumWidth(96)
        line.addWidget(name)
        spin=QDoubleSpinBox()
        spin.setDecimals(2 if step<1 else 0)
        spin.setRange(low,high)
        spin.setSingleStep(step)
        spin.setSuffix(_UNITS.get(key,""))
        spin.setKeyboardTracking(False)
        field=NumericField(spin,name,reset=lambda:getattr(self.default(),key),tip=_LIGHT_TIPS[key])
        self.numeric_fields[key]=field
        field.setMinimumWidth(140)
        line.addWidget(field,6 if key=="exposure" else 1)
        spin.valueChanged.connect(lambda value:self.change(key,value))
        self.controls[key]=(spin,field.slider,step)
        if line is not box:box.addLayout(line)

    def toggle(self,box,key,text):
        control=QCheckBox(text)
        control.toggled.connect(lambda on:self.change(key,on))
        self.switches[key]=control
        box.addWidget(control)

    def default(self):
        fresh=World()
        fresh.choose(self.world.preset)
        fresh.surface(self.world.ground)
        return fresh

    def change(self,key,val):
        setattr(self.world,key,val)
        self.host.view.update()
        self.save_timer.start(220)

    def save(self):
        self.host.prefs.setValue("previewWorld",json.dumps(asdict(self.world)))

    def sync(self,save=True):
        w=self.world
        self.preset.setCurrentIndex(self.preset.findData(w.preset))
        self.floor.setCurrentIndex(w.ground)
        self.level.setCurrentIndex(w.quality)
        self.color.setToolTip(f"Choose a sunlight color\n{w.tint}")
        self.color.setAccessibleName("Sun tint " + w.tint)
        swatch=QPixmap(16,16)
        swatch.fill(QColor(w.tint))
        self.color.setIcon(QIcon(swatch))
        for k,(spin,slider,step) in self.controls.items():
            value=getattr(w,k)
            self.numeric_fields[k].set_value(value)
            setattr(w,k,spin.value())
        for k,c in self.switches.items():
            with QSignalBlocker(c):c.setChecked(getattr(w,k))
        photo = PHOTOS.get(w.preset)
        self.credit.setVisible(photo is not None)
        self.credit.setText(_credit(photo) if photo else "")
        self.credit.setToolTip(f"https://polyhaven.com/a/{photo.key}\nhttps://polyhaven.com/license" if photo else "")
        if w.preset=="Custom HDRI":
            self.info.setText(Path(w.custom).name)
            self.info.setToolTip(w.custom+"\n"+_DRAG)
        elif w.preset.startswith("GTA"):
            self.info.setText("Studio estimate of in-game lighting")
            self.info.setToolTip("This preview uses no game environment data.\n"+_DRAG)
        else:
            self.info.setText(photo.title if photo else "Preview only")
            self.info.setToolTip(_DRAG)
        self.host.view.update()
        if save:self.save_timer.start(220)

    def choose(self,index):
        name=list(PRESETS)[index]
        if name in PHOTOS:
            self.choose_photo(name)
            return
        if name=="Custom HDRI":
            self.load_map()
            return
        self.world.choose(name)
        self.sync()

    def choose_photo(self, name):
        from activity import read_task, CancelledError
        from environment_library import cached, fetch
        from project import HOME
        from PySide6.QtWidgets import QMessageBox
        item = PHOTOS[name]
        self.hide()
        try:
            path = cached(HOME, item)
            if path is None:
                box = QMessageBox(self.host)
                box.setWindowTitle("Preview environment")
                box.setText(f"Download {item.title}?")
                box.setInformativeText(
                    f"{_credit(item)}\n"
                    f"2,048 × 1,024 HDR ({item.length / 1024**2:.1f} MiB)\n\n"
                    "Studio saves one verified copy from dl.polyhaven.org in your workspace.\n"
                    "Your project stays local. Built-in scenes work offline.")
                box.setDetailedText(f"https://polyhaven.com/a/{item.key}\nhttps://polyhaven.com/license\n"
                                    f"{item.url}\nSHA-256 {item.sha}")
                accept = box.addButton("Download", QMessageBox.AcceptRole)
                box.setDefaultButton(box.addButton(QMessageBox.Cancel))
                box.exec()
                if box.clickedButton() != accept:
                    return
            def prepare(*,progress,cancelled):
                file = path or fetch(HOME, item, progress=progress, cancelled=cancelled)
                progress("Preparing HDR lighting…")
                if not cancelled():
                    panorama(name, str(file), file.stat().st_mtime_ns)
            read_task(self.host, "Preparing "+item.title+"…", prepare, progressive=True)
            self.world.choose(name)
            self.world._photo = None
        except CancelledError:
            pass
        except (OSError,ValueError,TypeError,OverflowError) as exc:
            self.host.activity.failed("Could not load this environment", exc)
        finally:
            self.sync()

    def load_map(self):
        self.hide()
        path=QFileDialog.getOpenFileName(self.host,"Choose a panorama or cube strip","","Environment (*.hdr *.exr *.png *.jpg *.jpeg)")[0]
        if path:
            from activity import read_task, CancelledError
            try:
                stamp=Path(path).stat().st_mtime_ns
                read_task(self.host,"Loading local lighting…",lambda:panorama("Custom HDRI",path,stamp))
                self.world.custom=path
                self.world.choose("Custom HDRI")
            except CancelledError:pass
            except (OSError,ValueError,TypeError,OverflowError) as exc:self.host.activity.failed("Could not load environment",exc)
        self.sync()

    def pick_color(self):
        self.hide()
        c=QColorDialog.getColor(QColor(self.world.tint),self.host,"Sun tint")
        if c.isValid():self.world.tint=c.name()
        self.sync()
        self.popup()

    def surface(self,index):
        self.world.surface(index)
        self.sync()

    def reset_studio(self):
        # Keep the World instance held by the viewport and GPU quality choices.
        default=World()
        for key in ("quality","filtering","glossy","extra","custom"):
            setattr(default,key,getattr(self.world,key))
        for key,value in asdict(default).items():
            setattr(self.world,key,value)
        self.sync()

    def defaults(self):
        self.world.choose(self.world.preset)
        self.sync()

    def reset_light(self):
        fresh=self.default()
        for key in ("azimuth","elevation","temperature","direct","tint","rotation","intensity","ambient",
                    "exposure","shadow","softness","reflections","background"):
            setattr(self.world,key,getattr(fresh,key))
        self.sync()

    def drag(self,delta):
        w=self.world
        w.azimuth=(w.azimuth+delta.x()*.55+180)%360-180
        w.rotation=(w.rotation+delta.x()*.55+180)%360-180
        w.elevation=min(90.,max(0.,w.elevation-delta.y()*.4))
        for key in ("azimuth","rotation","elevation"):
            spin,slider,step=self.controls[key]
            self.numeric_fields[key].set_value(getattr(w,key))
        self.host.view.update()
        self.save_timer.start(220)
