import reference_data
"""Interactive source preview. No game rendering or game process access."""
import numpy as np
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QApplication
from OpenGL.GL import *
from preview_renderer import Preview
from PySide6.QtCore import QFileSystemWatcher, QTimer
from pathlib import Path
from vehicle_scene import IDENTITY,affine,compose
from complex_drawable import DRAWABLE_TIERS, reduce_indices, scene_instances
from project import LOCAL,load

OCCUPANT_COLOR=(1,.66,.17)

def array(doc,blob,key):
    a=doc["accessors"][key]
    view=doc["bufferViews"][a["bufferView"]]
    dt=np.dtype({5121:"u1",5123:"<u2",5125:"<u4",5126:"<f4"}[a["componentType"]])
    width={"VEC3":3,"SCALAR":1}[a["type"]]
    return np.ndarray((a["count"],width),dt,blob,view.get("byteOffset",0)+a.get("byteOffset",0),
                      strides=(view.get("byteStride",dt.itemsize*width),dt.itemsize))

def ray_candidates(eye, ray, boxes):
    """Reject whole draws by their GL bounds, including axis-parallel rays."""
    lo, hi = boxes[:,0,:] - eye, boxes[:,1,:] - eye
    parallel = np.abs(ray) < 1.e-14
    outside = np.any(((lo > 0) | (hi < 0)) & parallel, axis=1)
    inv = np.divide(1., ray, out=np.zeros_like(ray), where=~parallel)
    a, b = lo * inv, hi * inv
    near = np.where(parallel, -np.inf, np.minimum(a,b)).max(axis=1)
    far = np.where(parallel, np.inf, np.maximum(a,b)).min(axis=1)
    valid = np.flatnonzero(~outside & (far >= np.maximum(near,0.)))
    return sorted(((near[i],int(i)) for i in valid))


class Parts(list):
    """Keep the editor's five-field tuples and record exact per-instance source attributes."""
    def __init__(self):
        super().__init__()
        self.source=[]
        self.wheels=[]
        self.wheel_instances={}
        self.tangent_transforms={}
        self.fitted=False


def primary_uv(doc,blob,attrs,primitive,count):
    from preview_renderer import coords
    material=doc["materials"][primitive["material"]] if "material" in primitive else {}
    pbr=material.get("pbrMetallicRoughness",{})
    ref=(pbr.get("baseColorTexture") or pbr.get("metallicRoughnessTexture") or
         material.get("emissiveTexture") or material.get("_gtaSurface",{}).get("map") or
         material.get("normalTexture"))
    if ref or "TEXCOORD_0" in attrs:
        return coords(doc,blob,attrs,ref or {},count)


