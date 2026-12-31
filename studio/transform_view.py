"""Interactive source-space anchor editor. Seats and headlamps share translation and rotation handles."""
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QVector3D
from viewport import View

class TransformView(View):
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.targets={}
        self.selected="left"
        self.drag=None
        self.axes=[]
        self.planes=[]
        self.pan=np.zeros(2)
        self.mode="move"
        self.axis=0
        self.snap=.01
        self.degrees=5
        self.xray=self.wire=False
        self.perspective=True

    def project(self,v):
        p=self.matrix.map(QVector3D(*v))
        return np.array([(1+p.x())*self.width()/2,(1-p.y())*self.height()/2])

    def _active_targets(self):
        names=getattr(self,"cabin_targets",None)
        if names is None:return self.targets
        return {key:self.targets[key] for key in names if key in self.targets}

    def paintGL(self):
        super().paintGL()
        self.axes=[]
        self.planes=[]
        if not self.targets or not hasattr(self,"matrix") or not getattr(self,"cabin_handles",True):return
        from OpenGL import GL as g
        g.glMatrixMode(g.GL_PROJECTION)
        g.glLoadIdentity()
        g.glOrtho(0,self.width(),self.height(),0,-1,1)
        g.glMatrixMode(g.GL_MODELVIEW)
        g.glLoadIdentity()
        g.glDisable(g.GL_DEPTH_TEST)
        def ring(c,r):
            g.glBegin(g.GL_LINE_LOOP)
            for a in np.arange(48)*np.pi/24:
                g.glVertex2f(*(c+r*np.array([np.sin(a),np.cos(a)])))
            g.glEnd()
        for name,v in self._active_targets().items():
            g.glColor3f(*((1,.95,.6) if name==self.selected else (.3,1,.9)))
            ring(self.project(v),7)
        if self.selected in self._active_targets() and not getattr(self,"emitter_locked",False):
            v=self.targets[self.selected]
            center=self.project(v)
            for i,color in enumerate(((1,.25,.24),(.22,1,.48),(.27,.57,1))):
                distance = .05/np.linalg.norm(self.basis[i]) if getattr(self,"emitter_edit",False) or hasattr(self,"seat_units") else .05
                delta=self.project(v+self.basis[i]*distance)-center
                length=np.linalg.norm(delta)
                if length<1:continue
                step=delta*72/length
                end=center+step
                g.glColor3f(*color)
                g.glBegin(g.GL_QUADS)
                offset=np.array([-step[1],step[0]])*(.04 if i==self.axis else .025)
                for pt in (center-offset,center+offset,end+offset,end-offset):g.glVertex2f(*pt)
                g.glEnd()
                ring(end,5)
                self.axes.append((i,center,step,delta/distance))
            for i,_,a,u in self.axes:
                for j,_,b,w in self.axes:
                    if j<=i or abs(np.linalg.det([a,b]))<1800:continue
                    center2=center+(a+b)*.23
                    self.planes.append((center2,(i,j),np.linalg.inv(np.array([u,w]).T)))
                    g.glColor3f(.9,.85,.39)
                    g.glBegin(g.GL_LINE_LOOP)
                    for x,y in ((1,1),(1,-1),(-1,-1),(-1,1)):
                        g.glVertex2f(*(center2+(x*a+y*b)*.072))
                    g.glEnd()
            if (self.selected in ("left","right") or getattr(self,"allow_yaw",False)):
                g.glColor3f(.22,1,.48)
                ring(center,49)
                if getattr(self,"allow_pitch",False):
                    g.glColor3f(.28,.65,1.)
                    ring(center,63)
        g.glEnable(g.GL_DEPTH_TEST)

    def mousePressEvent(self,e):
        super().mousePressEvent(e)
        if self._pressed != Qt.LeftButton or self.drag or not getattr(self,"cabin_handles",True):
            return
        p=np.array(e.position().toTuple())
        if getattr(self,"lighting",None) and not getattr(self,"emitter_edit",False):
            return
        if self._targets_at(p):
            return
        for center,axes,inverse in self.planes:
            if np.linalg.norm(p-center)<6:
                self.drag=(p,inverse,self.read_value(),axes)
                return
        for i,c,step,unit in self.axes:
            d=p-c
            if 0.13<d@step/(step@step)<1.12 and np.linalg.norm(d-step*(d@step)/(step@step))<8:
                self.axis=i
                self.drag=(p,unit,self.read_value(),i)
                return
        if (self.selected in ("left","right") or getattr(self,"allow_yaw",False)) and self.selected in self.targets:
            c=self.project(self.targets[self.selected])
            radius=np.linalg.norm(p-c)
            if abs(radius-49)<6:self.drag=(p,c,self.read_value(),3)
            elif getattr(self,"allow_pitch",False) and abs(radius-63)<6:
                self.drag=(p,c,self.read_value(),4)

    def _targets_at(self,p):
        if not getattr(self,"cabin_handles",True):return []
        return [name for name,v in self._active_targets().items() if np.linalg.norm(p-self.project(v))<9]

    def click_at(self,position,add):
        p=np.array(position.toTuple())
        if getattr(self,"lighting",None) and not getattr(self,"emitter_edit",False) and hasattr(self,"matrix"):
            self.lighting.pick(p,add)
            return
        hits=self._targets_at(p)
        if hits:
            cycle=getattr(self,"emitter_edit",False) and self.selected in hits
            self.pick(hits[(hits.index(self.selected)+1)%len(hits)] if cycle else hits[0])
        elif getattr(self,"lighting",None) and hasattr(self,"matrix"):
            self.lighting.pick(p,add)
        elif not getattr(self,"emitter_edit",False):
            super().click_at(position,add)

    def mouseMoveEvent(self,e):
        if self.drag:
            origin,unit,start,i=self.drag
            p=np.array(e.position().toTuple())
            if isinstance(i,tuple):amount=unit@(p-origin)
            elif i in (3,4):
                a,b=origin-unit,p-unit
                amount=np.degrees(np.arctan2(a[0]*b[1]-a[1]*b[0],a@b))
            else:amount=(p-origin)@unit/(unit@unit)
            if e.modifiers()&Qt.ShiftModifier:amount*=.1
            if e.modifiers()&Qt.ControlModifier:
                step=self.degrees if i in (3,4) else self.snap
                if not getattr(self,"emitter_edit",False) and i not in (3,4) and hasattr(self,"seat_units"):
                    step=step*self.seat_units[list(i) if isinstance(i,tuple) else i]
                if getattr(self,"emitter_edit",False) and i not in (3,4):
                    fit=self.lighting.emitters.placement
                    if fit is not None:
                        step=step/np.linalg.norm(fit[:3,:3],axis=0)[list(i) if isinstance(i,tuple) else i]
                amount=np.round(amount/step)*step
            value=start.copy()
            value[list(i) if isinstance(i,tuple) else i]+=amount
            self.write_value(value,False)
        else:super().mouseMoveEvent(e)

    def finish(self,cancel=False):
        if self.drag:
            old=self.drag[2]
            self.drag=None
            if cancel and getattr(self,"emitter_edit",False):self.lighting.emitters.cancel()
            elif cancel:self.write_value(old,False)
            else:self.record(old)

    def mouseReleaseEvent(self,e):
        if self.drag:
            self.cancel_gesture()
            self.finish()
        else:
            super().mouseReleaseEvent(e)

    def keyPressEvent(self,e):
        key=e.key()
        if key==Qt.Key_Escape:self.cancel_gesture();self.finish(True);return
        if key in (Qt.Key_Return,Qt.Key_Enter):self.finish();return
        if self.drag:return
        if key==Qt.Key_Z and e.modifiers()&Qt.ControlModifier:
            target=self if getattr(self,"emitter_edit",False) else getattr(self,"lighting",None) or self
            target.history(bool(e.modifiers()&Qt.ShiftModifier))
            return
        if self.selected not in self._active_targets() or not getattr(self,"cabin_handles",True):return super().keyPressEvent(e)
        if key==Qt.Key_F:
            pt=self.project(self.targets[self.selected])
            self.pan+=np.array([self.width()/2-pt[0],pt[1]-self.height()/2])*2*self.span/self.height()
            self.update()
            return
        if key in (Qt.Key_X,Qt.Key_Y,Qt.Key_Z):
            self.axis=key-Qt.Key_X
            self.mode="move"
            self.update()
            return
        if key==Qt.Key_G:self.mode="move";return
        if key==Qt.Key_R and (self.selected in ("left","right") or getattr(self,"allow_yaw",False)):self.mode="yaw";return
        if key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down,Qt.Key_PageUp,Qt.Key_PageDown):
            i=3 if self.mode=="yaw" else 1 if key in (Qt.Key_PageUp,Qt.Key_PageDown) else self.axis
            self.nudge(i,-1 if key in (Qt.Key_Left,Qt.Key_Down,Qt.Key_PageDown) else 1)
            return
        super().keyPressEvent(e)
