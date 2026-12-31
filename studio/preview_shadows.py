"""Light-space depth atlas. Re-render only changed lights or geometry."""
import ctypes
import math
from OpenGL import GL as g
from OpenGL.error import GLError
from OpenGL.GL.shaders import compileShader,compileProgram
from PySide6.QtGui import QMatrix4x4, QVector3D


def projection(sun, beam):
    m=QMatrix4x4()
    if beam is None:
        m.ortho(-2.6,2.6,-2.6,2.6,.1,15.)
        direction=QVector3D(*sun)
        origin=direction*6.
        target=QVector3D()
    else:
        fov=math.degrees(math.acos(max(-1.,min(.999,beam.outer))))*2.
        m.perspective(min(167.,max(2.,fov+1.)),1.,.045,max(.1,beam.range))
        origin=QVector3D(*beam.position)
        direction=QVector3D(*beam.direction)
        target=origin+direction
    up=QVector3D(1,0,0) if abs(direction.y())>.995 else QVector3D(0,1,0)
    m.lookAt(origin,target,up)
    return m.data()


class Atlas:
    def __init__(self):
        self.depth=self.fbo=self.size=self.program=0
        self.key=None
        self.disabled=False
        self.redraws=0
        self.overhead=-1

    def destroy(self):
        if self.fbo:g.glDeleteFramebuffers(1,[self.fbo])
        if self.depth:g.glDeleteTextures([self.depth])
        if self.program:g.glDeleteProgram(self.program)
        self.depth=self.fbo=self.size=self.program=0
        self.key=None

    def allocate(self,size):
        if not self.program:
            self.program=compileProgram(compileShader("#version 120\nuniform mat4 vp;void main(){gl_Position=vp*gl_Vertex;}",g.GL_VERTEX_SHADER),
                                        compileShader("#version 120\nvoid main(){gl_FragColor=vec4(1.);}",g.GL_FRAGMENT_SHADER))
            self.vp=g.glGetUniformLocation(self.program,"vp")
            self.fbo=int(g.glGenFramebuffers(1))
            self.depth=int(g.glGenTextures(1))
        g.glBindFramebuffer(g.GL_FRAMEBUFFER,self.fbo)
        if self.size==size:return
        g.glBindTexture(g.GL_TEXTURE_2D,self.depth)
        for key in (g.GL_TEXTURE_MIN_FILTER,g.GL_TEXTURE_MAG_FILTER):
            g.glTexParameteri(g.GL_TEXTURE_2D,key,g.GL_NEAREST)
        for key in (g.GL_TEXTURE_WRAP_S,g.GL_TEXTURE_WRAP_T):
            g.glTexParameteri(g.GL_TEXTURE_2D,key,g.GL_CLAMP_TO_EDGE)
        g.glTexImage2D(g.GL_TEXTURE_2D,0,g.GL_DEPTH_COMPONENT24,size,size,0,g.GL_DEPTH_COMPONENT,g.GL_UNSIGNED_INT,None)
        g.glBindTexture(g.GL_TEXTURE_2D,0)
        g.glFramebufferTexture2D(g.GL_FRAMEBUFFER,g.GL_DEPTH_ATTACHMENT,g.GL_TEXTURE_2D,self.depth,0)
        g.glDrawBuffer(g.GL_NONE)
        g.glReadBuffer(g.GL_NONE)
        if g.glCheckFramebufferStatus(g.GL_FRAMEBUFFER)!=g.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError("Depth-only framebuffer unavailable")
        self.size=size

    def refresh(self,view,renderer,sun,beams,opaque):
        world=view.world
        if self.disabled or not world.shadows or world.shadow<=0 or not opaque:return []
        size=(512,1024,2048)[world.quality]
        spots=beams[:(0,2,3)[world.quality]]
        use_sky=world.quality>0 and world.ao and len(spots)<3
        key=(id(view.parts),size,sun,use_sky,[(b.position,b.direction,b.range,b.outer) for b in spots],
             tuple(d[2] for d in opaque))
        if self.key==key:return self.matrices
        matrices=[projection(sun,None)]+[projection(sun,b) for b in spots]
        self.overhead=len(matrices) if use_sky else -1
        if use_sky:matrices.append(projection((0.,1.,0.),None))
        original=int(g.glGetIntegerv(g.GL_FRAMEBUFFER_BINDING))
        g.glPushAttrib(g.GL_ALL_ATTRIB_BITS)
        try:
            self.allocate(size)
            g.glUseProgram(self.program)
            g.glDisable(g.GL_BLEND)
            g.glDepthMask(True)
            g.glEnable(g.GL_DEPTH_TEST)
            g.glDisable(g.GL_CULL_FACE)
            g.glEnable(g.GL_POLYGON_OFFSET_FILL)
            g.glPolygonOffset(1.5,2.)
            g.glClear(g.GL_DEPTH_BUFFER_BIT)
            g.glBindBuffer(g.GL_ARRAY_BUFFER,renderer.buffers[0])
            g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,renderer.buffers[1])
            g.glEnableClientState(g.GL_VERTEX_ARRAY)
            g.glVertexPointer(3,g.GL_FLOAT,renderer.stride,ctypes.c_void_p(0))
            for i,matrix in enumerate(matrices):
                g.glViewport(i%2*size//2,i//2*size//2,size//2,size//2)
                g.glUniformMatrix4fv(self.vp,1,False,matrix)
                for _,mat,offset,count,_,_ in opaque:
                    if 0<=mat<len(view.rows) and view.rows[mat].get("role") in ("glass","light"):continue
                    g.glDrawElements(g.GL_TRIANGLES,count,g.GL_UNSIGNED_INT,ctypes.c_void_p(offset))
            self.key,self.matrices=key,matrices
            self.redraws+=1
            return matrices
        except (RuntimeError,GLError) as exc:
            self.disabled=True
            view.warn("Dynamic shadow preview unavailable. "+str(exc))
            return []
        finally:
            g.glDisableClientState(g.GL_VERTEX_ARRAY)
            g.glBindBuffer(g.GL_ARRAY_BUFFER,0)
            g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,0)
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,original)
            g.glUseProgram(0)
            g.glPopAttrib()