def estimated_detail(doc, blob, cfg, source_doc=None, rows=None):
    """Use the writer's surface rule before a full Detail comparison is requested."""
    from automotive import plan
    from panel_lod import solid_slots
    from source_lamps import gta5_lighting, source_channel
    if not doc.get("materials"):
        return set(), {}
    if rows is None:
        rows = plan(doc, cfg.get("material_overrides"))
    solid = solid_slots(dict(automotive=rows, materials=doc["materials"]))
    protected = set(range(len(rows))) - solid
    # Authored lights can use solid trim. A verified mirror repeater can
    # share an otherwise opaque atlas with thousands of unrelated faces.
    # Even filtered preview documents can retain a channel hint without
    # their top-level provenance. Use it to schedule analysis only. The
    # shared detector and recover() verify the source before binding trim.
    repeaters = any(source_channel(p, True) in (5,6) or
                    ("_GTA5_COLOUR0" in p.get("attributes", {}) and
                     p.get("material") in protected and rows[p["material"]]["role"] == "light"
                     and gta5_lighting(doc, p))
                    for mesh in doc["meshes"] for p in mesh["primitives"])
    if not solid or not (repeaters or cfg.get("lighting")):
        return protected, {}

    from glb_geometry import GeometryDocument
    from light_assignments import resolve
    cached = isinstance(doc, GeometryDocument) and (isinstance(blob,bytes)
             or isinstance(blob,memoryview) and isinstance(blob.obj,bytes))
    if cached:
        import hashlib
        # The editor updates one GeometryDocument in place on copy, undo
        # and redo. Reuse a single result only for the same immutable data,
        # geometry, lamp assignments, material roles and vehicle setup.
        state = hashlib.sha256()
        for key in ("asset","extras","scene","scenes","nodes","meshes","materials","bufferViews","accessors"):
            state.update(repr(doc.get(key)).encode())
        for key in ("wheels","wheel_meshes","anchor_only","wheel_source","ground_planes",
                    "orientation","articulation","import_mode","material_overrides","retain_donor_windows","lighting"):
            state.update(repr(cfg.get(key)).encode())
        state.update(repr([(r.get("role"),r.get("authoredEmission")) for r in rows]).encode())
        stamp = state.digest()
        saved = getattr(doc, "_preview_lights", None)
        if saved and saved[0] is blob and saved[1] is source_doc and saved[2] == stamp:
            return protected, saved[3]

    manual = resolve(doc, blob, cfg, source_doc=source_doc)
    islands = {}
    for pair, slot, ids, item in manual.values():
        if slot in solid and item["role"] != "ignore":
            islands.setdefault(pair,set()).update(ids)
    if repeaters:
        from vehicle_lighting import detect
        from signal_pairs import recover
        regions, bounds = {}, []
        lamps = detect(doc, blob, cfg, regions=regions, vehicle_bounds=bounds)
        twin = recover(doc, blob, cfg, rows, lamps, regions, manual, bounds)
        if twin:
            key, _, ids = twin
            pair = tuple(map(int, key.split(":")[:2]))
            islands.setdefault(pair,set()).update(ids)
    if cached:
        doc._preview_lights = blob, source_doc, stamp, islands
    return protected, islands


def preview_config(cfg, tier):
    """Show the source wheels in every source editor, retaining the fitted wheel choice."""
    if not tier and cfg.get("wheel_source", "native") == "native":
        return dict(cfg, wheel_source="imported")
    return cfg


