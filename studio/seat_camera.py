"""Local cockpit cameras. Leave the user's exterior orbit and projection untouched."""
from math import degrees, atan, tan, radians
import numpy as np
from PySide6.QtGui import QMatrix4x4, QVector3D
from seat_pose import facing


def _unit(a):
    return a/max(np.linalg.norm(a),1.e-9)


class Camera:
    def __init__(self,mode,side):
        self.mode,self.side=mode,side
        self.orbit=np.zeros(2)
        self.pan=np.zeros(2)
        self.zoom=1.
        self.section=.195
        self.view=QMatrix4x4()

    def move(self,delta,pan=False):
        if pan and self.mode=="cut":
            self.pan[:]=np.clip(self.pan+[-delta.x()*.002,delta.y()*.002],-.8,.8)
        else:
            self.orbit[0]=(self.orbit[0]+delta.x()*.33)%360.
            self.orbit[1]=np.clip(self.orbit[1]+delta.y()*.28,-64.,64.)

    def scale(self,angle):
        self.zoom=np.clip(self.zoom*1.001**angle,.65,3.)

    def follow(self,pose,base,mid,basis,units):
        def place(p):return (p-mid)@basis
        self.eye_anchor=place(pose.eye)
        sign=-1. if self.side.endswith("left") else 1.
        self.axes=facing(pose.yaw).T@(units[:,None]*basis)
        self.unit=np.linalg.norm(self.axes[1])
        right,up,back=self.axes
        # A local section cuts only the 3D view. Geometry and visibility are unchanged.
        self.focus=place(base)+.20*up-.27*back
        self.offset=sign*right-.124*back+.045*up
        if self.mode=="cabin":
            self.eye_anchor=place(base)-.75*sign*right+.56*up-.195*back
            self.focus+=.104*up-.04*back
            self.offset=self.eye_anchor-self.focus
        elif self.mode=="eye":
            self.offset=back+.17*up

    def matrices(self,aspect):
        up=_unit(self.axes[1])
        forward=_unit(self.offset)
        side=_unit(np.cross(up,forward))
        az,el=np.deg2rad(self.orbit)
        incoming=forward*np.cos(az)-side*np.sin(az)
        right=_unit(np.cross(up,incoming))
        self.axis=incoming*np.cos(el)+np.cross(incoming,right)*np.sin(el)
        up=_unit(np.cross(self.axis,right))
        projection=QMatrix4x4()
        if self.mode=="cut":
            eye=self.focus+(self.axis*3.+right*self.pan[0]+up*self.pan[1])*self.unit
            fov=degrees(2*atan(max(.742,.82/aspect)/3/self.zoom))
            near=self.unit*(3.-self.section)
            # Map the clipped car and the whole figure into the same depth
            # range. A cut through the trim must not amputate a forearm.
            full=self.unit*1.35
            self.figure_projection=QMatrix4x4()
            self.figure_projection.perspective(min(fov,126.),aspect,full,55.)
            self.zmin=55./(55.-full)*(1.-full/near)
        else:
            eye=self.eye_anchor
            fov=degrees(2*atan(tan(radians(36 if self.mode=="eye" else 42))/self.zoom))
            near=.025*self.unit
        self.eye=eye
        projection.perspective(min(fov,126.),aspect,near,55.)
        self.view=QMatrix4x4()
        self.view.lookAt(QVector3D(*eye),QVector3D(*(eye-self.axis)),QVector3D(*up))
        return projection,self.view