def scene(doc,blob,cfg,tier, *, frame=None, keys=None, reference=None, comparison=None, source_doc=None, rows=None):
    protected, lamps = set(), {}
    if tier>=2 and comparison is None:
        from panel_lod import PanelDetail
        if rows is None and doc.get("materials"):
            from automotive import plan
            rows = plan(doc, cfg.get("material_overrides"))
        protected, lamps = estimated_detail(doc,blob,cfg,source_doc,rows)
        appearance = dict(automotive=rows or [], materials=doc.get("materials",[]))
        shell = PanelDetail.from_appearance(appearance,None).shell
    items=[]
    steering=set()
    correction=None
    if tier:
        from donor_profiles import require
        ref=reference if reference is not None else reference_data.reference(require(cfg.get("donor","phoenix"))+".zft")[1]
        from wheel_assembly import visual_mounts
        assembly=None
        if cfg.get("wheel_source","imported")=="imported":
            from wheel_fit import resolve
            assembly=resolve(doc,blob,cfg,require(cfg.get("donor","phoenix")),ref,source_preview=True)
            selected=assembly.bindings
        mounts=visual_mounts(ref,assembly)
        items=scene_instances(doc,cfg,ref,with_node=True,assembly=assembly)
        from steering_geometry import grip_fit
        from seat_group import steering_primitives
        steering=comparison.steering if comparison else steering_primitives(doc,blob,cfg)
        if steering:
            correction=grip_fit(doc,blob,cfg,ref)
    else:
        native=cfg.get("wheel_source")=="native"
        matrices={}
        from wheel_assembly import assembly_node
        from wheel_topology import source_assembly
        roots={w["node"]:k for k,w in cfg.get("wheels",{}).items() if k not in cfg.get("anchor_only",())}
        def visit(i,parent,seen,corner=None):
            if i in seen:raise ValueError("Cycle in scene graph")
            node=doc["nodes"][i]
            m=compose(parent,affine(node))
            if native and (node.get("name") in roots or source_assembly(node.get("name"))):return
            if not native:matrices[i]=np.asarray(m)
            corner=roots.get(node.get("name"),corner)
            joint=assembly_node(node.get("name"),corner)
            if joint:corner=joint[0]
            if "mesh" in node and not (native and node.get("name") in cfg.get("wheel_meshes",[])):items.append((node["mesh"],m,corner,i))
            for j in node.get("children",[]):visit(j,m,seen|{i},corner)
        for i in doc["scenes"][doc.get("scene",0)]["nodes"]:visit(i,IDENTITY,set())
    parts=Parts()
    parts.fitted=bool(tier)
    source_keys=[]
    for idx,transform,wheel,node_id in items:
        if tier and wheel and cfg.get("wheel_source")=="native":continue
        body_matrix=np.array(transform)
        mesh=doc["meshes"][idx]
        indices=mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for j,primitive in enumerate(mesh["primitives"]):
            if tier and wheel and (node_id,indices[j]) not in selected:continue
            measured=None
            if comparison is not None and tier:
                measured=comparison.levels[tier-1].indices.get((node_id,indices[j]))
                if measured is None or not len(measured):
                    continue
            region=getattr(steering,"regions",{}).get((node_id,indices[j]))
            grip=(node_id,indices[j]) in steering and not region
            matrix=correction@body_matrix if grip and correction is not None else body_matrix
            attrs=primitive["attributes"]
            if primitive.get("mode",4)!=4:raise ValueError("Preview requires triangle primitives")
            pts=array(doc,blob,attrs["POSITION"])
            v=pts@matrix[:3,:3].T+matrix[:3,3]
            ix=(array(doc,blob,primitive["indices"]).reshape(-1) if "indices" in primitive else np.arange(len(v))).astype("u4")
            if len(ix)%3 or not len(ix) or ix.max()>=len(v) or not np.isfinite(v).all():
                raise ValueError("Invalid vertex or index buffer")
            if np.linalg.det(matrix[:3,:3])<0:
                ix=ix.reshape(-1,3)[:,[0,2,1]].reshape(-1).copy()
            if "NORMAL" in attrs:
                n=array(doc,blob,attrs["NORMAL"])@np.linalg.inv(matrix[:3,:3])
            else:
                n=np.zeros_like(v)
                faces=ix.reshape(-1,3)
                a,b,c=v[faces].transpose(1,0,2)
                for col in faces.T:np.add.at(n,col,np.cross(b-a,c-a))
            if region and correction is not None:
                from grip_regions import correct_region
                correct_region(v,n,region,correction)
            if measured is not None:
                # The writer already corrected for reflections, then reduced
                # in native space. Reuse these exact source vertex indices.
                if measured.max()>=len(v) or len(measured)%3:
                    raise ValueError("The LOD comparison no longer fits this source.")
                ix=measured
            elif tier>=2 and not grip and (wheel or primitive.get("material") not in protected):
                # The compiler reduces in native XYZ, relative to each separate hub.
                # Preserve disconnected trim and UV islands, even within a single cell.
                grid=DRAWABLE_TIERS[tier-1][1]
                pivot=mounts["wheel_"+wheel] if wheel else None
                uv=primary_uv(doc,blob,attrs,primitive,len(v))
                xyz=v[:,[0,2,1]]*(1,-1,1)
                normals=n[:,[0,2,1]]*(1,-1,1)
                # Lamp keys use filtered editor indices. The steering
                # selection above uses the original source primitive IDs.
                fixed = None if wheel else lamps.get((node_id,j))
                if fixed and region:
                    fixed = fixed.union(region)
                if not wheel and primitive.get("material") in shell:
                    # Before a full comparison the damage grid is unknown.
                    # Keep unsplit mixed lamp / steering islands at source detail.
                    if not (fixed or region):
                        ix=PanelDetail.reduce_surface(xyz,normals,uv,ix,grid)
                else:
                    ix,_=reduce_indices(xyz,normals,uv,ix,pivot,grid,protected=fixed or region)
                ix=np.asarray(ix,dtype="u4")
            if ix.size:
                source_keys.append((node_id,j))
                if region and correction is not None and "TANGENT" in attrs:
                    parts.tangent_transforms[len(parts)]=(list(region),correction[:3,:3])
                parts.source.append((attrs,matrix[:3,:3]))
                parts.wheels.append(wheel)
                parts.append((idx,primitive.get("material",-1),v.astype("f"),n.astype("f"),ix))
    if not parts:raise ValueError("No visible triangles")
    low=np.min([x[2].min(0) for x in parts],0)
    high=np.max([x[2].max(0) for x in parts],0)
    if not tier and not native and any("mesh" not in doc["nodes"][i] and
            (doc["nodes"][i].get("name") or "").lower().startswith("wheel") for i in matrices):
        from wheel_preview import complete
        first=len(parts)
        complete(doc,matrices,parts,source_keys,low,high)
        for _,_,v,_,_ in parts[first:]:
            low=np.minimum(low,v.min(0))
            high=np.maximum(high,v.max(0))
    if keys is not None:keys.extend(source_keys)
    if frame is not None:
        frame.extend([low,high])
    for _,_,v,n,_ in parts:
        v-=(high+low)*.5
        v*=3.1/max(max(high-low),1e-8)
    return parts,high-low

def matching_orbit(yaw, pitch, orientation, *, fitted):
    """Keep the same side in view when the wheel fit turns the original model."""
    rotation=np.asarray(affine({"rotation":orientation}))[:3,:3]
    change=rotation if fitted else rotation.T
    y,p=np.radians([yaw,pitch])
    sx,cz=np.sin(y),np.cos(y)
    x,h,z=change@(-sx*np.cos(p),np.sin(p),cz*np.cos(p))
    radius=np.hypot(x,z)
    if radius<1e-7:
        # The right vector still defines the heading in the overhead view.
        rx,_,rz=change@(cz,0,sx)
        angle=np.arctan2(rz,rx)
    else:
        angle=np.arctan2(-x,z)
    return float(np.degrees(angle)),float(np.degrees(np.arctan2(h,radius)))


class View(QOpenGLWidget):
    def __init__(self):
        super().__init__()
        from preview_environment import World
        self.world=World()
        self.cancel_gesture()
        self.renderer=None
        self.shading_mode=0
        self.emissive=True
        self.doc=None
        self.warnings=set()
        self.report=None
        self.watcher=QFileSystemWatcher(self)
        self.reload_timer=QTimer(self)
        self.reload_timer.setSingleShot(True)
        self.reload_timer.timeout.connect(self.reload_images)
        self.dirty_images=set()
        self.watcher.fileChanged.connect(self.image_changed)
        self.parts=[]
        self.lines=[]
        self.rows=[]
        self.selection_style="wireframe"
        self.focus=None
        self.reset()
        self.setMinimumSize(360,270)
        self.setCursor(Qt.OpenHandCursor)

    def hit_surface(self, point, *, skip=()):
        """Closest visible part and source vertex, shared with the lighting picker."""
        inv,ok=self.matrix.inverted()
        if not ok:return
        from PySide6.QtGui import QVector3D
        def unproject(z):
            p=inv.map(QVector3D(2*point[0]/self.width()-1,1-2*point[1]/self.height(),z))
            return np.array([p.x(),p.y(),p.z()])
        eye=unproject(-1)
        ray=unproject(1)-eye
        best=float("inf")
        hit=None
        boxes = getattr(self.renderer, "pick_bounds", None)
        if (boxes is not None and self.renderer.parts is self.parts and
                len(boxes)==len(self.parts) and not getattr(self.parts,"pose_dirty",None)):
            candidates = ray_candidates(eye,ray,boxes)
        else:
            candidates = ((0.,i) for i in range(len(self.parts)))
        for near,index in candidates:
            if near > best + 1.e-7:
                break
            mesh,slot,pts,_,ix = self.parts[index]
            if index in skip or mesh in getattr(self,"hidden",()):continue
            a,b,c=pts[ix.reshape(-1,3)].transpose(1,0,2)
            h=np.cross(ray,c-a)
            det=np.sum((b-a)*h,axis=1)
            scale=np.divide(1.,det,out=np.zeros_like(det),where=abs(det)>1e-12)
            q=np.cross(eye-a,b-a)
            u=np.sum((eye-a)*h,axis=1)*scale
            w=(q@ray)*scale
            t=np.sum((c-a)*q,axis=1)*scale
            valid=(u>=0)&(w>=0)&(u+w<=1)&(t>0)&(t<best)
            # Match raster culling. An inward trim panel may occupy the
            # exact same plane as the outward paint, even after a mirror.
            materials = (getattr(self,"doc",None) or {}).get("materials",())
            if 0 <= slot < len(materials) and not materials[slot].get("doubleSided", False):
                valid &= det > 1e-12
            if valid.any():
                i=np.where(valid,t,np.inf).argmin()
                best=t[i]
                hit=(index,int(ix[3*i]))
        return hit

    def part_selected(self, index):
        mesh, material = self.parts[index][:2]
        wheels = getattr(self.parts, "wheels", ())
        keys = getattr(self, "part_keys", ())
        return ((index < len(keys) and ("primitive", keys[index]) in self.selection)
                or ("mesh", mesh) in self.selection or ("material", material) in self.selection
                or (index < len(wheels) and ("anchor", wheels[index]) in self.selection))

    @property
    def focus(self):
        return next(iter(self.selection)) if len(self.selection)==1 else None

    @focus.setter
    def focus(self, key):
        # Singular callers (including import diagnostics) replace the entire set.
        self.selection=frozenset((key,)) if key else frozenset()

    def reset(self):
        self.zoom=1.
        self.yaw=-32
        self.pitch=16
        if hasattr(self,"pan"):self.pan[:]=0
        self.request_frame()
        self.update()

    def request_frame(self):
        self._frame_pending=True
        self._frame_shape=None

    def _frame_on_demand(self):
        if not self.parts or not hasattr(self,"pan"):return
        from viewport_framing import fit_zoom, projection_extents
        if self._frame_pending:
            self._frame_pending=False
            fit=projection_extents(self.parts,self.yaw,self.pitch,getattr(self,"perspective",False))
            if fit is not None:
                self.pan[:]=fit[0]
                self._frame_shape=fit[1]
                self._frame_size=None
        if self._frame_shape is not None:
            viewport=(self.width(),self.height())
            if self._frame_size!=viewport:
                self.zoom=fit_zoom(self._frame_shape,*viewport)
                self._frame_size=viewport
    def clear_cabin(self):
        self.cabin_camera=None
        self.cabin_handles=True
        self.cabin_targets=None
        self.cabin_skeleton=False
        self.cabin_lines=None
        self.cabin_figures=None
        if self.renderer and getattr(self.renderer,"figures",None):
            self.renderer.figures.last=None

    def set_source(self,source,doc,blob,report=None):
        self.cancel_gesture()
        self.reload_timer.stop()
        reuse=self.renderer and self.renderer.can_reuse_textures(self,Path(source),doc,blob)
        self.dirty_images.clear()
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        self.clear_cabin()
        self.focus=None
        self.source=Path(source)
        self.doc,self.blob,self.report=doc,blob,report
        self.warnings.clear()
        if self.renderer:
            self.makeCurrent()
            try:
                self.renderer.clear_geometry()
                if reuse:
                    self.renderer.document=doc
                    self.renderer.handles={}
                else:
                    self.renderer.clear_textures()
            finally:
                self.doneCurrent()
        self.parts=[]

    def material_changed(self, texture=False, assignment=False):
        if assignment:
            for i, (_, primitive) in enumerate(getattr(self,"part_keys",())):
                mesh, _, v, n, ix = self.parts[i]
                slot = self.doc["meshes"][mesh]["primitives"][primitive].get("material",-1)
                self.parts[i] = mesh,slot,v,n,ix
        if self.renderer:
            self.renderer.environment.mirror.key=None
        if self.renderer and (assignment or texture):
            # UV sets and bindings can change. Scalars only need fresh uniforms.
            self.renderer.parts = None
            self.renderer.bound = None
        sim = getattr(self,"simulator",None)
        if sim:
            if assignment:
                sim.refresh(True)
            else:
                sim.material_changed()
        self.update()

    def warn(self,message):
        if message not in self.warnings:
            self.warnings.add(message)
            if self.report:
                self.report("Preview: "+message,"warning")

    def image_changed(self,path):
        self.dirty_images.add(path)
        self.reload_timer.start(180)

    def reload_images(self):
        self.warnings.clear()
        self.update()

    def initializeGL(self):
        self.occupant_width=min(3.,float(glGetFloatv(GL_ALIASED_LINE_WIDTH_RANGE)[1]))
        self.renderer=Preview()
        self.context().aboutToBeDestroyed.connect(self.cleanup)

    def cleanup(self):
        if self.renderer:
            self.makeCurrent()
            try:
                self.renderer.destroy()
                self.renderer=None
            finally:
                self.doneCurrent()

    def paintGL(self):
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA,GL_ONE_MINUS_SRC_ALPHA)
        glClearColor(*((.008,.012,.025,1) if getattr(self,"night",False) else (.095,.111,.14,1)))
        glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT)
        self._frame_on_demand()
        a=self.width()/max(self.height(),1)
        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()
        size=max(1.16,1.9/a)/self.zoom
        from PySide6.QtGui import QMatrix4x4
        self.span=size
        camera=getattr(self,"cabin_camera",None)
        if camera:
            projection,model=camera.matrices(a)
            self.matrix=projection*model
            glLoadMatrixf(projection.data())
            glMatrixMode(GL_MODELVIEW)
            glLoadMatrixf(model.data())
        else:
            self.matrix=QMatrix4x4()
            if getattr(self,"perspective",False):
                self.matrix.frustum(-size*a/6,size*a/6,-size/6,size/6,1,55)
                self.matrix.translate(0,0,-6)
            else:self.matrix.ortho(-size*a,size*a,-size,size,-25,25)
            pan=getattr(self,"pan",(0,0))
            self.matrix.translate(*pan,0)
            glLoadMatrixf(self.matrix.data())
            self.matrix.rotate(self.pitch,1,0,0)
            self.matrix.rotate(self.yaw,0,1,0)
            glMatrixMode(GL_MODELVIEW)
            glLoadIdentity()
            glRotatef(self.pitch,1,0,0)
            glRotatef(self.yaw,0,1,0)
        self.renderer.render(self)
        figures=getattr(self,"cabin_figures",None)
        if camera and camera.mode=="cut":
            glMatrixMode(GL_PROJECTION)
            glLoadMatrixf(camera.figure_projection.data())
            glMatrixMode(GL_MODELVIEW)
        if figures:
            if not self.renderer.figures:
                from preview_mannequin import FigurePass
                self.renderer.figures=FigurePass()
            self.renderer.figures.render(self,figures)
        lines=getattr(self,"cabin_lines",None)
        if lines is None:lines=self.lines
        if lines:
            glDisable(GL_DEPTH_TEST)
            thick=False
            joints=[]
            glBegin(GL_LINES)
            for color,a,b in lines:
                heavy=color==OCCUPANT_COLOR
                if getattr(self,"cabin_skeleton",False) and color in ((.99,.74,.36),(.27,1.,.88)):
                    heavy=True
                    joints.extend((a,b))
                if heavy!=thick:
                    glEnd()
                    thick=heavy
                    glLineWidth(self.occupant_width if thick else 1.)
                    glBegin(GL_LINES)
                glColor3f(*color)
                glVertex3f(*a)
                glVertex3f(*b)
            glEnd()
            if thick:glLineWidth(1.)
            if joints:
                glPointSize(5.*self.devicePixelRatioF())
                glColor3f(.88,.96,1.)
                glBegin(GL_POINTS)
                for point in joints:glVertex3f(*point)
                glEnd()
                glPointSize(1.)
            glEnable(GL_DEPTH_TEST)

    def cancel_gesture(self):
        self._pressed = None
        self._moving = False

    def event(self, event):
        if event.type() in (QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Hide, QEvent.UngrabMouse):
            self.cancel_gesture()
            if getattr(self, "drag", None):
                self.finish(True)
        return super().event(event)

    def mousePressEvent(self, e):
        self.setFocus()
        self.cancel_gesture()
        if e.button() in (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton) and e.buttons() == e.button():
            self._pressed = e.button()
            self._rotate_light = (e.button()==Qt.RightButton and bool(e.modifiers() & Qt.ShiftModifier) and hasattr(self,"light_drag"))
            self.prev = self._origin = e.position()
            # Qt points and the platform drag threshold both use logical pixels.
            self._threshold = max(3, QApplication.startDragDistance())

    def mouseMoveEvent(self, e):
        if self._pressed is None or e.buttons() != self._pressed:
            self.cancel_gesture()
            return
        if not self._moving and (e.position()-self._origin).manhattanLength() < self._threshold:
            return
        self._moving = True
        delta = e.position()-self.prev
        self.prev = e.position()
        if self._rotate_light:
            self.light_drag(delta)
            return
        if getattr(self,"cabin_camera",None):
            self.cabin_camera.move(delta,self._pressed in (Qt.MiddleButton,Qt.RightButton))
            self.update()
            return
        self._frame_shape=None
        self._frame_pending=False
        if self._pressed in (Qt.MiddleButton, Qt.RightButton) and hasattr(self, "pan"):
            self.pan += np.array([delta.x(),-delta.y()])*getattr(self,"span",1.)*2/max(1,self.height())
        else:
            self.yaw += delta.x()*.55
            self.pitch = min(89,max(-89,self.pitch+delta.y()*.55))
        self.update()

    def mouseReleaseEvent(self, e):
        click = (self._pressed == Qt.LeftButton == e.button() and not self._moving
                 and (e.position()-self._origin).manhattanLength() < self._threshold
                 and self.rect().contains(e.position().toPoint()))
        self.cancel_gesture()
        if click:
            self.click_at(e.position(), bool(e.modifiers() & Qt.ControlModifier))

    def click_at(self, position, add):
        if hasattr(self, "select_mesh") and self.parts and hasattr(self, "matrix"):
            hit = self.hit_surface(position.toTuple())
            if hasattr(self, "select_surface"):
                self.select_surface(hit, add)
            else:
                self.select_mesh(self.parts[hit[0]][0] if hit else None, add)

    def wheelEvent(self,e):
        self.cancel_gesture()
        if getattr(self,"drag",None):
            return
        if getattr(self,"cabin_camera",None):
            self.cabin_camera.scale(e.angleDelta().y())
            self.update()
            return
        self._frame_shape=None
        self._frame_pending=False
        self.zoom=min(9,max(.4,self.zoom*1.001**e.angleDelta().y()))
        self.update()

    def mouseDoubleClickEvent(self,e):
        self.cancel_gesture()
        self.reset()
        if hasattr(self, "home_camera"):
            self.home_camera()
